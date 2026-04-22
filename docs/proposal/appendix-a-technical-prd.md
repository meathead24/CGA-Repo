# Appendix A — Technical PRD

This document is the **source of truth** for the module-level design of the
CTL knowledge base. It tracks the four-layer architecture described in the
Phase 1 proposal and cross-references the implementation in
`src/ctl_agent/`.

---

## 1. Architecture Recap

```
Layer 4 — Retrieval + Generation      (src/ctl_agent/retrieval/)
Layer 3 — Version Resolution           (src/ctl_agent/resolution/)
Layer 2 — Classification + Extraction  (src/ctl_agent/extraction/, schema/)
Layer 1 — Inventory + Triage           (src/ctl_agent/ingestion/)
```

Layers are one-way dependencies: a module may import from layers below it but
never from layers above.

---

## 2. Layer 1 — Inventory + Triage

### 2.1 Inventory

`src/ctl_agent/ingestion/inventory.py` produces a JSONL manifest of every
document-like file under a root directory.

Fields per record:

| Field            | Type    | Source                          |
|------------------|---------|---------------------------------|
| `file_id`        | string  | SHA-256 prefix (12 chars)       |
| `sha256`         | string  | Full SHA-256 digest             |
| `original_path`  | string  | Absolute filesystem path        |
| `filename`       | string  | Basename                        |
| `suffix`         | string  | Lowercase extension             |
| `size_bytes`     | int     | `stat(path).st_size`            |
| `mtime`          | string  | ISO-8601 UTC modification time  |

Dedup: two records sharing a `sha256` are duplicates. Layer 1 records both;
downstream layers decide how to handle them.

### 2.2 Triage

`src/ctl_agent/ingestion/triage.py` enriches each manifest record with
`page_count`, `first_page_text`, `needs_ocr`, and a keyword-based
`doc_type_guess`. The triage layer is the last LLM-free step.

---

## 3. Layer 2 — Classification + Extraction

### 3.1 Classifier

`src/ctl_agent/extraction/classifier.py` assigns a `DocumentType`. The keyword
fast-path triggers when the triage guess scored ≥ 0.9; otherwise we invoke the
LLM via `LLMClient`.

### 3.2 Extractors

Two Pydantic schemas live under `src/ctl_agent/schema/`:

- `CTLExtraction` (`lease.py`) — 25-field lease schema covering identity,
  term, rent, legal protections, casualty/condemnation, purchase option, and
  financial-reporting obligations.
- `LoanExtraction` (`loan.py`) — ~20-field loan schema covering parties,
  economic terms, covenants, cash management, events of default, and
  prepayment.

Both extractors follow the pattern:

    LLM call → JSON coercion → rule-based critic → confidence demotion

Every extracted field is an `ExtractedField[T]` with `value`, `confidence`,
and `citations`.

---

## 4. Layer 3 — Version Resolution

### 4.1 Grouping

`src/ctl_agent/resolution/grouping.py` groups documents by
`(tenant_key, property_key)`. Tenant names are normalised (strip corporate
suffixes, lowercase, collapse whitespace) and addresses are normalised via
`usaddress` + a street-suffix map. Fuzzy matches in the 70–90 % band mark the
group `review_required=True`.

### 4.2 Lineage

`src/ctl_agent/resolution/lineage.py` produces a `LineageRecord` per document
with:

| Field                         | Description                                     |
|-------------------------------|-------------------------------------------------|
| `lineage_role`                | base / amendment / draft / ancillary / unknown  |
| `amendment_sequence`          | 1, 2, … for amendments                          |
| `is_executed`                 | Signature block + filename analysis             |
| `execution_date`              | Confidence-ranked across three sources          |
| `execution_date_confidence`   | high / medium / low                             |
| `is_canonical`                | True for the newest executed doc per (role,seq) |
| `superseded_by`               | Document ID of the canonical version            |
| `review_required`             | True when heuristics can't settle unambiguously |

Execution signals, in order of trust:

1. Signature page parsing (`By:` / `/s/` markers).
2. `execution_date` filename token (YYYY-MM-DD, MM-DD-YYYY, etc.).
3. Filesystem `mtime`.

---

## 5. Layer 4 — Retrieval + Generation

### 5.1 Hybrid Search

`src/ctl_agent/retrieval/hybrid_search.py` runs two paths in parallel:

- **Structured**: regex + keyword-driven filters on extracted fields (tenant,
  year, state, etc.).
- **Semantic**: embed the question via `LLMClient.embed`, cosine-score
  against cached chunk embeddings.

Retrieval always filters to canonical documents unless a caller explicitly
overrides. Superseded/draft text is excluded from answers.

### 5.2 Answer Composition

`src/ctl_agent/retrieval/answer.py` returns an `AnswerResponse` with verbatim
citations, a `superseded_warning` flag when amendments modify a cited base
provision, and a count of filtered documents so Henry can see what was left
out.

---

## 6. Offline Mode

All LLM-bearing code paths honour `LLM_STUB_MODE=true`. In stub mode:

- Classifier returns deterministic marker-based results.
- Extractors return schema-valid synthetic payloads derived from regex hits in
  the user prompt.
- Critic runs only the rule-based pass.
- Embeddings are hash-derived pseudo vectors (dim 16).

This keeps the test suite fast, hermetic, and independent of Azure.

---

## 7. Database (Future Work)

The repository currently ships an in-memory store
(`InMemoryDocumentStore`). Production swaps this for SQLAlchemy-backed
tables following the `prompts/add-table-and-migration.md` playbook. Expected
tables:

- `contracts` — one row per `document_id`, joined to inventory metadata.
- `extractions` — JSONB column for `CTLExtraction` / `LoanExtraction`.
- `document_group` — (tenant_key, property_key) unique.
- `document_lineage` — schema per Section 4.2 of this document.
- `chunks` — pgvector-indexed text chunks.
- `citations` — verbatim quotes joined to chunks.

All tables default to row-level-security policies keyed on `deal_id`.
