from __future__ import annotations

from datetime import date
from decimal import Decimal

from ctl_agent.extraction.lease_extractor import extract_lease
from ctl_agent.extraction.loan_extractor import extract_loan
from ctl_agent.ingestion.triage import TriageRecord
from ctl_agent.schema.common import DocumentType
from ctl_agent.schema.lease import CTLExtraction, PartyRole
from ctl_agent.schema.loan import LoanExtraction


def _triage(first_page_text: str, filename: str = "doc.pdf") -> TriageRecord:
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
        doc_type_guess="base_lease",
        doc_type_guess_score=0.9,
    )


def test_extract_lease_returns_valid_pydantic_model() -> None:
    rec = _triage(
        "LEASE AGREEMENT\n"
        "Tenant: Walgreen Co., a Delaware corporation\n"
        "Property: 123 Maple Street, Anywhere MA\n"
        "execution_date: 2018-12-15\n",
        filename="Walgreens_Lease_EXECUTED_12-15-18.pdf",
    )
    ext = extract_lease(rec)
    assert isinstance(ext, CTLExtraction)
    assert ext.document_id == rec.file_id
    assert ext.document_type == DocumentType.BASE_LEASE
    assert ext.tenant.is_present()
    assert isinstance(ext.tenant.value, PartyRole)


def test_extract_lease_parses_execution_date() -> None:
    rec = _triage(
        "LEASE AGREEMENT\nTenant: Walgreens Co.\n"
        "Property: 123 Main Street\nexecution_date: 2018-12-15\n"
    )
    ext = extract_lease(rec)
    assert ext.execution_date.is_present()
    assert ext.execution_date.value == date(2018, 12, 15)


def test_extract_lease_amendment_document_type() -> None:
    rec = _triage("FIRST AMENDMENT to lease", filename="first_amendment.pdf")
    ext = extract_lease(rec, document_type=DocumentType.AMENDMENT)
    assert ext.document_type == DocumentType.AMENDMENT


def test_extract_loan_returns_valid_model() -> None:
    rec = _triage(
        "LOAN AGREEMENT\nBorrower: CVS Pharmacy Inc.\nLender: Capital Bank\n"
        "Principal: $10,000,000.00\nMaturity: 2035-12-15\n",
        filename="loan.pdf",
    )
    ext = extract_loan(rec)
    assert isinstance(ext, LoanExtraction)
    assert ext.document_type == DocumentType.LOAN_AGREEMENT
    # Stub fills principal = 10000000.00.
    assert ext.principal.is_present()
    assert ext.principal.value == Decimal("10000000.00")
