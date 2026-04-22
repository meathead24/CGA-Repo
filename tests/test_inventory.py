from __future__ import annotations

import io
from pathlib import Path

from ctl_agent.ingestion.inventory import (
    build_manifest,
    duplicate_groups,
    read_manifest,
    record_for_file,
    sha256_of_file,
    walk_documents,
    write_manifest,
)


def test_walk_documents_only_yields_known_suffixes(tmp_corpus: Path) -> None:
    paths = {p.name for p in walk_documents(tmp_corpus)}
    assert "random_file.txt" in paths
    assert all(p.lower().endswith((".pdf", ".txt", ".docx")) for p in paths)


def test_walk_documents_skips_dotfiles(tmp_path: Path) -> None:
    (tmp_path / ".hidden.pdf").write_text("x")
    (tmp_path / "visible.pdf").write_text("y")
    paths = {p.name for p in walk_documents(tmp_path)}
    assert paths == {"visible.pdf"}


def test_record_for_file_has_stable_hash(tmp_path: Path) -> None:
    p = tmp_path / "a.pdf"
    p.write_bytes(b"hello world")
    rec = record_for_file(p)
    assert rec.sha256 == sha256_of_file(p)
    assert rec.file_id == rec.sha256[:12]
    assert rec.size_bytes == len(b"hello world")


def test_build_manifest_round_trips(tmp_corpus: Path) -> None:
    records = build_manifest(tmp_corpus)
    assert records
    buf = io.StringIO()
    n = write_manifest(records, buf)
    assert n == len(records)
    buf.seek(0)
    round_trip = list(read_manifest(buf))
    assert [r.sha256 for r in round_trip] == [r.sha256 for r in records]


def test_duplicate_groups_finds_identical_files(tmp_corpus: Path) -> None:
    records = build_manifest(tmp_corpus)
    groups = duplicate_groups(records)
    # The fixture deliberately contains one duplicated lease body.
    assert groups, "expected at least one duplicate group"
    saw_expected_dup = False
    for _sha, recs in groups.items():
        filenames = {r.filename for r in recs}
        if "duplicate_copy.txt" in filenames:
            saw_expected_dup = True
    assert saw_expected_dup
