"""Document triage for inventory manifests."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

DOC_TYPE_KEYWORDS: dict[str, tuple[str, ...]] = {
    "base_lease": ("lease agreement", "ground lease", "office lease", "retail lease"),
    "amendment": ("amendment", "amended and restated", "modification agreement"),
    "snda": ("snda", "subordination", "non-disturbance", "attornment"),
    "estoppel": ("estoppel", "tenant estoppel"),
    "loan_agreement": ("loan agreement", "credit agreement", "promissory note"),
}


def run_triage(manifest_path: Path, output_path: Path) -> None:
    """Read manifest entries, enrich with triage fields, and emit JSONL."""
    if not manifest_path.exists():
        raise FileNotFoundError(f"Manifest not found: {manifest_path}")

    output_path.parent.mkdir(parents=True, exist_ok=True)

    with manifest_path.open("r", encoding="utf-8") as src, output_path.open(
        "w", encoding="utf-8"
    ) as dst:
        for line in src:
            if not line.strip():
                continue

            row = json.loads(line)
            path = Path(row["original_path"])
            page_count, first_page_text = _extract_pdf_signals(path)
            row["page_count"] = page_count
            row["first_page_text"] = first_page_text
            row["needs_ocr"] = len(first_page_text.strip()) < 100
            row["doc_type_guess"] = _guess_doc_type(first_page_text)
            dst.write(json.dumps(row, ensure_ascii=True) + "\n")


def _extract_pdf_signals(path: Path) -> tuple[int | None, str]:
    if path.suffix.lower() != ".pdf":
        return None, ""

    page_count = _pdf_page_count(path)
    first_page_text = _pdf_first_page_text(path)
    return page_count, first_page_text


def _pdf_page_count(path: Path) -> int | None:
    try:
        result = subprocess.run(
            ["pdfinfo", str(path)],
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError:
        return None

    if result.returncode != 0:
        return None

    for line in result.stdout.splitlines():
        if line.startswith("Pages:"):
            _, value = line.split(":", 1)
            try:
                return int(value.strip())
            except ValueError:
                return None
    return None


def _pdf_first_page_text(path: Path) -> str:
    try:
        result = subprocess.run(
            ["pdftotext", "-f", "1", "-l", "1", str(path), "-"],
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError:
        return ""

    if result.returncode != 0:
        return ""
    return result.stdout[:5000]


def _guess_doc_type(first_page_text: str) -> str:
    text = first_page_text.lower()
    for doc_type, keywords in DOC_TYPE_KEYWORDS.items():
        if any(keyword in text for keyword in keywords):
            return doc_type
    return "unknown"

