"""Loan-agreement extraction schema.

Mirrors :class:`CTLExtraction` but keyed on loan-side covenants rather than
lease terms. CTL structures almost always have both a lease and a loan,
and the loan has its own covenant set the lease schema cannot represent.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .common import DocumentType, ExtractedField
from .lease import PartyRole

TextField = ExtractedField[str]
DateField = ExtractedField[date]
DecimalField = ExtractedField[Decimal]
IntField = ExtractedField[int]
BoolField = ExtractedField[bool]


class FinancialCovenant(BaseModel):
    """One covenant with its threshold and test frequency."""

    model_config = ConfigDict(frozen=True)

    name: Literal["DSCR", "LTV", "DY", "debt_yield", "min_nw", "other"]
    threshold: Decimal | None
    comparator: Literal[">=", ">", "<=", "<", "="] | None = None
    test_frequency: str | None = None  # e.g. "quarterly"
    cure_mechanics: str | None = None
    description: str | None = None


class EventOfDefault(BaseModel):
    """A clause-level event of default."""

    model_config = ConfigDict(frozen=True)

    label: str  # e.g. "payment", "bankruptcy", "change_of_control"
    cure_period_days: int | None = None
    description: str


class LoanExtraction(BaseModel):
    """Structured extraction output for a loan / credit agreement / note."""

    model_config = ConfigDict(frozen=False)

    # --- Bookkeeping ---------------------------------------------------
    document_id: str = Field(..., description="SHA-256 prefix of the source file.")
    document_type: DocumentType

    # --- Parties -------------------------------------------------------
    borrower: ExtractedField[PartyRole]
    lender: ExtractedField[PartyRole]
    guarantor: ExtractedField[PartyRole] | None = None

    # --- Economic terms ------------------------------------------------
    principal: DecimalField
    interest_rate_type: TextField  # "fixed", "floating", "hybrid"
    interest_rate_fixed: DecimalField  # APR as decimal (e.g. 0.0625)
    interest_rate_spread_bps: IntField  # over index when floating
    interest_rate_index: TextField  # e.g. "SOFR", "LIBOR" (legacy)
    origination_date: DateField
    maturity_date: DateField
    amortization_type: TextField  # "30/360 fixed", "interest-only", "partial IO", …
    amortization_months: IntField

    # --- Covenants -----------------------------------------------------
    financial_covenants: ExtractedField[list[FinancialCovenant]]
    reporting_frequency: TextField

    # --- Cash management ----------------------------------------------
    cash_trap_trigger: TextField
    lockbox_required: BoolField
    reserves_required: ExtractedField[list[str]]

    # --- Defaults / remedies ------------------------------------------
    events_of_default: ExtractedField[list[EventOfDefault]]

    # --- Prepayment ---------------------------------------------------
    prepayment_type: TextField  # "yield maintenance", "defeasance", "open", …
    prepayment_lockout_months: IntField
    defeasance_provisions: TextField
