"""Hybrid retrieval: structured filter + semantic match, composed.

This module intentionally operates on **in-memory** collections rather than a
live Postgres + pgvector instance. That lets the same logic be used (a) in
tests against synthetic corpora, (b) in the real system behind a thin
database-backed adapter, and (c) in the FastAPI demo route without needing a
configured DB.

``DocumentStore`` is the shared abstraction. A production implementation
swaps it for a SQLAlchemy-backed store without changing the retrieval logic.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Protocol

from ..extraction.llm_client import LLMClient
from ..resolution.lineage import LineageRecord
from ..schema.common import LineageRole
from ..schema.lease import CTLExtraction
from ..schema.loan import LoanExtraction

Extraction = CTLExtraction | LoanExtraction


@dataclass
class StoredDocument:
    """One indexed document: metadata, extraction, lineage, text chunks."""

    document_id: str
    extraction: Extraction
    lineage: LineageRecord | None
    text_chunks: list[str] = field(default_factory=list)
    embeddings: list[list[float]] = field(default_factory=list)
    filename: str | None = None

    def is_canonical(self) -> bool:
        return bool(self.lineage and self.lineage.is_canonical)


class DocumentStore(Protocol):
    def all_documents(self) -> Iterable[StoredDocument]: ...

    def canonical_documents(self) -> Iterable[StoredDocument]: ...


class InMemoryDocumentStore:
    """Plain-dict store suitable for tests and the demo API."""

    def __init__(self, documents: Iterable[StoredDocument] = ()) -> None:
        self._docs: dict[str, StoredDocument] = {d.document_id: d for d in documents}

    def add(self, doc: StoredDocument) -> None:
        self._docs[doc.document_id] = doc

    def all_documents(self) -> list[StoredDocument]:
        return list(self._docs.values())

    def canonical_documents(self) -> list[StoredDocument]:
        return [d for d in self._docs.values() if d.is_canonical()]

    def get(self, document_id: str) -> StoredDocument | None:
        return self._docs.get(document_id)


# ---------------------------------------------------------------------------
# Query classification
# ---------------------------------------------------------------------------


@dataclass
class QueryPlan:
    mode: str  # "structured" | "semantic" | "hybrid"
    filters: dict[str, str] = field(default_factory=dict)


_TENANT_TOKENS = re.compile(r"\b(walgreens|cvs|7-?eleven|starbucks|dollar general|family dollar|rite aid|autozone|home depot|mcdonalds)\b", re.I)
_YEAR_RANGE = re.compile(r"\b(20\d{2})\b")


def classify_query(question: str) -> QueryPlan:
    """Heuristic query classifier. Cheap, deterministic, good enough.

    * Contains a structured entity (tenant name, year, state) → ``hybrid``.
    * Pure narrative question → ``semantic``.
    * Explicit field lookup ("what is the principal of…") → ``hybrid``.
    """
    q = question.strip()
    filters: dict[str, str] = {}

    tenant_match = _TENANT_TOKENS.search(q)
    if tenant_match:
        filters["tenant"] = tenant_match.group(1).lower().replace("-", "")

    year_match = _YEAR_RANGE.findall(q)
    if year_match:
        filters["year"] = year_match[0]

    if filters:
        return QueryPlan(mode="hybrid", filters=filters)
    return QueryPlan(mode="semantic", filters={})


# ---------------------------------------------------------------------------
# Structured + semantic search
# ---------------------------------------------------------------------------


def _matches_filters(doc: StoredDocument, filters: dict[str, str]) -> bool:
    if not filters:
        return True
    if "tenant" in filters:
        needle = filters["tenant"]
        haystack = ""
        extraction = doc.extraction
        if isinstance(extraction, CTLExtraction) and extraction.tenant.is_present():
            haystack = extraction.tenant.value.legal_name.lower()  # type: ignore[union-attr]
        if not haystack:
            haystack = (doc.filename or "").lower()
        if needle not in haystack.replace("-", ""):
            return False
    if "year" in filters:
        year = filters["year"]
        seen = False
        extraction = doc.extraction
        if isinstance(extraction, CTLExtraction):
            for fld in (extraction.execution_date, extraction.commencement_date, extraction.expiration_date):
                if fld.is_present() and fld.value and str(fld.value.year) == year:
                    seen = True
                    break
        if isinstance(extraction, LoanExtraction):
            for fld in (extraction.origination_date, extraction.maturity_date):
                if fld.is_present() and fld.value and str(fld.value.year) == year:
                    seen = True
                    break
        if not seen:
            return False
    return True


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0 or nb == 0:
        return 0.0
    return dot / (na * nb)


@dataclass
class RetrievedChunk:
    document_id: str
    chunk_text: str
    score: float
    lineage_role: LineageRole | None


def semantic_search(
    question: str,
    store: DocumentStore,
    *,
    client: LLMClient | None = None,
    top_k: int = 5,
    canonical_only: bool = True,
) -> list[RetrievedChunk]:
    """Embed the question and return the top-K most similar chunks."""
    client = client or LLMClient()
    docs = list(store.canonical_documents() if canonical_only else store.all_documents())
    if not docs:
        return []
    query_emb = client.embed([question])[0]
    scored: list[RetrievedChunk] = []
    for doc in docs:
        for chunk, emb in zip(doc.text_chunks, doc.embeddings, strict=False):
            scored.append(
                RetrievedChunk(
                    document_id=doc.document_id,
                    chunk_text=chunk,
                    score=_cosine(query_emb, emb),
                    lineage_role=doc.lineage.lineage_role if doc.lineage else None,
                )
            )
    scored.sort(key=lambda r: r.score, reverse=True)
    return scored[:top_k]


def structured_search(
    plan: QueryPlan,
    store: DocumentStore,
    *,
    canonical_only: bool = True,
) -> list[StoredDocument]:
    """Return documents matching the query plan's structured filters."""
    docs = store.canonical_documents() if canonical_only else store.all_documents()
    return [d for d in docs if _matches_filters(d, plan.filters)]


def hybrid_search(
    question: str,
    store: DocumentStore,
    *,
    client: LLMClient | None = None,
    top_k: int = 5,
    canonical_only: bool = True,
) -> tuple[QueryPlan, list[StoredDocument], list[RetrievedChunk]]:
    """Run both paths and return ``(plan, matching_docs, retrieved_chunks)``."""
    plan = classify_query(question)
    matching_docs = structured_search(plan, store, canonical_only=canonical_only)

    semantic_scope = matching_docs if matching_docs else list(
        store.canonical_documents() if canonical_only else store.all_documents()
    )
    # Scope semantic search to the structured results when we have any.
    scoped_store = InMemoryDocumentStore(semantic_scope)
    chunks = semantic_search(
        question,
        scoped_store,
        client=client,
        top_k=top_k,
        canonical_only=False,  # already scoped
    )
    return plan, matching_docs, chunks


__all__ = [
    "DocumentStore",
    "InMemoryDocumentStore",
    "QueryPlan",
    "RetrievedChunk",
    "StoredDocument",
    "classify_query",
    "hybrid_search",
    "semantic_search",
    "structured_search",
]
