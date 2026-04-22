# Add Table and Migration

Use this prompt when adding a new Postgres-backed table to the Layer 3 or
Layer 4 data model.

## Checklist

1. Define the SQLAlchemy model under `src/ctl_agent/db/models.py`. Use
   `Mapped[...]` and `mapped_column(...)` typed annotations.
2. Mirror the schema in Pydantic under `src/ctl_agent/schema/` for API
   serialisation. Never return ORM instances from the API.
3. Add an Alembic revision under `alembic/versions/` with both `upgrade` and
   `downgrade` implementations.
4. Ensure row-level security (RLS) is declared on every table that can
   contain deal-specific data. Default: policy on `deal_id`.
5. Add an integration test under `tests/` that creates, reads, and deletes at
   least one row. Use SQLite by default; Postgres-only features belong behind
   a `pytest.mark.pg` marker.
6. Document the table in `docs/proposal/appendix-a-technical-prd.md`.

## Anti-patterns

- Do not bypass Alembic by running raw `CREATE TABLE` in application code.
- Do not introduce foreign-key-less references between tables.
- Do not call out to LLMs from inside the DB adapter; keep layers pure.
