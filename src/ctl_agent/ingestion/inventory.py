"""Document inventory command for CTL corpus intake."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from rich.progress import BarColumn, Progress, TaskProgressColumn, TextColumn


@dataclass(slots=True)
class InventoryRecord:
    """File-system metadata produced by the inventory layer."""

    file_id: str
    original_path: str
    filename: str
    size_bytes: int
    mtime: str
    sha256: str
    suffix: str


def _iter_files(root: Path) -> list[Path]:
    return [p for p in root.rglob("*") if p.is_file()]


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _record_for(path: Path) -> InventoryRecord:
    stat = path.stat()
    sha = _sha256(path)
    mtime = datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat()
    return InventoryRecord(
        file_id=sha[:12],
        original_path=str(path.resolve()),
        filename=path.name,
        size_bytes=stat.st_size,
        mtime=mtime,
        sha256=sha,
        suffix=path.suffix.lower(),
    )


def run_inventory(root: Path, output: Path) -> None:
    """Walk a directory and emit one JSON record per file."""
    if not root.exists() or not root.is_dir():
        raise SystemExit(f"Input path must be an existing directory: {root}")

    files = _iter_files(root)
    output.parent.mkdir(parents=True, exist_ok=True)

    progress = Progress(
        TextColumn("[bold blue]inventory"),
        BarColumn(),
        TaskProgressColumn(),
    )
    task_description = f"Hashing {len(files)} files"
    with progress, output.open("w", encoding="utf-8") as sink:
        task_id = progress.add_task(task_description, total=len(files))
        for path in files:
            record = _record_for(path)
            sink.write(json.dumps(asdict(record), ensure_ascii=True) + "\n")
            progress.advance(task_id)

    print(f"Wrote {len(files)} records to {output}")
