from __future__ import annotations

from datetime import date

from ctl_agent.extraction.lease_extractor import extract_lease
from ctl_agent.ingestion.triage import TriageRecord
from ctl_agent.resolution.lineage import (
    DocumentEvidence,
    detect_execution,
    determine_lineage_role,
    resolve_group_lineage,
)
from ctl_agent.schema.common import DocumentType, LineageRole


def _triage(text: str, filename: str, mtime: str = "2024-01-01T00:00:00+00:00") -> TriageRecord:
    return TriageRecord(
        file_id=filename.split(".", 1)[0][:12],
        sha256="0" * 64,
        original_path=f"/tmp/{filename}",
        filename=filename,
        suffix=".pdf",
        size_bytes=1024,
        mtime=mtime,
        page_count=1,
        first_page_text=text,
        needs_ocr=False,
        doc_type_guess="base_lease",
        doc_type_guess_score=0.9,
    )


def _make_extraction(triage: TriageRecord, doc_type: DocumentType):
    return extract_lease(triage, document_type=doc_type)


def test_detect_execution_draft_filename_not_executed() -> None:
    rec = _triage("draft only", "walgreens_maple_DRAFT_v2.pdf")
    ext = _make_extraction(rec, DocumentType.BASE_LEASE)
    executed, exec_date, conf, reasons = detect_execution(ext, rec)
    assert executed is False
    assert "draft marker" in " ".join(reasons)


def test_detect_execution_signature_block_marks_executed() -> None:
    rec = _triage(
        "LEASE AGREEMENT\n"
        "execution_date: 2018-12-15\n"
        "By: John Smith\n"
        "/s/ Jane Doe\n",
        "lease_2018-12-15.pdf",
    )
    ext = _make_extraction(rec, DocumentType.BASE_LEASE)
    executed, exec_date, conf, _ = detect_execution(ext, rec)
    assert executed is True
    assert exec_date == date(2018, 12, 15)
    assert conf in {"high", "medium"}


def test_determine_lineage_role_for_amendment() -> None:
    rec = _triage(
        "FIRST AMENDMENT to lease\nBy: John Smith\n/s/ Jane Doe\n",
        "first_amendment_2021.pdf",
    )
    ext = _make_extraction(rec, DocumentType.AMENDMENT)
    role, seq = determine_lineage_role(ext, rec, is_executed=True)
    assert role == LineageRole.AMENDMENT
    assert seq == 1


def test_determine_lineage_role_for_ancillary_snda() -> None:
    rec = _triage("SNDA agreement", "snda.pdf")
    ext = _make_extraction(rec, DocumentType.SNDA)
    role, seq = determine_lineage_role(ext, rec, is_executed=True)
    assert role == LineageRole.ANCILLARY
    assert seq is None


def test_resolve_group_lineage_on_full_walgreens_scenario() -> None:
    fixtures: list[tuple[str, str, DocumentType]] = [
        (
            "LEASE AGREEMENT DRAFT\nTenant: Walgreen Co.\nProperty: 123 Maple Street\n",
            "walgreens_maple_st_DRAFT_v2.pdf",
            DocumentType.BASE_LEASE,
        ),
        (
            "LEASE AGREEMENT\nexecution_date: 2018-12-15\nTenant: Walgreen Co.\n"
            "Property: 123 Maple Street\nBy: John Smith\n/s/ Jane Doe\n",
            "Walgreens_Maple_Street_Lease_EXECUTED_12-15-18.pdf",
            DocumentType.BASE_LEASE,
        ),
        (
            "FIRST AMENDMENT to lease\nexecution_date: 2021-03-18\nBy: John Smith\n/s/ Jane Doe\n",
            "First_Amendment_Walgreens_Maple_2021-03-18.pdf",
            DocumentType.AMENDMENT,
        ),
        (
            "SECOND AMENDMENT to lease\nexecution_date: 2023-11-04\nBy: John Smith\n",
            "Second_Amendment_Walgreens_EXECUTED_2023-11-04.pdf",
            DocumentType.AMENDMENT,
        ),
        (
            "ESTOPPEL CERTIFICATE\nBy: John Smith\n",
            "Estoppel_Walgreens_Maple_2024.pdf",
            DocumentType.ESTOPPEL,
        ),
        (
            "SUBORDINATION, NON-DISTURBANCE AGREEMENT\nBy: John Smith\n",
            "SNDA_Walgreens_Maple_2024.pdf",
            DocumentType.SNDA,
        ),
    ]
    evidence = []
    for idx, (text, name, doc_type) in enumerate(fixtures):
        rec = _triage(text, name, mtime=f"20{20+idx:02d}-01-01T00:00:00+00:00")
        ext = _make_extraction(rec, doc_type)
        # Ensure unique document_id per document.
        ext.document_id = name[:12]
        evidence.append(DocumentEvidence(extraction=ext, triage=rec))

    records = resolve_group_lineage(1, evidence)
    by_name = {r.document_id: r for r in records}

    draft = by_name[fixtures[0][1][:12]]
    executed_base = by_name[fixtures[1][1][:12]]
    first_amend = by_name[fixtures[2][1][:12]]
    second_amend = by_name[fixtures[3][1][:12]]
    estoppel = by_name[fixtures[4][1][:12]]
    snda = by_name[fixtures[5][1][:12]]

    assert draft.is_executed is False
    assert draft.lineage_role == LineageRole.DRAFT
    assert draft.is_canonical is False

    assert executed_base.is_executed is True
    assert executed_base.lineage_role == LineageRole.BASE
    assert executed_base.is_canonical is True

    assert first_amend.lineage_role == LineageRole.AMENDMENT
    assert first_amend.amendment_sequence == 1
    assert first_amend.is_canonical is True

    assert second_amend.lineage_role == LineageRole.AMENDMENT
    assert second_amend.amendment_sequence == 2
    assert second_amend.is_canonical is True

    assert estoppel.lineage_role == LineageRole.ANCILLARY
    assert estoppel.is_canonical is False

    assert snda.lineage_role == LineageRole.ANCILLARY
    assert snda.is_canonical is False


def test_resolve_group_lineage_supersedes_older_executed_base() -> None:
    """Two executed base leases in the same group: later wins, earlier is superseded."""
    triages = [
        _triage(
            "LEASE AGREEMENT\nexecution_date: 2018-12-15\nBy: X\n/s/ Y\n",
            "base_v1.pdf",
        ),
        _triage(
            "LEASE AGREEMENT\nexecution_date: 2019-06-01\nBy: X\n/s/ Y\n",
            "base_v2.pdf",
        ),
    ]
    evidence = []
    for rec in triages:
        ext = extract_lease(rec, document_type=DocumentType.BASE_LEASE)
        ext.document_id = rec.filename[:12]
        evidence.append(DocumentEvidence(extraction=ext, triage=rec))
    records = resolve_group_lineage(1, evidence)
    by_id = {r.document_id: r for r in records}
    older = by_id["base_v1.pdf"[:12]]
    newer = by_id["base_v2.pdf"[:12]]
    assert newer.is_canonical is True
    assert older.is_canonical is False
    assert older.superseded_by == newer.document_id
