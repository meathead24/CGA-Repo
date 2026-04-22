"""SHA-256-based file walker.

Produces one JSONL record per file in a directory tree. Runs locally against a
read-only copy of SharePoint/drive — no network, no LLM, no risk. The output
manifest is the foundation every subsequent layer consumes.

Schema of each record::

    {
        "file_id":       "<12-char sha256 prefix>",       # stable, content-addressable
        "sha256":        "<full 64-char hex digest>",
        "original_path": "/abs/path/to/file.pdf",
        "filename":      "file.pdf",
        "suffix":        ".pdf",
        "size_bytes":    123456,
        "mtime":         "2024-03-17T14:22:05+00:00",     # ISO-8601, UTC
    }

Two files with identical ``sha256`` are duplicates — same content, different
locations (email attachment saved twice, etc.). Layer 1 records both and lets
downstream code decide how to handle them.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable, Iterator
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import IO

ProgressCallback = Callable[[Path], None]

DEFAULT_SUFFIXES: frozenset[str] = frozenset(
    {".pdf", ".docx", ".doc", ".rtf", ".txt", ".tif", ".tiff", ".png", ".jpg", ".jpeg"}
)
"""Suffixes we consider document-like. Everything else is skipped silently."""

_CHUNK_SIZE = 1024 * 1024  # 1 MiB


@dataclass(frozen=True)
class InventoryRecord:
    """One line in the inventory manifest."""

    file_id: str
    sha256: str
    original_path: str
    filename: str
    suffix: str
    size_bytes: int
    mtime: str

    def to_jsonl(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False)


def sha256_of_file(path: Path, chunk_size: int = _CHUNK_SIZE) -> str:
    """Stream-hash a file with SHA-256. Safe for large PDFs."""
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(chunk_size), b""):
            h.update(chunk)
    return h.hexdigest()


def _iso_mtime(path: Path) -> str:
    ts = path.stat().st_mtime
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()


def walk_documents(
    root: Path,
    *,
    suffixes: Iterable[str] = DEFAULT_SUFFIXES,
    follow_symlinks: bool = False,
) -> Iterator[Path]:
    """Yield every document-like file under ``root``, sorted for determinism.

    Skips dotfiles and directories starting with ``.`` (``.git``, ``.venv``…).
    """
    allowed = {s.lower() for s in suffixes}
    root = root.resolve()
    if not root.exists():
        raise FileNotFoundError(root)
    if root.is_file():
        if root.suffix.lower() in allowed:
            yield root
        return

    for path in sorted(root.rglob("*"), key=lambda p: str(p)):
        if path.name.startswith("."):
            continue
        if not follow_symlinks and path.is_symlink():
            continue
        if not path.is_file():
            continue
        if any(part.startswith(".") for part in path.relative_to(root).parts):
            continue
        if path.suffix.lower() in allowed:
            yield path


def record_for_file(path: Path) -> InventoryRecord:
    """Hash a single file and return its inventory record."""
    digest = sha256_of_file(path)
    stat = path.stat()
    return InventoryRecord(
        file_id=digest[:12],
        sha256=digest,
        original_path=str(path.resolve()),
        filename=path.name,
        suffix=path.suffix.lower(),
        size_bytes=stat.st_size,
        mtime=_iso_mtime(path),
    )


def build_manifest(
    root: Path,
    *,
    suffixes: Iterable[str] = DEFAULT_SUFFIXES,
    progress: ProgressCallback | None = None,
) -> list[InventoryRecord]:
    """Return an in-memory list of :class:`InventoryRecord` under ``root``."""
    records: list[InventoryRecord] = []
    for path in walk_documents(root, suffixes=suffixes):
        records.append(record_for_file(path))
        if progress is not None:
            progress(path)
    return records


def write_manifest(records: Iterable[InventoryRecord], output: IO[str]) -> int:
    """Write records as JSONL to ``output``. Returns the count written."""
    n = 0
    for rec in records:
        output.write(rec.to_jsonl())
        output.write("\n")
        n += 1
    return n


def read_manifest(source: IO[str]) -> Iterator[InventoryRecord]:
    """Yield :class:`InventoryRecord` from a JSONL manifest file."""
    for line in source:
        line = line.strip()
        if not line:
            continue
        data = json.loads(line)
        yield InventoryRecord(**data)


def duplicate_groups(records: Iterable[InventoryRecord]) -> dict[str, list[InventoryRecord]]:
    """Group records by ``sha256`` and return only groups with >1 record."""
    by_hash: dict[str, list[InventoryRecord]] = {}
    for rec in records:
        by_hash.setdefault(rec.sha256, []).append(rec)
    return {h: recs for h, recs in by_hash.items() if len(recs) > 1}

