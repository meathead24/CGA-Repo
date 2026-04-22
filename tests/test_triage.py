from __future__ import annotations

from pathlib import Path

from ctl_agent.ingestion.inventory import build_manifest
from ctl_agent.ingestion.triage import guess_doc_type, triage_record


def test_guess_doc_type_prefers_text_over_filename() -> None:
    doc_type, score = guess_doc_type(
        "SUBORDINATION, NON-DISTURBANCE AND ATTORNMENT AGREEMENT",
        "some_file.pdf",
    )
    assert doc_type == "snda"
    assert score >= 0.9


def test_guess_doc_type_falls_back_to_filename() -> None:
    doc_type, score = guess_doc_type("", "walgreens_first_amendment_2021.pdf")
    assert doc_type == "amendment"
    assert score == 0.6


def test_guess_doc_type_unknown_when_nothing_matches() -> None:
    doc_type, score = guess_doc_type("just a random text", "random.txt")
    assert doc_type == "unknown"
    assert score == 0.0


def test_triage_record_flags_plain_text_as_not_ocr(tmp_corpus: Path) -> None:
    records = build_manifest(tmp_corpus)
    text_record = next(r for r in records if r.filename == "random_file.txt")
    triaged = triage_record(text_record)
    assert triaged.suffix == ".txt"
    assert triaged.needs_ocr is False
    # "random text" shouldn't match any keyword rule.
    assert triaged.doc_type_guess == "unknown"


def test_triage_record_identifies_base_lease(tmp_corpus: Path) -> None:
    records = build_manifest(tmp_corpus)
    lease = next(
        r for r in records if r.filename == "Walgreens_Maple_Street_Lease_EXECUTED_12-15-18.txt"
    )
    triaged = triage_record(lease)
    # The fixture body begins "LEASE AGREEMENT" which matches the base_lease rule.
    assert triaged.doc_type_guess == "base_lease"
    assert triaged.page_count is None  # non-PDF, no pdfinfo call
    assert triaged.needs_ocr is False
