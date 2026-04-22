from __future__ import annotations

from ctl_agent.extraction.lease_extractor import extract_lease
from ctl_agent.extraction.llm_client import LLMClient
from ctl_agent.ingestion.triage import TriageRecord
from ctl_agent.resolution.grouping import group_documents
from ctl_agent.resolution.lineage import DocumentEvidence, resolve_group_lineage
from ctl_agent.retrieval.answer import AnswerResponse, compose_answer
from ctl_agent.retrieval.hybrid_search import (
    InMemoryDocumentStore,
    StoredDocument,
    classify_query,
    hybrid_search,
)
from ctl_agent.schema.common import DocumentType


def _triage(text: str, filename: str) -> TriageRecord:
    return TriageRecord(
        file_id=filename.split(".", 1)[0][:12],
        sha256="0" * 64,
        original_path=f"/tmp/{filename}",
        filename=filename,
        suffix=".pdf",
        size_bytes=1024,
        mtime="2024-01-01T00:00:00+00:00",
        page_count=1,
        first_page_text=text,
        needs_ocr=False,
        doc_type_guess="base_lease",
        doc_type_guess_score=0.9,
    )


def _build_store() -> InMemoryDocumentStore:
    llm = LLMClient()
    fixtures: list[tuple[str, str, DocumentType, str]] = [
        (
            "LEASE AGREEMENT\nexecution_date: 2018-12-15\nTenant: Walgreen Co.\n"
            "Property: 123 Maple Street\nsublease requires landlord consent\n"
            "By: X\n/s/ Y\n",
            "walgreens_base_2018.pdf",
            DocumentType.BASE_LEASE,
            "Sublease requires Landlord consent per Section 15.2 of the base lease.",
        ),
        (
            "FIRST AMENDMENT\nexecution_date: 2021-03-18\nTenant: Walgreen Co.\n"
            "Property: 123 Maple Street\nsublease to affiliates without consent\n"
            "By: X\n/s/ Y\n",
            "walgreens_amendment_2021.pdf",
            DocumentType.AMENDMENT,
            "Section 4 of the First Amendment permits affiliate sublease without Landlord consent.",
        ),
    ]
    evidence = []
    docs: list[StoredDocument] = []
    for text, name, doc_type, chunk in fixtures:
        rec = _triage(text, name)
        ext = extract_lease(rec, document_type=doc_type)
        ext.document_id = name[:12]
        evidence.append(DocumentEvidence(extraction=ext, triage=rec))
        emb = llm.embed([chunk])[0]
        docs.append(
            StoredDocument(
                document_id=ext.document_id,
                extraction=ext,
                lineage=None,  # filled in below
                text_chunks=[chunk],
                embeddings=[emb],
                filename=name,
            )
        )

    # Group + resolve lineage, then stitch back onto the stored docs.
    groups = group_documents([d.extraction for d in docs])
    lineages = resolve_group_lineage(groups[0].group_id, evidence)
    by_id = {rec.document_id: rec for rec in lineages}
    for d in docs:
        d.lineage = by_id[d.document_id]

    return InMemoryDocumentStore(docs)


def test_classify_query_returns_hybrid_for_known_tenant() -> None:
    plan = classify_query("what do Walgreens leases require on sublease?")
    assert plan.mode == "hybrid"
    assert plan.filters.get("tenant") == "walgreens"


def test_classify_query_returns_semantic_for_narrative() -> None:
    plan = classify_query("casualty clauses tying payoff to loss threshold")
    assert plan.mode == "semantic"
    assert plan.filters == {}


def test_hybrid_search_filters_to_canonical_documents() -> None:
    store = _build_store()
    plan, docs, chunks = hybrid_search("What do Walgreens leases say about sublease?", store)
    assert plan.mode == "hybrid"
    assert all(d.is_canonical() for d in docs)
    assert chunks, "expected at least one retrieved chunk"


def test_hybrid_search_excludes_non_canonical() -> None:
    from dataclasses import replace

    store = _build_store()
    # Flip the amendment to non-canonical; retrieval should drop it.
    for doc in store.all_documents():
        if "amendment" in (doc.filename or ""):
            assert doc.lineage is not None
            doc.lineage = replace(doc.lineage, is_canonical=False)
    _, docs, chunks = hybrid_search("sublease rules", store)
    assert all(d.is_canonical() for d in docs)
    assert not any("amendment" in (d.filename or "") for d in docs)


def test_compose_answer_returns_schema_valid_response() -> None:
    store = _build_store()
    plan, docs, chunks = hybrid_search("Walgreens sublease", store)
    resp = compose_answer("Walgreens sublease?", chunks, docs, filtered_document_count=0)
    assert isinstance(resp, AnswerResponse)
    assert resp.question == "Walgreens sublease?"
    # Stub mode must produce a non-empty answer.
    assert resp.answer_text
