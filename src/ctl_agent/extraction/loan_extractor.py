"""Extract :class:`~ctl_agent.schema.loan.LoanExtraction` from a loan document.

Mirrors :mod:`lease_extractor` one-for-one; same LLM / critic loop, different
schema. Kept in a separate module so adding new extractors in the future is
purely additive.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from ..ingestion.triage import TriageRecord
from ..schema.common import Citation, Confidence, DocumentType, ExtractedField
from ..schema.lease import PartyRole
from ..schema.loan import EventOfDefault, FinancialCovenant, LoanExtraction
from .critic import apply_critic_demotion, critique
from .lease_extractor import _as_bool, _as_date, _as_decimal, _as_int, _as_str, _party
from .llm_client import LLMClient

logger = logging.getLogger(__name__)

LOAN_EXTRACTION_SYSTEM_PROMPT = """You extract structured data from commercial
real-estate loan, credit, and note documents. Respond with strict JSON. Every
extracted value must be either a valid value or null; include verbatim quote
evidence when returning a value.

Schema (all fields optional; omit rather than guess):

  borrower: { legal_name, entity_type }
  lender:   { legal_name, entity_type }
  guarantor: { legal_name, entity_type } | null
  principal: decimal string
  interest_rate_type: "fixed" | "floating" | "hybrid"
  interest_rate_fixed: decimal (APR as decimal, e.g. "0.0625")
  interest_rate_spread_bps: integer
  interest_rate_index: "SOFR" | "LIBOR" | …
  origination_date, maturity_date: YYYY-MM-DD
  amortization_type: string
  amortization_months: integer
  financial_covenants: [ { name, threshold, comparator, test_frequency,
                            cure_mechanics, description } ]
  reporting_frequency: string
  cash_trap_trigger: string
  lockbox_required: boolean
  reserves_required: [string]
  events_of_default: [ { label, cure_period_days, description } ]
  prepayment_type: string
  prepayment_lockout_months: integer
  defeasance_provisions: string

Return an object with a top-level "fields" key.
"""


def extract_loan(
    record: TriageRecord,
    *,
    client: LLMClient | None = None,
    document_type: DocumentType | None = None,
) -> LoanExtraction:
    """Run loan extractor + critic and return :class:`LoanExtraction`."""
    client = client or LLMClient()
    doc_type = document_type or DocumentType.LOAN_AGREEMENT
    user_prompt = json.dumps(
        {
            "filename": record.filename,
            "first_page_text": record.first_page_text[:8000],
        },
        ensure_ascii=False,
    )
    resp = client.complete_json(
        LOAN_EXTRACTION_SYSTEM_PROMPT,
        user_prompt,
        temperature=0.0,
        max_tokens=2048,
    )
    data = resp.structured or {}
    extraction = _coerce_loan(record, doc_type, data)
    report = critique(extraction, client=client)
    apply_critic_demotion(extraction, report)
    return extraction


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
    return [Citation(quote=quote, page=page, section=_as_str(ev.get("section")))]


def _field(value: Any, citations: list[Citation]) -> ExtractedField[Any]:
    if value is None:
        return ExtractedField(value=None, confidence=Confidence.NOT_FOUND, citations=[])
    return ExtractedField(
        value=value,
        confidence=Confidence.HIGH if citations else Confidence.MEDIUM,
        citations=citations,
    )


def _coerce_covenants(raw: Any) -> list[FinancialCovenant] | None:
    if not isinstance(raw, list):
        return None
    out: list[FinancialCovenant] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "other")
        if name not in {"DSCR", "LTV", "DY", "debt_yield", "min_nw", "other"}:
            name = "other"
        try:
            out.append(
                FinancialCovenant(
                    name=name,  # type: ignore[arg-type]
                    threshold=_as_decimal(item.get("threshold")),
                    comparator=item.get("comparator"),
                    test_frequency=_as_str(item.get("test_frequency")),
                    cure_mechanics=_as_str(item.get("cure_mechanics")),
                    description=_as_str(item.get("description")),
                )
            )
        except Exception:  # pragma: no cover — defensive
            continue
    return out or None


def _coerce_eods(raw: Any) -> list[EventOfDefault] | None:
    if not isinstance(raw, list):
        return None
    out: list[EventOfDefault] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        label = _as_str(item.get("label"))
        description = _as_str(item.get("description"))
        if not label or not description:
            continue
        out.append(
            EventOfDefault(
                label=label,
                cure_period_days=_as_int(item.get("cure_period_days")),
                description=description,
            )
        )
    return out or None


def _coerce_loan(
    record: TriageRecord, doc_type: DocumentType, data: dict[str, Any]
) -> LoanExtraction:
    fields = data.get("fields") if isinstance(data.get("fields"), dict) else data

    borrower = _party(fields.get("borrower"), _citation_for("borrower", fields))
    if isinstance(borrower.value, PartyRole):
        borrower.value = borrower.value.model_copy(update={"role": "other"})
    lender = _party(fields.get("lender"), _citation_for("lender", fields))
    if isinstance(lender.value, PartyRole):
        lender.value = lender.value.model_copy(update={"role": "lender"})
    guarantor = _party(fields.get("guarantor"), _citation_for("guarantor", fields))
    if isinstance(guarantor.value, PartyRole):
        guarantor.value = guarantor.value.model_copy(update={"role": "guarantor"})

    return LoanExtraction(
        document_id=record.file_id,
        document_type=doc_type,
        borrower=borrower,
        lender=lender,
        guarantor=guarantor,
        principal=_field(_as_decimal(fields.get("principal")), _citation_for("principal", fields)),
        interest_rate_type=_field(_as_str(fields.get("interest_rate_type")), _citation_for("interest_rate_type", fields)),
        interest_rate_fixed=_field(_as_decimal(fields.get("interest_rate_fixed")), _citation_for("interest_rate_fixed", fields)),
        interest_rate_spread_bps=_field(_as_int(fields.get("interest_rate_spread_bps")), _citation_for("interest_rate_spread_bps", fields)),
        interest_rate_index=_field(_as_str(fields.get("interest_rate_index")), _citation_for("interest_rate_index", fields)),
        origination_date=_field(_as_date(fields.get("origination_date")), _citation_for("origination_date", fields)),
        maturity_date=_field(_as_date(fields.get("maturity_date")), _citation_for("maturity_date", fields)),
        amortization_type=_field(_as_str(fields.get("amortization_type")), _citation_for("amortization_type", fields)),
        amortization_months=_field(_as_int(fields.get("amortization_months")), _citation_for("amortization_months", fields)),
        financial_covenants=_field(_coerce_covenants(fields.get("financial_covenants")), _citation_for("financial_covenants", fields)),
        reporting_frequency=_field(_as_str(fields.get("reporting_frequency")), _citation_for("reporting_frequency", fields)),
        cash_trap_trigger=_field(_as_str(fields.get("cash_trap_trigger")), _citation_for("cash_trap_trigger", fields)),
        lockbox_required=_field(_as_bool(fields.get("lockbox_required")), _citation_for("lockbox_required", fields)),
        reserves_required=_field(
            fields.get("reserves_required") if isinstance(fields.get("reserves_required"), list) else None,
            _citation_for("reserves_required", fields),
        ),
        events_of_default=_field(_coerce_eods(fields.get("events_of_default")), _citation_for("events_of_default", fields)),
        prepayment_type=_field(_as_str(fields.get("prepayment_type")), _citation_for("prepayment_type", fields)),
        prepayment_lockout_months=_field(_as_int(fields.get("prepayment_lockout_months")), _citation_for("prepayment_lockout_months", fields)),
        defeasance_provisions=_field(_as_str(fields.get("defeasance_provisions")), _citation_for("defeasance_provisions", fields)),
    )


__all__ = ["extract_loan", "LOAN_EXTRACTION_SYSTEM_PROMPT"]
