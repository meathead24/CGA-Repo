"""Cited, supersession-aware answer generation.

Given retrieved chunks (Layer 4 structured + semantic output), produce a
:class:`AnswerResponse` with:

* ``answer_text``        — LLM narrative, or a stub version in tests.
* ``citations``          — list of :class:`Citation` from canonical documents.
* ``superseded_warning`` — True when an amendment changes a cited provision.
* ``filtered_documents`` — count of superseded / draft docs the retriever
                           excluded from consideration.
"""

from __future__ import annotations

import json
from dataclasses import dataclass

from pydantic import BaseModel

from ..extraction.llm_client import LLMClient
from ..schema.common import Citation, LineageRole
from .hybrid_search import RetrievedChunk, StoredDocument

_ANSWER_SYSTEM_PROMPT = """You answer questions over a credit-tenant-lease
document corpus. You MUST respond with JSON of the form:

  { "answer": "<narrative answer>",
    "citations": [ { "document_id": "...", "section": "...", "page": N,
                     "quote": "..." } ],
    "superseded_warning": false }

Rules:
  - Quote verbatim from the retrieved passages; do not paraphrase citations.
  - If the only relevant text is from a superseded document, set
    superseded_warning=true and explain what currently controls.
  - If the retrieved passages do not answer the question, say so explicitly.
"""


@dataclass
class AnswerCitation:
    document_id: str
    section: str | None
    page: int | None
    quote: str


class AnswerResponse(BaseModel):
    question: str
    answer_text: str
    citations: list[Citation]
    superseded_warning: bool
    filtered_document_count: int
    used_document_ids: list[str]


def _build_user_prompt(
    question: str,
    chunks: list[RetrievedChunk],
    docs: list[StoredDocument],
) -> str:
    passages = []
    for chunk in chunks:
        passages.append(
            {
                "document_id": chunk.document_id,
                "lineage_role": chunk.lineage_role.value if chunk.lineage_role else None,
                "text": chunk.chunk_text,
                "score": round(chunk.score, 4),
            }
        )
    doc_summaries = []
    for doc in docs:
        summary = {
            "document_id": doc.document_id,
            "filename": doc.filename,
            "lineage_role": doc.lineage.lineage_role.value if doc.lineage else None,
            "amendment_sequence": doc.lineage.amendment_sequence if doc.lineage else None,
            "execution_date": (doc.lineage.execution_date.isoformat() if doc.lineage and doc.lineage.execution_date else None),
        }
        doc_summaries.append(summary)
    return json.dumps(
        {"question": question, "passages": passages, "documents": doc_summaries},
        ensure_ascii=False,
    )


def compose_answer(
    question: str,
    store_chunks: list[RetrievedChunk],
    matching_documents: list[StoredDocument],
    *,
    filtered_document_count: int = 0,
    client: LLMClient | None = None,
) -> AnswerResponse:
    """Compose a :class:`AnswerResponse` from retrieval output."""
    client = client or LLMClient()
    used_doc_ids = sorted({c.document_id for c in store_chunks} | {d.document_id for d in matching_documents})

    # Supersession warning: any retrieved chunk came from a non-base, non-amendment role?
    superseded_warning = any(
        c.lineage_role is None or c.lineage_role in {LineageRole.DRAFT, LineageRole.UNKNOWN}
        for c in store_chunks
    )
    # Also warn when a matching amendment is present AND the passages are from base.
    roles_in_answer = {c.lineage_role for c in store_chunks}
    has_amendment = any(d.lineage and d.lineage.lineage_role == LineageRole.AMENDMENT for d in matching_documents)
    if has_amendment and LineageRole.AMENDMENT not in roles_in_answer and LineageRole.BASE in roles_in_answer:
        superseded_warning = True

    if client.is_stubbed or not store_chunks:
        return _stub_answer(
            question,
            store_chunks,
            matching_documents,
            filtered_document_count,
            used_doc_ids,
            superseded_warning,
        )

    resp = client.complete_json(
        _ANSWER_SYSTEM_PROMPT,
        _build_user_prompt(question, store_chunks, matching_documents),
        temperature=0.1,
        max_tokens=1024,
    )
    data = resp.structured or {}
    raw_citations = data.get("citations") or []
    citations: list[Citation] = []
    for raw in raw_citations:
        if not isinstance(raw, dict):
            continue
        quote = str(raw.get("quote") or "").strip()
        if not quote:
            continue
        page_raw = raw.get("page")
        try:
            page = int(page_raw) if page_raw not in (None, "") else None
        except (TypeError, ValueError):
            page = None
        citations.append(Citation(quote=quote, page=page, section=raw.get("section") or None))
    return AnswerResponse(
        question=question,
        answer_text=str(data.get("answer", "")).strip() or "(no answer produced)",
        citations=citations,
        superseded_warning=bool(data.get("superseded_warning", superseded_warning)),
        filtered_document_count=filtered_document_count,
        used_document_ids=used_doc_ids,
    )


def _stub_answer(
    question: str,
    chunks: list[RetrievedChunk],
    matching_documents: list[StoredDocument],
    filtered_document_count: int,
    used_doc_ids: list[str],
    superseded_warning: bool,
) -> AnswerResponse:
    """A deterministic, schema-valid answer used by tests."""
    if not chunks and not matching_documents:
        return AnswerResponse(
            question=question,
            answer_text=(
                "No canonical documents match this question. The retriever found "
                f"{filtered_document_count} superseded or draft documents, which were filtered out."
            ),
            citations=[],
            superseded_warning=False,
            filtered_document_count=filtered_document_count,
            used_document_ids=[],
        )
    top_chunk = chunks[0] if chunks else None
    snippet = (top_chunk.chunk_text if top_chunk else matching_documents[0].text_chunks[:1][0] if matching_documents and matching_documents[0].text_chunks else "")
    narrative_lines = [
        f"Q: {question}",
        f"Retrieved {len(matching_documents)} canonical documents matching the query.",
    ]
    if superseded_warning:
        narrative_lines.append(
            "Warning: relevant provisions may have been amended — review the "
            "amendment citations below before relying on the base-lease text."
        )
    narrative = "\n".join(narrative_lines)
    citations: list[Citation] = []
    if snippet:
        citations.append(Citation(quote=snippet[:500], page=None, section=None))
    return AnswerResponse(
        question=question,
        answer_text=narrative,
        citations=citations,
        superseded_warning=superseded_warning,
        filtered_document_count=filtered_document_count,
        used_document_ids=used_doc_ids,
    )


__all__ = ["AnswerResponse", "compose_answer"]
