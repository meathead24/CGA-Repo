from __future__ import annotations

import json
from pathlib import Path

from ctl_agent.ingestion.inventory import run_inventory


def test_inventory_outputs_manifest(tmp_path: Path) -> None:
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    sample = corpus / "lease1.txt"
    sample.write_text("sample-lease-content", encoding="utf-8")

    output = tmp_path / "manifest.jsonl"
    run_inventory(corpus, output)

    lines = output.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1

    row = json.loads(lines[0])
    assert row["filename"] == "lease1.txt"
    assert row["suffix"] == ".txt"
    assert len(row["sha256"]) == 64
    assert len(row["file_id"]) == 12
