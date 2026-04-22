"""CLI entrypoint for CTL agent tooling."""

from __future__ import annotations

import argparse
from pathlib import Path

from ctl_agent.ingestion.inventory import run_inventory
from ctl_agent.ingestion.triage import run_triage

def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ctl-agent",
        description="CTL document knowledge base command line tooling.",
    )

    subparsers = parser.add_subparsers(dest="command")

    inventory_parser = subparsers.add_parser(
        "inventory",
        help="Create a manifest for all files under a directory.",
    )
    inventory_parser.add_argument("path", type=Path)
    inventory_parser.add_argument("--output", type=Path, default=Path("manifest.jsonl"))

    triage_parser = subparsers.add_parser(
        "triage",
        help="Enrich an inventory manifest with first-pass metadata.",
    )
    triage_parser.add_argument("manifest", type=Path)
    triage_parser.add_argument("--output", type=Path, default=Path("triaged.jsonl"))

    return parser


def main() -> None:
    parser = _build_parser()
    args = parser.parse_args()

    if args.command is None:
        parser.print_help()
        return

    if args.command == "inventory":
        run_inventory(args.path, args.output)
        return

    if args.command == "triage":
        run_triage(args.manifest, args.output)
        return

    raise SystemExit(f"Unsupported command: {args.command}")
