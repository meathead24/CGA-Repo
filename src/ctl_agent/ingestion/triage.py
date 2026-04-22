"""Enrich an inventory manifest with cheap-to-compute per-file signals.

Given an :class:`~ctl_agent.ingestion.inventory.InventoryRecord`, triage adds:

* ``page_count``           — PDF page count via ``pdfinfo`` (best-effort).
* ``first_page_text``      — text of page 1, capped to 4 000 chars.
* ``needs_ocr``            — True when first page yields < 100 chars of text.
* ``doc_type_guess``       — cheap keyword classifier; never LLM-based.
* ``doc_type_guess_score`` — rough confidence (0.0–1.0) for the keyword match.

This is the last "free" layer — no LLM, no Azure, no database. Everything that
follows consumes the triage output. The keyword guess is intentionally weak:
it exists to let the downstream classifier skip the LLM call on unambiguous
documents, saving 60–70 % of classifier cost on a typical corpus.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from collections.abc import Iterable, Iterator
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import IO

from .inventory import InventoryRecord

FIRST_PAGE_CHAR_LIMIT = 4000
OCR_THRESHOLD_CHARS = 100


DocType = str  # kept loose so tests can pass literals without importing enums

# Ordered: most specific first. The first pattern to match wins.
_KEYWORD_RULES: tuple[tuple[DocType, re.Pattern[str]], ...] = (
    ("snda", re.compile(r"\bsubordination,?\s+non[-\s]?disturbance", re.I)),
    ("snda", re.compile(r"\bSNDA\b")),
    ("estoppel", re.compile(r"\bestoppel\s+certificate\b", re.I)),
    ("hohw", re.compile(r"\bhell[-\s]?or[-\s]?high[-\s]?water\b", re.I)),
    (
        "environmental_indemnity",
        re.compile(r"\benvironmental\s+indemn(?:ity|ification)\b", re.I),
    ),
    ("guaranty", re.compile(r"\bguaranty\s+(?:of\s+)?(?:lease|payment)\b", re.I)),
    (
        "purchase_option",
        re.compile(r"\b(?:purchase\s+option|option\s+to\s+purchase)\b", re.I),
    ),
    (
        "loan_agreement",
        re.compile(
            r"\b(?:loan\s+agreement|credit\s+agreement|promissory\s+note|mortgage\s+and\s+security)\b",
            re.I,
        ),
    ),
    (
        "amendment",
        re.compile(
            r"\b(?:first|second|third|fourth|fifth|\d+(?:st|nd|rd|th))\s+amendment\b",
            re.I,
        ),
    ),
    ("amendment", re.compile(r"\bamendment\s+(?:to|of)\s+lease\b", re.I)),
    ("amendment", re.compile(r"\bamendment\s+no\.?\s*\d+\b", re.I)),
    (
        "base_lease",
        re.compile(r"\b(?:lease\s+agreement|deed\s+of\s+lease|net\s+lease)\b", re.I),
    ),
    ("base_lease", re.compile(r"\bthis\s+lease\s+(?:is|made|entered)\b", re.I)),
    # Filename-only hint: something like "…Lease EXECUTED…" or "…Lease 2018…".
    ("base_lease", re.compile(r"\blease\s+(?:executed|signed|final|\d{2,4})\b", re.I)),
    ("consent_letter", re.compile(r"\bconsent\s+(?:and\s+agreement|letter)\b", re.I)),
)


@dataclass(frozen=True)
class TriageRecord:
    """Inventory record + cheap triage signals."""

    file_id: str
    sha256: str
    original_path: str
    filename: str
    suffix: str
    size_bytes: int
    mtime: str
    page_count: int | None
    first_page_text: str
    needs_ocr: bool
    doc_type_guess: DocType
    doc_type_guess_score: float

    def to_jsonl(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False)


def _run(cmd: list[str], *, input_bytes: bytes | None = None) -> tuple[int, str]:
    """Run a subprocess, capture stdout, swallow errors. Returns (rc, stdout)."""
    try:
        proc = subprocess.run(
            cmd,
            input=input_bytes,
            capture_output=True,
            timeout=30,
            check=False,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return 1, ""
    return proc.returncode, proc.stdout.decode("utf-8", errors="replace")


def pdf_page_count(path: Path) -> int | None:
    """Return the PDF's page count, or ``None`` if ``pdfinfo`` is unavailable."""
    if shutil.which("pdfinfo") is None:
        return None
    rc, out = _run(["pdfinfo", str(path)])
    if rc != 0:
        return None
    for line in out.splitlines():
        if line.lower().startswith("pages:"):
            try:
                return int(line.split(":", 1)[1].strip())
            except ValueError:
                return None
    return None


def extract_first_page_text(path: Path, *, char_limit: int = FIRST_PAGE_CHAR_LIMIT) -> str:
    """Extract text from page 1 of a PDF (or plain-text file). Best-effort."""
    suffix = path.suffix.lower()
    if suffix == ".txt":
        try:
            return path.read_text(encoding="utf-8", errors="replace")[:char_limit]
        except OSError:
            return ""
    if suffix != ".pdf":
        # Docx and scanned images need OCR / conversion we don't do in Layer 1.
        return ""
    if shutil.which("pdftotext") is None:
        return ""
    rc, out = _run(["pdftotext", "-l", "1", "-layout", str(path), "-"])
    if rc != 0:
        return ""
    return out[:char_limit]


def guess_doc_type(text: str, filename: str = "") -> tuple[DocType, float]:
    """Return ``(doc_type, confidence)`` from keyword patterns.

    Confidence is crude:

    * Strong match in text body → ``0.9``.
    * Filename-only hint         → ``0.6``.
    * Nothing matches            → ``("unknown", 0.0)``.

    Intentionally never calls an LLM — the LLM classifier sits above this.
    """
    if text:
        for doc_type, pattern in _KEYWORD_RULES:
            if pattern.search(text):
                return doc_type, 0.9
    # Normalise filenames: treat "_", "-", "." as whitespace so that
    # "First_Amendment_2021.pdf" matches the same patterns as "First Amendment 2021".
    normalised = re.sub(r"[_\-.]+", " ", filename.lower()).strip()
    if normalised:
        for doc_type, pattern in _KEYWORD_RULES:
            if pattern.search(normalised):
                return doc_type, 0.6
    return "unknown", 0.0


def triage_record(record: InventoryRecord) -> TriageRecord:
    """Enrich one :class:`InventoryRecord` with triage signals."""
    path = Path(record.original_path)
    pages = pdf_page_count(path) if record.suffix == ".pdf" else None
    text = extract_first_page_text(path)
    doc_type, score = guess_doc_type(text, record.filename)
    needs_ocr = record.suffix in {".pdf", ".tif", ".tiff", ".png", ".jpg", ".jpeg"} and (
        len(text.strip()) < OCR_THRESHOLD_CHARS
    )
    # Non-PDF, non-image text files don't need OCR.
    if record.suffix == ".txt":
        needs_ocr = False
    return TriageRecord(
        file_id=record.file_id,
        sha256=record.sha256,
        original_path=record.original_path,
        filename=record.filename,
        suffix=record.suffix,
        size_bytes=record.size_bytes,
        mtime=record.mtime,
        page_count=pages,
        first_page_text=text,
        needs_ocr=needs_ocr,
        doc_type_guess=doc_type,
        doc_type_guess_score=score,
    )


def triage_manifest(records: Iterable[InventoryRecord]) -> Iterator[TriageRecord]:
    """Stream records through :func:`triage_record`."""
    for rec in records:
        yield triage_record(rec)


def write_triage(records: Iterable[TriageRecord], output: IO[str]) -> int:
    n = 0
    for rec in records:
        output.write(rec.to_jsonl())
        output.write("\n")
        n += 1
    return n


def read_triage(source: IO[str]) -> Iterator[TriageRecord]:
    for line in source:
        line = line.strip()
        if not line:
            continue
        data = json.loads(line)
        yield TriageRecord(**data)
