"""LLM-based document-type classifier.

The Layer 1 triage step already assigns a cheap keyword-based
``doc_type_guess``. For documents where the keyword guess is confident
(``score >= 0.9``), we trust it and skip the LLM. For ambiguous files
(``unknown`` or ``score < 0.9``) we fall back to an LLM call.

This dual-path design saves ~60–70 % of classifier cost on a typical corpus
while keeping LLM-quality classification on the hard cases.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass

from ..ingestion.triage import TriageRecord
from ..schema.common import DocumentType
from .llm_client import LLMClient

logger = logging.getLogger(__name__)

_SUPPORTED_TYPES: tuple[str, ...] = tuple(t.value for t in DocumentType)

_CLASSIFIER_SYSTEM_PROMPT = """You are a document classifier for a commercial
real-estate legal document repository. Classify the document into exactly one
of the following categories:

  - base_lease
  - amendment
  - snda
  - estoppel
  - hohw
  - loan_agreement
  - guaranty
  - environmental_indemnity
  - purchase_option
  - consent_letter
  - ancillary_other
  - unknown

Respond with strict JSON of the form:

  {"document_type": "<one of the above>",
   "confidence": "high" | "medium" | "low",
   "reason": "<short explanation>"}

Rules:
  - Return "unknown" only if the document clearly does not belong to any category.
  - Prefer the most specific category (e.g. "snda" over "ancillary_other").
  - An "amendment" is a standalone document that modifies a prior agreement.
"""


@dataclass(frozen=True)
class ClassificationResult:
    document_type: DocumentType
    confidence: str  # high / medium / low
    reason: str
    source: str  # "keyword" or "llm"

    def to_dict(self) -> dict[str, str]:
        return {
            "document_type": self.document_type.value,
            "confidence": self.confidence,
            "reason": self.reason,
            "source": self.source,
        }


def _coerce_doc_type(raw: str | None) -> DocumentType:
    if raw is None:
        return DocumentType.UNKNOWN
    normalized = raw.strip().lower()
    try:
        return DocumentType(normalized)
    except ValueError:
        return DocumentType.UNKNOWN


def classify(record: TriageRecord, *, client: LLMClient | None = None) -> ClassificationResult:
    """Classify one triage record, optionally calling the LLM.

    Keyword path (no LLM) activates when the triage guess scored at least 0.9
    **and** is not ``unknown``. Otherwise we call the LLM.
    """
    if record.doc_type_guess != "unknown" and record.doc_type_guess_score >= 0.9:
        return ClassificationResult(
            document_type=_coerce_doc_type(record.doc_type_guess),
            confidence="high",
            reason=f"keyword match (score={record.doc_type_guess_score:.2f})",
            source="keyword",
        )

    client = client or LLMClient()
    # First two pages of text, capped. The triage layer only has page 1, which
    # is usually enough for the title/recitals.
    user_prompt = _build_user_prompt(record)
    resp = client.complete_json(
        _CLASSIFIER_SYSTEM_PROMPT,
        user_prompt,
        temperature=0.0,
        max_tokens=256,
    )
    data = resp.structured or {}
    doc_type = _coerce_doc_type(data.get("document_type"))
    confidence = str(data.get("confidence", "low")).lower()
    if confidence not in {"high", "medium", "low"}:
        confidence = "low"
    reason = str(data.get("reason", "")).strip() or "LLM classification"
    return ClassificationResult(
        document_type=doc_type,
        confidence=confidence,
        reason=reason,
        source="llm",
    )


def _build_user_prompt(record: TriageRecord) -> str:
    return json.dumps(
        {
            "filename": record.filename,
            "first_page_text": record.first_page_text[:4000],
            "page_count": record.page_count,
            "suffix": record.suffix,
        },
        ensure_ascii=False,
    )


__all__ = ["ClassificationResult", "classify"]
