"""Typer-based command-line entry points.

Usage:

    ctl-agent inventory <path> --output manifest.jsonl
    ctl-agent triage manifest.jsonl --output triaged.jsonl
    ctl-agent classify triaged.jsonl --output classified.jsonl
    ctl-agent dedup manifest.jsonl
    ctl-agent serve --port 8000
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import typer
from rich.console import Console
from rich.progress import BarColumn, Progress, SpinnerColumn, TextColumn, TimeElapsedColumn

from .extraction.classifier import classify
from .ingestion.inventory import (
    duplicate_groups,
    read_manifest,
    record_for_file,
    walk_documents,
    write_manifest,
)
from .ingestion.triage import read_triage, triage_record, write_triage

app = typer.Typer(add_completion=False, help="CTL document knowledge base CLI.")
console = Console()


@app.command()
def inventory(
    root: Path = typer.Argument(..., exists=True, help="Directory or file to index."),
    output: Path = typer.Option(Path("manifest.jsonl"), "--output", "-o"),
) -> None:
    """Walk ``root``, hash every document-like file, write JSONL manifest."""
    paths = list(walk_documents(root))
    if not paths:
        console.print("[yellow]No document-like files found.[/yellow]")
        output.write_text("")
        return
    records = []
    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TextColumn("{task.completed}/{task.total}"),
        TimeElapsedColumn(),
        console=console,
        transient=True,
    ) as progress:
        task = progress.add_task("Hashing files...", total=len(paths))
        for path in paths:
            records.append(record_for_file(path))
            progress.advance(task)
    with output.open("w", encoding="utf-8") as fh:
        n = write_manifest(records, fh)
    console.print(f"[green]Wrote {n} records to {output}[/green]")


@app.command()
def triage(
    manifest: Path = typer.Argument(..., exists=True, help="Manifest produced by `inventory`."),
    output: Path = typer.Option(Path("triaged.jsonl"), "--output", "-o"),
) -> None:
    """Enrich a manifest with page counts, first-page text, doc_type guess."""
    with manifest.open("r", encoding="utf-8") as fh:
        records = list(read_manifest(fh))
    if not records:
        console.print("[yellow]Manifest is empty.[/yellow]")
        output.write_text("")
        return
    triaged = []
    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TextColumn("{task.completed}/{task.total}"),
        TimeElapsedColumn(),
        console=console,
        transient=True,
    ) as progress:
        task = progress.add_task("Triaging documents...", total=len(records))
        for rec in records:
            triaged.append(triage_record(rec))
            progress.advance(task)
    with output.open("w", encoding="utf-8") as fh:
        n = write_triage(triaged, fh)
    console.print(f"[green]Wrote {n} triage records to {output}[/green]")


@app.command("classify")
def classify_cmd(
    triaged: Path = typer.Argument(..., exists=True, metavar="TRIAGED"),
    output: Path = typer.Option(Path("classified.jsonl"), "--output", "-o"),
) -> None:
    """Classify each triaged record (keyword fast-path + LLM fallback)."""
    with triaged.open("r", encoding="utf-8") as fh:
        records = list(read_triage(fh))
    results: list[dict[str, object]] = []
    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TextColumn("{task.completed}/{task.total}"),
        TimeElapsedColumn(),
        console=console,
        transient=True,
    ) as progress:
        task = progress.add_task("Classifying...", total=len(records))
        for rec in records:
            verdict = classify(rec)
            results.append(
                {
                    "file_id": rec.file_id,
                    "filename": rec.filename,
                    **verdict.to_dict(),
                }
            )
            progress.advance(task)
    with output.open("w", encoding="utf-8") as fh:
        for row in results:
            fh.write(json.dumps(row))
            fh.write("\n")
    console.print(f"[green]Wrote {len(results)} classifications to {output}[/green]")


@app.command()
def dedup(
    manifest: Path = typer.Argument(..., exists=True),
) -> None:
    """Report duplicate files (same SHA-256) in a manifest."""
    with manifest.open("r", encoding="utf-8") as fh:
        groups = duplicate_groups(read_manifest(fh))
    if not groups:
        console.print("[green]No duplicates found.[/green]")
        return
    for sha, recs in groups.items():
        console.print(f"[bold]SHA-256 {sha[:12]}…[/bold] — {len(recs)} copies")
        for r in recs:
            console.print(f"  {r.original_path}")


@app.command()
def serve(
    host: str = typer.Option("127.0.0.1", "--host"),
    port: int = typer.Option(8000, "--port"),
) -> None:
    """Launch the FastAPI server (requires the `server` extra)."""
    try:
        import uvicorn  # type: ignore[import-not-found]
    except ImportError as exc:  # pragma: no cover
        console.print(f"[red]uvicorn not installed: {exc}[/red]")
        sys.exit(1)
    from .api.main import create_app

    uvicorn.run(create_app(), host=host, port=port)


def main() -> None:  # pragma: no cover — thin wrapper
    app()


if __name__ == "__main__":  # pragma: no cover
    main()
