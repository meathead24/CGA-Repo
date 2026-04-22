from __future__ import annotations

from ctl_agent.extraction.classifier import ClassificationResult, classify
from ctl_agent.ingestion.triage import TriageRecord
from ctl_agent.schema.common import DocumentType


def _triage(first_page_text: str = "", filename: str = "doc.pdf", guess: str = "unknown", score: float = 0.0) -> TriageRecord:
    return TriageRecord(
        file_id="abc123def456",
        sha256="0" * 64,
        original_path=f"/tmp/{filename}",
        filename=filename,
        suffix=".pdf",
        size_bytes=1024,
        mtime="2024-01-01T00:00:00+00:00",
        page_count=1,
        first_page_text=first_page_text,
        needs_ocr=False,
        doc_type_guess=guess,
        doc_type_guess_score=score,
    )


def test_classify_uses_keyword_shortcut_when_confident() -> None:
    rec = _triage(guess="base_lease", score=0.9)
    result = classify(rec)
    assert result.source == "keyword"
    assert result.document_type == DocumentType.BASE_LEASE
    assert result.confidence == "high"


def test_classify_falls_through_to_llm_when_unknown() -> None:
    # LLM stub classifies SNDA-marker text as 'snda'.
    rec = _triage(first_page_text="SUBORDINATION, NON-DISTURBANCE AGREEMENT body")
    result = classify(rec)
    assert result.source == "llm"
    assert result.document_type == DocumentType.SNDA


def test_classify_llm_returns_unknown_when_no_markers() -> None:
    rec = _triage(first_page_text="shopping list: eggs, milk")
    result = classify(rec)
    assert result.source == "llm"
    assert result.document_type == DocumentType.UNKNOWN


def test_classify_returns_correct_type_for_each_marker() -> None:
    # Covers multiple stub markers to demonstrate breadth.
    cases = [
        ("ESTOPPEL CERTIFICATE executed as of today", DocumentType.ESTOPPEL),
        ("HELL-OR-HIGH-WATER provision restated", DocumentType.HOHW),
        ("ENVIRONMENTAL INDEMNITY AGREEMENT", DocumentType.ENVIRONMENTAL_INDEMNITY),
        ("LOAN AGREEMENT between Borrower and Lender", DocumentType.LOAN_AGREEMENT),
        ("GUARANTY OF LEASE by parent co", DocumentType.GUARANTY),
        ("PURCHASE OPTION granted to Tenant", DocumentType.PURCHASE_OPTION),
        ("FIRST AMENDMENT to that certain lease", DocumentType.AMENDMENT),
        ("LEASE AGREEMENT made as of date", DocumentType.BASE_LEASE),
    ]
    for text, expected in cases:
        rec = _triage(first_page_text=text)
        result = classify(rec)
        assert result.document_type == expected, f"failed for {text!r}"


def test_classification_result_serialises() -> None:
    rec = _triage(guess="base_lease", score=0.95)
    result = classify(rec)
    assert isinstance(result, ClassificationResult)
    d = result.to_dict()
    assert d["document_type"] == "base_lease"
    assert d["source"] == "keyword"
