"""Lease-centric extraction schema (the 25 Phase 0 fields).

Every field is an :class:`ExtractedField` so the payload carries per-field
confidence and citations. Downstream layers never look at raw LLM output —
they only look at the structured :class:`CTLExtraction` object.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .common import DocumentType, ExtractedField

# Type aliases for readability.
DateField = ExtractedField[date]
TextField = ExtractedField[str]
DecimalField = ExtractedField[Decimal]
IntField = ExtractedField[int]
BoolField = ExtractedField[bool]
ListStrField = ExtractedField[list[str]]


class RentSchedule(BaseModel):
    """A single period in the rent escalation ladder."""

    model_config = ConfigDict(frozen=True)

    start_date: date
    end_date: date | None = None
    annual_amount: Decimal
    note: str | None = None


class PartyRole(BaseModel):
    """Named party with its role in the transaction."""

    model_config = ConfigDict(frozen=True)

    legal_name: str
    role: Literal["landlord", "tenant", "guarantor", "lender", "other"]
    entity_type: str | None = None  # e.g. "Delaware LLC"


class CTLExtraction(BaseModel):
    """Structured extraction output for a lease or lease amendment.

    25 fields total. ``document_type`` and ``document_id`` are bookkeeping;
    the remaining 23 are the Phase 0 schema.
    """

    model_config = ConfigDict(frozen=False)

    # --- Bookkeeping ---------------------------------------------------
    document_id: str = Field(..., description="SHA-256 prefix of the source file.")
    document_type: DocumentType = Field(..., description="Classifier output.")

    # --- Identity ------------------------------------------------------
    tenant: ExtractedField[PartyRole]
    landlord: ExtractedField[PartyRole]
    guarantor: ExtractedField[PartyRole] | None = None
    property_address: TextField
    property_city: TextField
    property_state: TextField
    property_zip: TextField

    # --- Term ----------------------------------------------------------
    execution_date: DateField
    commencement_date: DateField
    expiration_date: DateField
    initial_term_years: IntField
    renewal_options: ExtractedField[list[str]]

    # --- Rent ----------------------------------------------------------
    initial_annual_rent: DecimalField
    rent_escalation_type: TextField  # e.g. "fixed bumps", "CPI", "flat"
    rent_schedule: ExtractedField[list[RentSchedule]]

    # --- Legal protections --------------------------------------------
    snda_required: BoolField
    hohw_present: BoolField
    assignment_permitted: BoolField
    sublease_permitted: BoolField
    sublease_consent_required: BoolField

    # --- Casualty / condemnation --------------------------------------
    casualty_termination_threshold: TextField
    condemnation_termination_threshold: TextField
    tenant_restoration_obligation: BoolField

    # --- Purchase option ----------------------------------------------
    purchase_option_present: BoolField
    purchase_option_terms: TextField

    # --- Financial reporting ------------------------------------------
    financial_reporting_required: BoolField
    financial_reporting_frequency: TextField

    # --- Amendment metadata (only meaningful when document_type == AMENDMENT) -
    amends_document_id: TextField | None = None
    amendment_sequence: IntField | None = None
