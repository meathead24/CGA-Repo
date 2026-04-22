"""Extract :class:`~ctl_agent.schema.lease.CTLExtraction` from a document.

Ports the Phase 0 extractor pattern: system prompt establishes the 25-field
schema, user prompt ships the document text, LLM returns JSON, then the
critic demotes confidence on any field that looks suspicious.

Everything is stub-friendly: running with ``LLM_STUB_MODE=true`` returns a
synthetic but schema-valid extraction, which is enough to exercise Layers 3
and 4 in tests.
"""

from __future__ import annotations

import json
import logging
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from ..ingestion.triage import TriageRecord
from ..schema.common import Citation, Confidence, DocumentType, ExtractedField
from ..schema.lease import CTLExtraction, PartyRole
from .critic import apply_critic_demotion, critique
from .llm_client import LLMClient

logger = logging.getLogger(__name__)

LEASE_EXTRACTION_SYSTEM_PROMPT = """You extract structured data from commercial
real-estate lease documents. Respond with strict JSON. Every extracted value
must be either a valid value or null. When returning a value, include a
verbatim quote from the document as evidence.

Schema (all fields optional; omit rather than guess when absent):

  tenant: { legal_name, entity_type }
  landlord: { legal_name, entity_type }
  guarantor: { legal_name, entity_type } | null
  property_address, property_city, property_state, property_zip: string
  execution_date, commencement_date, expiration_date: YYYY-MM-DD
  initial_term_years: integer
  renewal_options: [ "string per option" ]
  initial_annual_rent: decimal string (e.g. "100000.00")
  rent_escalation_type: string
  rent_schedule: [ { start_date, end_date, annual_amount, note } ]
  snda_required, hohw_present, assignment_permitted, sublease_permitted,
    sublease_consent_required: boolean
  casualty_termination_threshold, condemnation_termination_threshold: string
  tenant_restoration_obligation: boolean
  purchase_option_present: boolean
  purchase_option_terms: string
  financial_reporting_required: boolean
  financial_reporting_frequency: string

For every extracted scalar, emit an accompanying object
  <field>_evidence: { quote, page, section }
with the verbatim passage.

Return an object with a top-level "fields" key whose value is the schema above.
"""


def extract_lease(
    record: TriageRecord,
    *,
    client: LLMClient | None = None,
    document_type: DocumentType | None = None,
) -> CTLExtraction:
    """Run the extractor + critic and return a :class:`CTLExtraction`."""
    client = client or LLMClient()
    doc_type = document_type or DocumentType.BASE_LEASE
    user_prompt = _build_user_prompt(record)
    resp = client.complete_json(
        LEASE_EXTRACTION_SYSTEM_PROMPT,
        user_prompt,
        temperature=0.0,
        max_tokens=2048,
    )
    data = resp.structured or {}
    extraction = _coerce_extraction(record, doc_type, data)
    report = critique(extraction, client=client)
    apply_critic_demotion(extraction, report)
    return extraction


def _build_user_prompt(record: TriageRecord) -> str:
    return json.dumps(
        {
            "filename": record.filename,
            "first_page_text": record.first_page_text[:8000],
        },
        ensure_ascii=False,
    )


# ---------------------------------------------------------------------------
# JSON → pydantic coercion. Handles partial/unknown data gracefully.
# ---------------------------------------------------------------------------


def _as_decimal(val: Any) -> Decimal | None:
    if val in (None, "", "null"):
        return None
    try:
        return Decimal(str(val))
    except (InvalidOperation, ValueError):
        return None


def _as_date(val: Any) -> date | None:
    if val in (None, "", "null"):
        return None
    if isinstance(val, date):
        return val
    try:
        return datetime.fromisoformat(str(val)).date()
    except ValueError:
        return None


def _as_bool(val: Any) -> bool | None:
    if val is None:
        return None
    if isinstance(val, bool):
        return val
    s = str(val).strip().lower()
    if s in {"true", "yes", "y", "1"}:
        return True
    if s in {"false", "no", "n", "0"}:
        return False
    return None


def _as_int(val: Any) -> int | None:
    if val in (None, "", "null"):
        return None
    try:
        return int(val)
    except (TypeError, ValueError):
        return None


def _as_str(val: Any) -> str | None:
    if val is None:
        return None
    s = str(val).strip()
    return s or None


def _citation_for(field_name: str, data: dict[str, Any]) -> list[Citation]:
    ev = data.get(f"{field_name}_evidence")
    if not isinstance(ev, dict):
        return []
    quote = str(ev.get("quote") or "").strip()
    if not quote:
        return []
    page_raw = ev.get("page")
    try:
        page = int(page_raw) if page_raw not in (None, "") else None
    except (TypeError, ValueError):
        page = None
    section = _as_str(ev.get("section"))
    return [Citation(quote=quote, page=page, section=section)]


def _field(value: Any, citations: list[Citation], *, default_conf: Confidence | None = None) -> ExtractedField[Any]:
    """Bundle ``value`` + ``citations`` into an :class:`ExtractedField`."""
    if value is None:
        return ExtractedField(value=None, confidence=Confidence.NOT_FOUND, citations=[])
    confidence = default_conf or (Confidence.HIGH if citations else Confidence.MEDIUM)
    return ExtractedField(value=value, confidence=confidence, citations=citations)


def _party(value: Any, citations: list[Citation]) -> ExtractedField[PartyRole]:
    if value is None:
        return ExtractedField(value=None, confidence=Confidence.NOT_FOUND, citations=[])
    if isinstance(value, str):
        party = PartyRole(legal_name=value.strip(), role="tenant")
        return ExtractedField(
            value=party,
            confidence=Confidence.MEDIUM if citations else Confidence.LOW,
            citations=citations,
        )
    if isinstance(value, dict) and value.get("legal_name"):
        try:
            role_literal = str(value.get("role") or "tenant")
            if role_literal not in {"landlord", "tenant", "guarantor", "lender", "other"}:
                role_literal = "tenant"
            party = PartyRole(
                legal_name=str(value["legal_name"]),
                role=role_literal,  # type: ignore[arg-type]
                entity_type=_as_str(value.get("entity_type")),
            )
            return ExtractedField(
                value=party,
                confidence=Confidence.HIGH if citations else Confidence.MEDIUM,
                citations=citations,
            )
        except Exception:  # pragma: no cover - defensive
            pass
    return ExtractedField(value=None, confidence=Confidence.NOT_FOUND, citations=[])


def _coerce_extraction(
    record: TriageRecord, doc_type: DocumentType, data: dict[str, Any]
) -> CTLExtraction:
    """Build a fully-populated :class:`CTLExtraction` from loose JSON.

    Missing keys produce ``NOT_FOUND`` fields, never exceptions.
    """
    fields = data.get("fields") if isinstance(data.get("fields"), dict) else data

    # Tenant / landlord handle both stub mode (strings) and real mode (objects).
    tenant_raw = fields.get("tenant")
    landlord_raw = fields.get("landlord")
    guarantor_raw = fields.get("guarantor")
    tenant = _party(tenant_raw, _citation_for("tenant", fields))
    landlord_field = _party(landlord_raw, _citation_for("landlord", fields))
    if isinstance(landlord_field.value, PartyRole):
        landlord_field.value = landlord_field.value.model_copy(update={"role": "landlord"})
    guarantor = _party(guarantor_raw, _citation_for("guarantor", fields))
    if isinstance(guarantor.value, PartyRole):
        guarantor.value = guarantor.value.model_copy(update={"role": "guarantor"})

    return CTLExtraction(
        document_id=record.file_id,
        document_type=doc_type,
        tenant=tenant,
        landlord=landlord_field,
        guarantor=guarantor,
        property_address=_field(_as_str(fields.get("property_address")), _citation_for("property_address", fields)),
        property_city=_field(_as_str(fields.get("property_city")), _citation_for("property_city", fields)),
        property_state=_field(_as_str(fields.get("property_state")), _citation_for("property_state", fields)),
        property_zip=_field(_as_str(fields.get("property_zip")), _citation_for("property_zip", fields)),
        execution_date=_field(_as_date(fields.get("execution_date")), _citation_for("execution_date", fields)),
        commencement_date=_field(_as_date(fields.get("commencement_date")), _citation_for("commencement_date", fields)),
        expiration_date=_field(_as_date(fields.get("expiration_date")), _citation_for("expiration_date", fields)),
        initial_term_years=_field(_as_int(fields.get("initial_term_years")), _citation_for("initial_term_years", fields)),
        renewal_options=_field(fields.get("renewal_options") if isinstance(fields.get("renewal_options"), list) else None, _citation_for("renewal_options", fields)),
        initial_annual_rent=_field(_as_decimal(fields.get("initial_annual_rent")), _citation_for("initial_annual_rent", fields)),
        rent_escalation_type=_field(_as_str(fields.get("rent_escalation_type")), _citation_for("rent_escalation_type", fields)),
        rent_schedule=_field(fields.get("rent_schedule") if isinstance(fields.get("rent_schedule"), list) else None, _citation_for("rent_schedule", fields)),
        snda_required=_field(_as_bool(fields.get("snda_required")), _citation_for("snda_required", fields)),
        hohw_present=_field(_as_bool(fields.get("hohw_present")), _citation_for("hohw_present", fields)),
        assignment_permitted=_field(_as_bool(fields.get("assignment_permitted")), _citation_for("assignment_permitted", fields)),
        sublease_permitted=_field(_as_bool(fields.get("sublease_permitted")), _citation_for("sublease_permitted", fields)),
        sublease_consent_required=_field(_as_bool(fields.get("sublease_consent_required")), _citation_for("sublease_consent_required", fields)),
        casualty_termination_threshold=_field(_as_str(fields.get("casualty_termination_threshold")), _citation_for("casualty_termination_threshold", fields)),
        condemnation_termination_threshold=_field(_as_str(fields.get("condemnation_termination_threshold")), _citation_for("condemnation_termination_threshold", fields)),
        tenant_restoration_obligation=_field(_as_bool(fields.get("tenant_restoration_obligation")), _citation_for("tenant_restoration_obligation", fields)),
        purchase_option_present=_field(_as_bool(fields.get("purchase_option_present")), _citation_for("purchase_option_present", fields)),
        purchase_option_terms=_field(_as_str(fields.get("purchase_option_terms")), _citation_for("purchase_option_terms", fields)),
        financial_reporting_required=_field(_as_bool(fields.get("financial_reporting_required")), _citation_for("financial_reporting_required", fields)),
        financial_reporting_frequency=_field(_as_str(fields.get("financial_reporting_frequency")), _citation_for("financial_reporting_frequency", fields)),
        amends_document_id=_field(_as_str(fields.get("amends_document_id")), _citation_for("amends_document_id", fields)),
        amendment_sequence=_field(_as_int(fields.get("amendment_sequence")), _citation_for("amendment_sequence", fields)),
    )


__all__ = ["extract_lease", "LEASE_EXTRACTION_SYSTEM_PROMPT"]
