# CTL Knowledge Base Implementation Plan

This plan operationalizes the four-layer architecture and explicitly treats
version resolution as a first-class capability.

## Build Sequence

### Session 1: Inventory
- Implement `src/ctl_agent/ingestion/inventory.py`.
- CLI: `ctl-agent inventory <path> --output manifest.jsonl`.
- Output fields:
  - `file_id`
  - `original_path`
  - `filename`
  - `size_bytes`
  - `mtime`
  - `sha256`
  - `suffix`

### Session 2: Triage
- Implement `src/ctl_agent/ingestion/triage.py`.
- CLI: `ctl-agent triage <manifest> --output triaged.jsonl`.
- Enrichment fields:
  - `page_count`
  - `first_page_text`
  - `needs_ocr`
  - `doc_type_guess`

### Session 3: Document Type Classifier
- Build `src/ctl_agent/extraction/classifier.py`.
- Classifies ambiguous documents using Azure OpenAI.
- Output: `{doc_type, confidence}`.

### Session 4: Lease Extraction (Phase 0 port)
- Port extraction + critic verification patterns into
  `src/ctl_agent/extraction/`.
- Preserve extraction confidence and citation behavior.

### Session 5: Loan Extraction
- Add `src/ctl_agent/schema/loan.py`.
- Add `src/ctl_agent/extraction/loan_extractor.py`.
- Mirror extraction + critic pattern for loan-specific fields.

### Session 6: Grouping
- Add `document_group` table.
- Build `src/ctl_agent/resolution/grouping.py` with:
  - tenant normalization
  - address normalization
  - fuzzy matching
  - review queue flags

### Session 7: Lineage / Version Resolution
- Add `document_lineage` table.
- Build `src/ctl_agent/resolution/lineage.py` with:
  - execution detection
  - lineage role assignment
  - supersession chains
  - canonical record selection

### Session 8: Hybrid Retrieval
- Build `src/ctl_agent/retrieval/hybrid_search.py`.
- Add structured + semantic + fusion retrieval.
- Enforce `is_canonical = true` retrieval default.

### Session 9: Answer Composition
- Build `src/ctl_agent/retrieval/answer.py`.
- Return:
  - answer text
  - verbatim citations
  - confidence
  - amendment/supersession handling

### Session 10: API + Integration Tests
- Add FastAPI routes in `src/ctl_agent/api/main.py`.
- Add end-to-end tests using synthetic corpus fixtures.

## Exit Criteria

The MVP is complete when:
- Inventory and triage run on a real corpus.
- Documents are grouped into lineages with canonical flags.
- Queries return supersession-aware answers with citations.
- All retrieval defaults to canonical executed records.
