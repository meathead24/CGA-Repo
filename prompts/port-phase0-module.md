# Port Phase 0 Module

Use this prompt when asking Claude Code to port a Phase 0 `ctl_extractor`
module into the `src/ctl_agent/` package.

## Inputs

- Source file under `phase0/ctl_extractor/` (or a link to it).
- Target path inside `src/ctl_agent/`.

## Rules

1. Preserve the module's public API (function names and signatures) unless the
   change is called out explicitly.
2. Swap synchronous DB calls for `async` SQLAlchemy (where applicable).
3. Replace direct `openai` calls with `ctl_agent.extraction.llm_client.LLMClient`.
4. Keep the critic-verification loop: extractor → critic → demote low-confidence
   fields → return.
5. Every Pydantic field must be an `ExtractedField[T]` so citations and
   confidence travel with the value.
6. Add unit tests covering each logical branch, honouring `LLM_STUB_MODE=true`.
7. Commit the port as one change; do not mix unrelated edits.

## Non-goals

- Do not introduce new fields unless the new schema explicitly adds them.
- Do not refactor adjacent modules; open a follow-up task instead.
