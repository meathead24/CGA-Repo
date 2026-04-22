"""Version resolution — the load-bearing layer.

For a given :class:`DocumentGroup`, decide which document is the *canonical
current version* of the base lease, which amendments supersede each other,
and which files are drafts that should never be cited.

Inputs:

* One or more extraction records produced by Layer 2.
* Each record's :class:`~ctl_agent.ingestion.triage.TriageRecord` (for
  filename hints and mtime).

Output:

* :class:`LineageRecord` per document with role, sequence, executed flag,
  canonical flag, and supersession pointer.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, timezone

from ..ingestion.triage import TriageRecord
from ..schema.common import DocumentType, LineageRole
from ..schema.lease import CTLExtraction
from ..schema.loan import LoanExtraction

logger = logging.getLogger(__name__)


_DRAFT_FILENAME_TOKENS = ("draft", "redline", "comments", "markup", "wip")
_EXECUTED_FILENAME_TOKENS = ("executed", "fully signed", "fully-signed", "signed", "final executed")
_FINAL_FILENAME_TOKENS = ("final",)  # treated weaker than "executed"

_AMENDMENT_ORDINALS: dict[str, int] = {
    "first": 1, "1st": 1, "no. 1": 1, "no 1": 1, "#1": 1,
    "second": 2, "2nd": 2, "no. 2": 2, "no 2": 2, "#2": 2,
    "third": 3, "3rd": 3, "no. 3": 3, "no 3": 3, "#3": 3,
    "fourth": 4, "4th": 4, "no. 4": 4, "no 4": 4, "#4": 4,
    "fifth": 5, "5th": 5, "no. 5": 5, "no 5": 5, "#5": 5,
    "sixth": 6, "6th": 6, "seventh": 7, "7th": 7,
    "eighth": 8, "8th": 8, "ninth": 9, "9th": 9, "tenth": 10, "10th": 10,
}

_SIGNATURE_PATTERN = re.compile(
    r"(\bby:\s*[a-z][\w .'-]*)|(/s/\s*[a-z][\w .'-]*)",
    re.I,
)


@dataclass(frozen=True)
class LineageRecord:
    """One document's role within its deal group."""

    document_id: str
    group_id: int
    lineage_role: LineageRole
    amendment_sequence: int | None
    is_executed: bool
    execution_date: date | None
    execution_date_confidence: str  # "high" | "medium" | "low"
    is_canonical: bool
    superseded_by: str | None
    review_required: bool
    reasons: tuple[str, ...] = field(default_factory=tuple)


@dataclass
class DocumentEvidence:
    """Bundle the pieces the lineage engine needs per document."""

    extraction: CTLExtraction | LoanExtraction
    triage: TriageRecord | None = None


# ---------------------------------------------------------------------------
# Execution detection
# ---------------------------------------------------------------------------


def detect_execution(
    extraction: CTLExtraction | LoanExtraction,
    triage: TriageRecord | None,
) -> tuple[bool, date | None, str, tuple[str, ...]]:
    """Decide whether a document is executed and on what date.

    Returns ``(is_executed, execution_date, confidence, reasons)``.
    """
    reasons: list[str] = []
    filename = (triage.filename if triage else "").lower()

    # ---- Filename hints ------------------------------------------------
    filename_says_draft = any(tok in filename for tok in _DRAFT_FILENAME_TOKENS)
    filename_says_executed = any(tok in filename for tok in _EXECUTED_FILENAME_TOKENS)
    filename_says_final = any(tok in filename for tok in _FINAL_FILENAME_TOKENS)

    if filename_says_draft:
        reasons.append(f"filename contains draft marker ({filename!r})")
    if filename_says_executed:
        reasons.append("filename marks document as executed")
    if filename_says_final and not filename_says_executed:
        reasons.append("filename marks document as FINAL (weak signal)")

    # ---- Signature-page detection -------------------------------------
    has_signature_block = bool(_SIGNATURE_PATTERN.search(triage.first_page_text)) if triage else False
    if has_signature_block:
        reasons.append("first-page text shows signature block")

    # ---- Execution date candidates -----------------------------------
    candidate_dates: list[tuple[date, str, int]] = []  # (date, source, weight)

    if isinstance(extraction, CTLExtraction) and extraction.execution_date.is_present():
        candidate_dates.append((extraction.execution_date.value, "signature page", 3))  # type: ignore[arg-type]
    if isinstance(extraction, LoanExtraction) and extraction.origination_date.is_present():
        candidate_dates.append((extraction.origination_date.value, "signature page", 3))  # type: ignore[arg-type]

    fname_date = _extract_date_from_filename(filename)
    if fname_date is not None:
        candidate_dates.append((fname_date, "filename", 2))

    if triage is not None and triage.mtime:
        try:
            mtime_date = datetime.fromisoformat(triage.mtime.replace("Z", "+00:00")).astimezone(timezone.utc).date()
            candidate_dates.append((mtime_date, "mtime", 1))
        except ValueError:
            pass

    canonical_date, conf = _resolve_date(candidate_dates)
    if canonical_date is not None:
        reasons.append(f"execution_date resolved to {canonical_date.isoformat()} ({conf} confidence)")

    # ---- Executed verdict --------------------------------------------
    # Strong: explicit filename + signature block.
    # Medium: signature block only, or executed filename only.
    # Weak: filename "final" with no signature block.
    # Negative: filename draft marker strongly suggests not executed.
    if filename_says_draft and not has_signature_block:
        return False, canonical_date, conf, tuple(reasons)
    if has_signature_block or filename_says_executed:
        return True, canonical_date, conf, tuple(reasons)
    # Ambiguous: lean "not executed" when no positive signals.
    if filename_says_final:
        reasons.append("insufficient execution signals")
        return False, canonical_date, conf, tuple(reasons)
    reasons.append("no execution signals detected")
    return False, canonical_date, conf, tuple(reasons)


def _extract_date_from_filename(filename: str) -> date | None:
    if not filename:
        return None
    patterns = [
        r"(?P<y>20\d{2})[-._](?P<m>\d{1,2})[-._](?P<d>\d{1,2})",
        r"(?P<m>\d{1,2})[-._](?P<d>\d{1,2})[-._](?P<y>20\d{2})",
        r"(?P<m>\d{1,2})[-._](?P<d>\d{1,2})[-._](?P<y>\d{2})(?!\d)",
    ]
    for pat in patterns:
        match = re.search(pat, filename)
        if match:
            try:
                y = int(match.group("y"))
                if y < 100:
                    y += 2000 if y < 70 else 1900
                m = int(match.group("m"))
                d = int(match.group("d"))
                return date(y, m, d)
            except (ValueError, KeyError):
                continue
    return None


def _resolve_date(
    candidates: list[tuple[date, str, int]],
) -> tuple[date | None, str]:
    """Pick a canonical date and tag with confidence.

    Agreement between highest-weight sources → ``high``. Disagreement among
    high-weight sources → ``low`` (routes document to review queue).
    """
    if not candidates:
        return None, "not_found"
    candidates.sort(key=lambda t: t[2], reverse=True)
    top_weight = candidates[0][2]
    top_group = [c for c in candidates if c[2] == top_weight]
    others = [c for c in candidates if c[2] != top_weight]

    if len(top_group) == 1:
        chosen = top_group[0][0]
        if others and any(c[0] != chosen for c in others):
            return chosen, "medium"
        return chosen, "high" if top_weight >= 3 else "medium"

    # Multiple sources at same weight — take majority or earliest.
    dates = [c[0] for c in top_group]
    if len(set(dates)) == 1:
        return dates[0], "high"
    # Disagreement — flag for review.
    return min(dates), "low"


# ---------------------------------------------------------------------------
# Lineage role determination
# ---------------------------------------------------------------------------


def determine_lineage_role(
    extraction: CTLExtraction | LoanExtraction,
    triage: TriageRecord | None,
    *,
    is_executed: bool,
) -> tuple[LineageRole, int | None]:
    """Map doc type + filename hints to a :class:`LineageRole`.

    Amendments get a sequence number (1 for first amendment, …).
    """
    doc_type = extraction.document_type
    filename = (triage.filename if triage else "").lower()

    if doc_type == DocumentType.AMENDMENT:
        if not is_executed:
            return LineageRole.DRAFT, _amendment_sequence_from_text(filename, triage)
        return LineageRole.AMENDMENT, _amendment_sequence_from_text(filename, triage)

    if doc_type == DocumentType.BASE_LEASE:
        if not is_executed:
            return LineageRole.DRAFT, None
        return LineageRole.BASE, None

    if doc_type in {
        DocumentType.SNDA,
        DocumentType.ESTOPPEL,
        DocumentType.HOHW,
        DocumentType.ENVIRONMENTAL_INDEMNITY,
        DocumentType.GUARANTY,
        DocumentType.PURCHASE_OPTION,
        DocumentType.CONSENT_LETTER,
        DocumentType.ANCILLARY_OTHER,
    }:
        return LineageRole.ANCILLARY, None

    if doc_type == DocumentType.LOAN_AGREEMENT:
        return LineageRole.BASE, None

    return LineageRole.UNKNOWN, None


def _amendment_sequence_from_text(filename: str, triage: TriageRecord | None) -> int | None:
    haystack = filename
    if triage is not None:
        haystack = f"{filename} || {triage.first_page_text[:2000].lower()}"
    for token, seq in sorted(_AMENDMENT_ORDINALS.items(), key=lambda t: -len(t[0])):
        if token in haystack:
            return seq
    m = re.search(r"amendment\s+(?:no\.?\s*)?(\d{1,2})", haystack)
    if m:
        try:
            return int(m.group(1))
        except ValueError:
            return None
    return None


# ---------------------------------------------------------------------------
# Canonical marking
# ---------------------------------------------------------------------------


def resolve_group_lineage(
    group_id: int,
    evidence: Iterable[DocumentEvidence],
) -> list[LineageRecord]:
    """Produce a lineage record for every document in ``evidence``.

    Steps:
      1. Run execution detection.
      2. Determine lineage role.
      3. Within each (role, sequence) bucket, the latest executed doc wins.
      4. Earlier documents in the same bucket get ``superseded_by`` set to the winner.
    """
    evidence_list = list(evidence)
    interim: list[tuple[DocumentEvidence, bool, date | None, str, tuple[str, ...], LineageRole, int | None]] = []
    for ev in evidence_list:
        executed, exec_date, exec_conf, reasons = detect_execution(ev.extraction, ev.triage)
        role, seq = determine_lineage_role(ev.extraction, ev.triage, is_executed=executed)
        interim.append((ev, executed, exec_date, exec_conf, reasons, role, seq))

    # Build buckets (role, sequence). Only executed documents compete for canonical.
    buckets: dict[tuple[LineageRole, int | None], list[int]] = {}
    for idx, (_, executed, _, _, _, role, seq) in enumerate(interim):
        if not executed:
            continue
        if role in {LineageRole.DRAFT, LineageRole.UNKNOWN, LineageRole.ANCILLARY}:
            continue
        buckets.setdefault((role, seq), []).append(idx)

    canonical_idx: set[int] = set()
    superseded_by: dict[int, int] = {}
    for bucket_indices in buckets.values():
        # Sort by (execution_date asc, fallback 1970-01-01).
        ordered = sorted(
            bucket_indices,
            key=lambda i: interim[i][2] or date(1970, 1, 1),
        )
        winner = ordered[-1]
        canonical_idx.add(winner)
        for earlier in ordered[:-1]:
            superseded_by[earlier] = winner

    records: list[LineageRecord] = []
    for idx, (ev, executed, exec_date, exec_conf, reasons, role, seq) in enumerate(interim):
        is_canonical = idx in canonical_idx
        sup_idx = superseded_by.get(idx)
        sup_doc_id = interim[sup_idx][0].extraction.document_id if sup_idx is not None else None
        review_required = (
            exec_conf == "low"
            or (executed and not is_canonical and sup_idx is None and role in {LineageRole.BASE, LineageRole.AMENDMENT})
            or role == LineageRole.UNKNOWN
        )
        records.append(
            LineageRecord(
                document_id=ev.extraction.document_id,
                group_id=group_id,
                lineage_role=role,
                amendment_sequence=seq,
                is_executed=executed,
                execution_date=exec_date,
                execution_date_confidence=exec_conf,
                is_canonical=is_canonical,
                superseded_by=sup_doc_id,
                review_required=review_required,
                reasons=reasons,
            )
        )
    return records


__all__ = [
    "DocumentEvidence",
    "LineageRecord",
    "detect_execution",
    "determine_lineage_role",
    "resolve_group_lineage",
]
