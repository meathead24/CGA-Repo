"""Integration test covering the full Layer 1 → 4 pipeline against the
synthetic ``tmp_corpus`` fixture.

This is the Session 10 deliverable from the build plan.
"""

from __future__ import annotations

from pathlib import Path

from ctl_agent.extraction.classifier import classify
from ctl_agent.extraction.lease_extractor import extract_lease
from ctl_agent.extraction.llm_client import LLMClient
from ctl_agent.extraction.loan_extractor import extract_loan
from ctl_agent.ingestion.inventory import build_manifest
from ctl_agent.ingestion.triage import triage_record
from ctl_agent.resolution.grouping import group_documents
from ctl_agent.resolution.lineage import DocumentEvidence, resolve_group_lineage
from ctl_agent.retrieval.answer import AnswerResponse, compose_answer
from ctl_agent.retrieval.hybrid_search import InMemoryDocumentStore, StoredDocument, hybrid_search
from ctl_agent.schema.common import DocumentType, LineageRole


def test_full_pipeline_on_synthetic_corpus(tmp_corpus: Path) -> None:
    # --- Layer 1: inventory + triage -----------------------------------
    records = build_manifest(tmp_corpus)
    assert records, "synthetic corpus yielded zero records"
    triaged = [triage_record(r) for r in records]

    # Skip the clearly non-legal plain text file for downstream layers.
    triaged = [t for t in triaged if t.filename != "random_file.txt"]

    # --- Layer 2: classify + extract ----------------------------------
    llm = LLMClient()
    lease_evidence = []
    loan_docs: list[StoredDocument] = []
    lease_docs: list[StoredDocument] = []
    for t in triaged:
        verdict = classify(t, client=llm)
        if verdict.document_type == DocumentType.LOAN_AGREEMENT:
            ext = extract_loan(t, client=llm, document_type=verdict.document_type)
            ext.document_id = t.file_id
            emb = llm.embed([t.first_page_text])[0]
            loan_docs.append(
                StoredDocument(
                    document_id=ext.document_id,
                    extraction=ext,
                    lineage=None,
                    text_chunks=[t.first_page_text],
                    embeddings=[emb],
                    filename=t.filename,
                )
            )
        else:
            ext = extract_lease(t, client=llm, document_type=verdict.document_type)
            ext.document_id = t.file_id
            emb = llm.embed([t.first_page_text])[0]
            lease_docs.append(
                StoredDocument(
                    document_id=ext.document_id,
                    extraction=ext,
                    lineage=None,
                    text_chunks=[t.first_page_text],
                    embeddings=[emb],
                    filename=t.filename,
                )
            )
            lease_evidence.append(
                DocumentEvidence(extraction=ext, triage=t),
            )

    assert lease_docs, "expected at least one lease-side extraction"
    assert loan_docs, "expected the loan agreement to be classified correctly"

    # --- Layer 3: grouping + lineage ----------------------------------
    groups = group_documents([d.extraction for d in lease_docs])
    assert groups, "grouping produced no output"
    # The Walgreens fixtures should collapse into one group.
    walgreens_groups = [g for g in groups if "walgreen" in g.tenant_key]
    assert len(walgreens_groups) == 1, f"expected 1 walgreens group, got {walgreens_groups}"

    # Map document_id -> evidence for fast lookup.
    evidence_by_id = {e.extraction.document_id: e for e in lease_evidence}
    all_lineages = []
    for group in groups:
        evidences = [evidence_by_id[d] for d in group.document_ids if d in evidence_by_id]
        all_lineages.extend(resolve_group_lineage(group.group_id, evidences))

    lineage_by_id = {rec.document_id: rec for rec in all_lineages}
    for doc in lease_docs:
        doc.lineage = lineage_by_id.get(doc.document_id)

    # At least one canonical base or amendment should emerge per group.
    canonical_walgreens = [
        d for d in lease_docs
        if d.lineage and d.lineage.is_canonical and d.lineage.lineage_role in {LineageRole.BASE, LineageRole.AMENDMENT}
    ]
    assert canonical_walgreens, "no canonical base/amendment marked for Walgreens"

    # --- Layer 4: retrieval + answer ----------------------------------
    store = InMemoryDocumentStore(lease_docs + loan_docs)
    plan, docs, chunks = hybrid_search("What do Walgreens leases say?", store)
    resp = compose_answer("What do Walgreens leases say?", chunks, docs, filtered_document_count=0)
    assert isinstance(resp, AnswerResponse)
    assert resp.used_document_ids, "expected answer to cite at least one document"
    # All cited docs must be canonical.
    canonical_ids = {d.document_id for d in store.canonical_documents()}
    for doc_id in resp.used_document_ids:
        assert doc_id in canonical_ids, f"{doc_id} is not canonical"
