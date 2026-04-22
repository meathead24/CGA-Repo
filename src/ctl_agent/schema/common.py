"""Shared building blocks for extraction schemas.

Every extracted field carries its own :class:`Confidence` and list of verbatim
:class:`Citation` objects. This is the Reg AB II defense — every answer ever
returned from the system can be traced back to a quoted passage with a page
reference.
"""

from __future__ import annotations

from enum import Enum
from typing import Generic, TypeVar

from pydantic import BaseModel, ConfigDict, Field

T = TypeVar("T")


class Confidence(str, Enum):
    """Per-field extraction confidence.

    ``HIGH``      — exact phrase match, structured field, or LLM ``high`` verdict.
    ``MEDIUM``    — inferred from context, minor formatting drift.
    ``LOW``       — LLM uncertain, multiple candidates, or critic flagged.
    ``NOT_FOUND`` — the document does not contain this information.
    """

    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    NOT_FOUND = "not_found"


class DocumentType(str, Enum):
    """The full set of document types Layer 2 knows how to classify.

    Add new types here; the classifier and extractors key off this enum.
    """

    BASE_LEASE = "base_lease"
    AMENDMENT = "amendment"
    SNDA = "snda"
    ESTOPPEL = "estoppel"
    HOHW = "hohw"
    LOAN_AGREEMENT = "loan_agreement"
    GUARANTY = "guaranty"
    ENVIRONMENTAL_INDEMNITY = "environmental_indemnity"
    PURCHASE_OPTION = "purchase_option"
    CONSENT_LETTER = "consent_letter"
    ANCILLARY_OTHER = "ancillary_other"
    UNKNOWN = "unknown"


class LineageRole(str, Enum):
    """Role of a document within its deal group (Layer 3 output)."""

    BASE = "base"
    AMENDMENT = "amendment"
    DRAFT = "draft"
    ANCILLARY = "ancillary"
    UNKNOWN = "unknown"


class Citation(BaseModel):
    """A verbatim quoted passage with enough context to re-find it."""

    model_config = ConfigDict(frozen=True)

    quote: str = Field(..., description="Verbatim text, unmodified.")
    page: int | None = Field(
        None, description="1-indexed PDF page containing the quote."
    )
    section: str | None = Field(
        None, description='Section/article identifier, e.g. "§15.2" or "Article V".'
    )

    def is_empty(self) -> bool:
        return not self.quote.strip()


class ExtractedField(BaseModel, Generic[T]):
    """One field extracted from a document, with provenance.

    ``value`` may be ``None`` when ``confidence == NOT_FOUND`` — the document
    genuinely doesn't say. ``citations`` is empty in that case; otherwise it
    must contain at least one quote.
    """

    model_config = ConfigDict(frozen=False)

    value: T | None = None
    confidence: Confidence = Confidence.NOT_FOUND
    citations: list[Citation] = Field(default_factory=list)
    notes: str | None = Field(
        None,
        description="Optional extractor or critic commentary (e.g. why confidence is low).",
    )

    def is_present(self) -> bool:
        return self.confidence != Confidence.NOT_FOUND and self.value is not None
