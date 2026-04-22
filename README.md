# CTL Document Knowledge Base

An in-house system for **CGA's credit-tenant-lease (CTL) document corpus**.

Given ~1,000+ multi-version legal documents across hundreds of deals with
inconsistent naming, this project:

1. **Inventories** every file (SHA-256, dedup, triage),
2. **Classifies & extracts** structured fields per document type (lease vs.
   amendment vs. SNDA vs. loan agreement vs. …),
3. **Resolves version lineage** — identifies the canonical *most-recent
   executed* version for every agreement,
4. **Retrieves and answers** natural-language questions with verbatim citations
   that respect supersession.

MNPI-safe: all inference runs against Azure OpenAI inside CGA's tenant; no data
leaves the boundary. Everything is designed to be testable offline via
`LLM_STUB_MODE=true`.

## Status

This repository currently contains the **Phase 1 scaffold**:

* Layer 1 (inventory + triage) — production-ready, no external dependencies.
* Layer 2 (classify + extract) — Pydantic schemas complete; LLM adapter works
  against Azure OpenAI, offline stub included.
* Layer 3 (grouping + lineage) — normalization, fuzzy matching, execution
  detection, and canonical marking all implemented.
* Layer 4 (hybrid retrieval + answer) — in-memory retriever with structured +
  semantic paths, supersession-aware answer composer.
* FastAPI surface — `/healthz`, `/documents`, `/query` endpoints.

What's intentionally **not yet wired up** (and deferred to later sessions in
the build plan):

* SQLAlchemy + Alembic models for Postgres + pgvector.
* Azure Form Recognizer integration for scanned PDFs.
* Email indexing via Microsoft Graph.
* CLI commands for extract / group / resolve (the modules are implemented;
  the CLI wrappers are TODO).

---

## Architecture

```
Layer 4 — Retrieval + Generation      (ctl_agent.retrieval)
Layer 3 — Version Resolution           (ctl_agent.resolution)
Layer 2 — Classification + Extraction  (ctl_agent.extraction, ctl_agent.schema)
Layer 1 — Inventory + Triage           (ctl_agent.ingestion)
```

Build bottom-up. Skip a layer and the ones above it are fragile.

See [`docs/proposal/appendix-a-technical-prd.md`](docs/proposal/appendix-a-technical-prd.md)
for the full design spec.

---

## Install

```bash
pip install -e '.[dev]'           # core + dev tooling
pip install -e '.[dev,server]'    # with FastAPI + SQLAlchemy + pgvector
pip install -e '.[dev,azure]'     # with Azure OpenAI + Form Recognizer
```

`pdfinfo` and `pdftotext` (from `poppler-utils`) are used by the triage layer
but are optional — files with no text layer are simply flagged `needs_ocr=True`.

```bash
sudo apt-get install -y poppler-utils    # Debian / Ubuntu
brew install poppler                      # macOS
```

---

## Quickstart

```bash
# 1. Inventory every file under a tree
ctl-agent inventory /path/to/corpus --output manifest.jsonl

# 2. Enrich with page count, first-page text, doc-type guess
ctl-agent triage manifest.jsonl --output triaged.jsonl

# 3. Classify ambiguous documents via LLM (or stub)
LLM_STUB_MODE=true ctl-agent classify triaged.jsonl --output classified.jsonl

# 4. Extract per-type structured fields (requires Azure OpenAI or stub)
LLM_STUB_MODE=true ctl-agent extract classified.jsonl --output extracted.jsonl

# 5. Group documents by (tenant, property) and resolve lineage
ctl-agent group extracted.jsonl --output groups.jsonl
ctl-agent resolve extracted.jsonl groups.jsonl --output lineage.jsonl

# 6. Serve the retrieval API
ctl-agent serve --port 8000
```

All commands are idempotent; running `inventory` again against an unchanged
corpus produces byte-identical manifests.

---

## Testing

```bash
pytest
```

The test suite runs without any network, LLM, or database dependencies. Azure
calls are stubbed via `LLM_STUB_MODE=true`, and SQLAlchemy integration tests
target SQLite by default.

---

## Layers at a Glance

| Layer | Purpose | Key modules | LLM? |
|-------|---------|-------------|------|
| 1 — Inventory | File walk, SHA-256, dedup | `ingestion.inventory`, `ingestion.triage` | No |
| 2 — Extraction | Doc-type classify, per-type field extraction + critic | `extraction.classifier`, `extraction.lease_extractor`, `extraction.loan_extractor` | Yes |
| 3 — Resolution | Group by deal, detect execution, mark canonical | `resolution.grouping`, `resolution.lineage` | Optional |
| 4 — Retrieval | NL-to-SQL + semantic search → cited answer | `retrieval.hybrid_search`, `retrieval.answer` | Yes |

---

## Directory Layout

```
src/ctl_agent/
  cli.py                    # Typer entry point
  config.py                 # Env config (LLM_STUB_MODE, Azure creds, …)
  ingestion/                # Layer 1
    inventory.py
    triage.py
  schema/                   # Pydantic extraction schemas
    common.py               # ExtractedField, Citation, Confidence
    lease.py                # CTLExtraction (25 fields)
    loan.py                 # LoanExtraction (~20 fields)
  extraction/               # Layer 2
    classifier.py
    lease_extractor.py
    loan_extractor.py
    critic.py
    llm_client.py           # Azure OpenAI wrapper with stub mode
  resolution/               # Layer 3
    grouping.py
    lineage.py
  retrieval/                # Layer 4
    hybrid_search.py
    answer.py
  api/
    main.py                 # FastAPI app
  db/
    models.py               # SQLAlchemy models
tests/
  ...
```
