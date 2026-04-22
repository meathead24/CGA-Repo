"""HTTP-level tests against the FastAPI app, running against the in-memory store."""

from __future__ import annotations

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient  # noqa: E402

from ctl_agent.api.main import create_app  # noqa: E402
from ctl_agent.extraction.lease_extractor import extract_lease  # noqa: E402
from ctl_agent.extraction.llm_client import LLMClient  # noqa: E402
from ctl_agent.ingestion.triage import TriageRecord  # noqa: E402
from ctl_agent.resolution.grouping import group_documents  # noqa: E402
from ctl_agent.resolution.lineage import DocumentEvidence, resolve_group_lineage  # noqa: E402
from ctl_agent.retrieval.hybrid_search import InMemoryDocumentStore, StoredDocument  # noqa: E402
from ctl_agent.schema.common import DocumentType  # noqa: E402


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


def _populated_store() -> InMemoryDocumentStore:
    llm = LLMClient()
    fixtures = [
        (
            "LEASE AGREEMENT\nexecution_date: 2018-12-15\nTenant: Walgreen Co.\n"
            "Property: 123 Maple Street\nBy: X\n/s/ Y\n",
            "base.pdf",
            DocumentType.BASE_LEASE,
        ),
        (
            "FIRST AMENDMENT\nexecution_date: 2021-03-18\nTenant: Walgreen Co.\n"
            "Property: 123 Maple Street\nBy: X\n/s/ Y\n",
            "amend.pdf",
            DocumentType.AMENDMENT,
        ),
    ]
    evidence = []
    docs: list[StoredDocument] = []
    for text, name, dt in fixtures:
        rec = _triage(text, name)
        ext = extract_lease(rec, client=llm, document_type=dt)
        ext.document_id = name.replace(".pdf", "")
        evidence.append(DocumentEvidence(extraction=ext, triage=rec))
        emb = llm.embed([text])[0]
        docs.append(
            StoredDocument(
                document_id=ext.document_id,
                extraction=ext,
                lineage=None,
                text_chunks=[text],
                embeddings=[emb],
                filename=name,
            )
        )

    groups = group_documents([d.extraction for d in docs])
    lineages = resolve_group_lineage(groups[0].group_id, evidence)
    by_id = {rec.document_id: rec for rec in lineages}
    for d in docs:
        d.lineage = by_id[d.document_id]
    return InMemoryDocumentStore(docs)


def test_healthz() -> None:
    app = create_app()
    client = TestClient(app)
    r = client.get("/healthz")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_documents_endpoint_returns_lineage() -> None:
    app = create_app(store=_populated_store())
    client = TestClient(app)
    r = client.get("/documents")
    assert r.status_code == 200
    rows = r.json()
    assert len(rows) == 2
    assert all(row["lineage_role"] in {"base", "amendment"} for row in rows)
    assert any(row["is_canonical"] for row in rows)


def test_query_endpoint_returns_answer_shape() -> None:
    app = create_app(store=_populated_store())
    client = TestClient(app)
    r = client.post("/query", json={"question": "What do Walgreens leases say?"})
    assert r.status_code == 200
    body = r.json()
    assert "answer_text" in body
    assert "citations" in body
    assert "superseded_warning" in body


def test_404_on_unknown_document() -> None:
    app = create_app(store=_populated_store())
    client = TestClient(app)
    r = client.get("/documents/does-not-exist")
    assert r.status_code == 404
