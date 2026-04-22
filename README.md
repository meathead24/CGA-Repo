# CGA CTL Knowledge Base Scaffold

This repository contains a practical scaffold for building an in-house CTL document
knowledge base inside an Azure tenant, with a first-class version-resolution layer.

## Why this exists

The core reliability problem is not only retrieval. It is the sequence:

1. Inventory what files exist
2. Classify documents and extract fields with citations
3. Resolve canonical executed versions across drafts/amendments
4. Retrieve and answer questions with verbatim support

The code here currently includes executable Layer 1/Layer 2 intake tooling and the
implementation roadmap for Layers 3/4.

## Current commands

```bash
ctl-agent inventory <path> --output manifest.jsonl
ctl-agent triage <manifest.jsonl> --output triaged.jsonl
```

## Repository layout

- `docs/architecture.md` — architecture and design rationale
- `docs/implementation-plan.md` — build sequence by module/session
- `docs/intake-questionnaire.md` — intake questions to size corpus scope
- `src/ctl_agent/ingestion/inventory.py` — SHA-256 inventory manifest generator
- `src/ctl_agent/ingestion/triage.py` — first-page triage and OCR/doc-type hints
- `prompts/` — reusable prompt templates referenced in implementation plan

## Notes

- The scaffold is intentionally minimal and additive.
- It is designed so future modules (grouping, lineage, retrieval, answering) can be
  added without breaking the Layer 1/2 contracts.