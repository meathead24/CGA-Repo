# CTL Document Knowledge Base (In-House) Architecture

This repository operationalizes a four-layer architecture for legally reliable
document intelligence in CGA's Azure tenant.

## Core Problem Statement

Given a heterogeneous corpus of multi-version legal documents, the system must:

1. Identify the most recent executed version for each document lineage.
2. Answer user questions with verbatim citations to controlling text.
3. Remain MNPI-safe by running entirely inside CGA-controlled infrastructure.
4. Support future use cases (loan docs, risk analytics, underwriting) without
   architectural rebuilds.

## Four Layers

### Layer 1: Inventory + Triage

Purpose: produce an objective inventory of all candidate files before any AI use.

Artifacts:

- `manifest.jsonl` from `ctl-agent inventory`
- `triaged.jsonl` from `ctl-agent triage`

Baseline metadata:

- Content hash (SHA-256), path, size, extension, mtime
- Page count and first-page text for PDFs
- OCR hint (`needs_ocr`)
- First-pass doc type guess (`doc_type_guess`)

### Layer 2: Classification + Extraction

Purpose: classify each document and extract structured fields with confidence and
citations.

Outputs should include:

- `doc_type` (base lease, amendment, SNDA, estoppel, loan agreement, etc.)
- Canonical tenant and property identifiers
- Execution-date signals and confidence
- Type-specific extracted fields and citations
- Review flags for low-confidence fields

### Layer 3: Version Resolution (Load-Bearing Layer)

Purpose: resolve document lineage and mark canonical controlling versions.

Required outputs:

- `document_group` keyed by normalized tenant + property
- `document_lineage` with role, sequence, executed flag, supersession chain, and
  canonical markers

This layer enables supersession-aware legal answers and prevents citing drafts.

### Layer 4: Retrieval + Generation

Purpose: answer natural-language questions using only authoritative sources.

Retrieval strategy:

- Structured path (NL → SQL over extracted fields)
- Semantic path (embeddings + vector search over passages)
- Merge via rank fusion

Hard requirement:

- Filter by canonical lineage by default.
- Return citations including source document, page/section, and verbatim quote.

## Guiding Principles

1. **Reliability over demo quality**: legal reliability comes from Layers 1–3.
2. **Citations are mandatory**: no claim without source anchors.
3. **Human-in-the-loop by design**: ambiguous lineage goes to review queue.
4. **Additive extensibility**: new document families add schema/prompt modules.

