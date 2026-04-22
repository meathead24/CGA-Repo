"""Test fixtures shared across the suite."""

from __future__ import annotations

from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _force_llm_stub(monkeypatch: pytest.MonkeyPatch) -> None:
    """All tests run against the offline LLM stub."""
    monkeypatch.setenv("LLM_STUB_MODE", "true")


@pytest.fixture
def tmp_corpus(tmp_path: Path) -> Path:
    """Lay down a synthetic corpus covering the interesting lineage cases."""
    root = tmp_path / "corpus"
    root.mkdir()

    # Use .txt rather than .pdf so the triage layer can actually read the
    # body without pdftotext — it's a realistic stand-in for the "after
    # pdftotext" output in production.
    fixtures: dict[str, str] = {
        "walgreens_maple_st_DRAFT_v2.txt": (
            "LEASE AGREEMENT DRAFT\n"
            "Tenant: Walgreen Co., a Delaware corporation\n"
            "Landlord: Maple Holdings LLC\n"
            "Property: 123 Maple Street, Anywhere, MA 02100\n"
            "Dated as of: 2018-12-01 (draft)\n"
            "No signatures present.\n"
        ),
        "Walgreens_Maple_Street_Lease_EXECUTED_12-15-18.txt": (
            "LEASE AGREEMENT\n"
            "This Lease Agreement is entered into this 15th day of December, 2018\n"
            "Tenant: Walgreen Co., a Delaware corporation\n"
            "Landlord: Maple Holdings LLC\n"
            "Property: 123 Maple Street, Anywhere, MA 02100\n"
            "Initial Term: 20 years\n"
            "Annual Rent: $100,000.00\n"
            "execution_date: 2018-12-15\n"
            "By: John Smith\n"
            "/s/ Jane Doe\n"
        ),
        "First_Amendment_Walgreens_Maple_2021-03-18.txt": (
            "FIRST AMENDMENT TO LEASE\n"
            "This First Amendment is dated as of March 18, 2021\n"
            "Tenant: Walgreen Co.\n"
            "Landlord: Maple Holdings LLC\n"
            "Property: 123 Maple Street, Anywhere, MA\n"
            "execution_date: 2021-03-18\n"
            "By: John Smith\n"
            "/s/ Jane Doe\n"
        ),
        "Second_Amendment_Walgreens_EXECUTED_2023-11-04.txt": (
            "SECOND AMENDMENT TO LEASE\n"
            "This Second Amendment is dated as of November 4, 2023\n"
            "Tenant: Walgreens Co.\n"
            "Landlord: Maple Holdings LLC\n"
            "Property: 123 Maple Street, Anywhere, MA\n"
            "execution_date: 2023-11-04\n"
            "By: John Smith\n"
        ),
        "Estoppel_Walgreens_Maple_2024.txt": (
            "ESTOPPEL CERTIFICATE\n"
            "Tenant: Walgreen Co.\n"
            "Property: 123 Maple Street, Anywhere, MA\n"
            "By: John Smith\n"
        ),
        "SNDA_Walgreens_Maple_2024.txt": (
            "SUBORDINATION, NON-DISTURBANCE AND ATTORNMENT AGREEMENT\n"
            "Tenant: Walgreen Co.\n"
            "Property: 123 Maple Street, Anywhere, MA\n"
            "By: John Smith\n"
        ),
        "CVS_Oak_Ave_Loan_Agreement_2020.txt": (
            "LOAN AGREEMENT\n"
            "Borrower: CVS Pharmacy Inc.\n"
            "Lender: Capital Bank\n"
            "Property: 45 Oak Avenue, Somewhere, CA\n"
            "Principal: $10,000,000.00\n"
            "Maturity: 2035-12-15\n"
            "By: Lender Officer\n"
        ),
        "random_file.txt": "Not a legal document at all.",
        "duplicate_copy.txt": (
            "LEASE AGREEMENT\n"
            "This Lease Agreement is entered into this 15th day of December, 2018\n"
            "Tenant: Walgreen Co., a Delaware corporation\n"
            "Landlord: Maple Holdings LLC\n"
            "Property: 123 Maple Street, Anywhere, MA 02100\n"
            "Initial Term: 20 years\n"
            "Annual Rent: $100,000.00\n"
            "execution_date: 2018-12-15\n"
            "By: John Smith\n"
            "/s/ Jane Doe\n"
        ),
    }
    for name, body in fixtures.items():
        (root / name).write_text(body, encoding="utf-8")
    return root
