"""Group documents by (tenant, property) to form deal groups.

Two documents belong to the same deal group when their normalized tenant
**and** normalized property address match above a fuzzy threshold. Exact-match
cases are fast-pathed; near-misses (70–90 %) are flagged for human review.

The grouping key is explicit so tests can assert on the exact output:

    group_key = (tenant_key, property_key)

where both keys are normalized strings safe to compare directly.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass, field

from rapidfuzz import fuzz, process

from ..schema.lease import PartyRole

logger = logging.getLogger(__name__)

_ENTITY_SUFFIXES: tuple[str, ...] = (
    "inc",
    "inc.",
    "incorporated",
    "co",
    "co.",
    "company",
    "corp",
    "corp.",
    "corporation",
    "llc",
    "l.l.c.",
    "l.l.c",
    "ltd",
    "ltd.",
    "limited",
    "lp",
    "l.p.",
    "llp",
    "l.l.p.",
    "plc",
    "p.l.c.",
    "the",
)

_STREET_SUFFIX_MAP: dict[str, str] = {
    "street": "st",
    "st.": "st",
    "avenue": "ave",
    "ave.": "ave",
    "boulevard": "blvd",
    "blvd.": "blvd",
    "road": "rd",
    "rd.": "rd",
    "drive": "dr",
    "dr.": "dr",
    "lane": "ln",
    "ln.": "ln",
    "parkway": "pkwy",
    "pkwy.": "pkwy",
    "highway": "hwy",
    "hwy.": "hwy",
    "place": "pl",
    "pl.": "pl",
    "court": "ct",
    "ct.": "ct",
    "terrace": "ter",
    "ter.": "ter",
    "circle": "cir",
    "cir.": "cir",
}

# Match scores expressed on the rapidfuzz 0–100 scale.
EXACT_THRESHOLD = 95
FUZZY_THRESHOLD = 90
AMBIGUOUS_THRESHOLD = 70


def normalize_tenant_name(name: str | None) -> str:
    """Lowercase, strip corporate suffixes, collapse whitespace.

    Deterministic; idempotent; safe to call on already-normalized strings.
    """
    if not name:
        return ""
    s = name.lower().strip()
    # Replace punctuation (keep spaces, alnum, ampersand).
    s = re.sub(r"[^a-z0-9&\s]", " ", s)
    # Collapse whitespace.
    s = re.sub(r"\s+", " ", s).strip()
    # Drop entity suffixes. Applied repeatedly to handle "Inc Co" etc.
    tokens = s.split()
    while tokens and tokens[-1] in _ENTITY_SUFFIXES:
        tokens.pop()
    while tokens and tokens[0] in _ENTITY_SUFFIXES:
        tokens.pop(0)
    return " ".join(tokens)


def normalize_property_address(address: str | None, city: str | None = None, state: str | None = None) -> str:
    """Normalize street address + city + state to a canonical comparison key.

    Uses :mod:`usaddress` when available for robust parsing; falls back to
    regex-based normalization otherwise. Suite / apt / floor designations are
    dropped because they vary across document versions of the same deal.
    """
    if not address:
        return ""
    parsed = _try_usaddress(address)
    if parsed:
        number = parsed.get("AddressNumber", "")
        street_name = parsed.get("StreetName", "")
        street_type = parsed.get("StreetNamePostType", "")
        p_city = parsed.get("PlaceName") or (city or "")
        p_state = parsed.get("StateName") or (state or "")
        street = " ".join(p for p in (number, street_name, street_type) if p).strip()
    else:
        street = _regex_street(address)
        p_city = city or ""
        p_state = state or ""

    street = _normalize_street_suffix(street.lower())
    street = re.sub(r"\s+", " ", street).strip()
    key_parts: list[str] = []
    if street:
        key_parts.append(street)
    if p_city:
        key_parts.append(_simplify(p_city))
    if p_state:
        key_parts.append(_simplify(p_state))
    return ", ".join(key_parts)


def _try_usaddress(address: str) -> dict[str, str] | None:
    try:
        import usaddress  # type: ignore[import-not-found]
    except ImportError:  # pragma: no cover — dependency pinned in pyproject
        return None
    try:
        tagged, _ = usaddress.tag(address)
    except Exception:  # usaddress.RepeatedLabelError and friends
        return None
    return {k: str(v) for k, v in tagged.items()}


def _regex_street(address: str) -> str:
    m = re.match(r"\s*(\d+[A-Za-z]?)\s+([A-Za-z0-9 .]+?)(?:,|$)", address)
    if not m:
        return address.strip()
    return f"{m.group(1)} {m.group(2).strip()}"


def _normalize_street_suffix(text: str) -> str:
    def replace(match: re.Match[str]) -> str:
        token = match.group(0).lower()
        if token in _STREET_SUFFIX_MAP:
            return _STREET_SUFFIX_MAP[token]
        # Drop trailing period for deterministic comparison.
        stripped = token.rstrip(".")
        return _STREET_SUFFIX_MAP.get(stripped, stripped)

    return re.sub(r"[a-z]+\.?", replace, text)


def _simplify(text: str) -> str:
    s = re.sub(r"[^a-z0-9 ]", " ", text.lower())
    return re.sub(r"\s+", " ", s).strip()


# ---------------------------------------------------------------------------
# Grouping
# ---------------------------------------------------------------------------


@dataclass
class DocumentFingerprint:
    """Minimal info needed to group a document into a deal."""

    document_id: str
    tenant_name: str | None
    property_address: str | None
    property_city: str | None = None
    property_state: str | None = None


@dataclass
class DocumentGroup:
    """A collection of document ids believed to belong to the same deal."""

    group_id: int
    tenant_key: str
    property_key: str
    document_ids: list[str] = field(default_factory=list)
    review_required: bool = False


def _fingerprint_from_extraction(extraction) -> DocumentFingerprint:
    tenant_value = extraction.tenant.value if extraction.tenant.is_present() else None
    tenant_name = tenant_value.legal_name if isinstance(tenant_value, PartyRole) else None
    return DocumentFingerprint(
        document_id=extraction.document_id,
        tenant_name=tenant_name,
        property_address=extraction.property_address.value,
        property_city=extraction.property_city.value,
        property_state=extraction.property_state.value,
    )


def group_documents(
    extractions_or_fingerprints: Iterable,
    *,
    fuzzy_threshold: int = FUZZY_THRESHOLD,
    ambiguous_threshold: int = AMBIGUOUS_THRESHOLD,
) -> list[DocumentGroup]:
    """Assign each document to a :class:`DocumentGroup`.

    The input can be an iterable of :class:`DocumentFingerprint` or of any
    object with ``document_id``, ``tenant.value.legal_name``, and
    ``property_address.value`` attributes (typically a
    :class:`~ctl_agent.schema.lease.CTLExtraction`).
    """
    fingerprints: list[DocumentFingerprint] = []
    for item in extractions_or_fingerprints:
        if isinstance(item, DocumentFingerprint):
            fingerprints.append(item)
        else:
            fingerprints.append(_fingerprint_from_extraction(item))

    groups: list[DocumentGroup] = []
    # We keep two parallel lists for rapidfuzz.process.extractOne lookups.
    group_keys: list[str] = []

    for fp in fingerprints:
        tenant_key = normalize_tenant_name(fp.tenant_name)
        property_key = normalize_property_address(fp.property_address, fp.property_city, fp.property_state)
        combined = f"{tenant_key} || {property_key}"

        best_index: int | None = None
        ambiguous = False
        if group_keys:
            match = process.extractOne(
                combined,
                group_keys,
                scorer=fuzz.token_sort_ratio,
            )
            if match is not None:
                _, score, idx = match
                if score >= fuzzy_threshold:
                    best_index = idx
                elif score >= ambiguous_threshold:
                    best_index = idx
                    ambiguous = True

        if best_index is not None:
            grp = groups[best_index]
            grp.document_ids.append(fp.document_id)
            if ambiguous:
                grp.review_required = True
        else:
            grp = DocumentGroup(
                group_id=len(groups) + 1,
                tenant_key=tenant_key or "_unknown_",
                property_key=property_key or "_unknown_",
                document_ids=[fp.document_id],
                review_required=not tenant_key or not property_key,
            )
            groups.append(grp)
            group_keys.append(combined)

    return groups


__all__ = [
    "AMBIGUOUS_THRESHOLD",
    "DocumentFingerprint",
    "DocumentGroup",
    "EXACT_THRESHOLD",
    "FUZZY_THRESHOLD",
    "group_documents",
    "normalize_property_address",
    "normalize_tenant_name",
]
