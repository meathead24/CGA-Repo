"""FastAPI routes for the CTL knowledge base.

The store is injected via dependency so production can swap
:class:`InMemoryDocumentStore` for a SQLAlchemy-backed implementation without
changing route code.

This module does not start a server on import; it only exposes ``create_app``
and the app instance used by the CLI / ASGI server.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel

from ..retrieval.answer import AnswerResponse, compose_answer
from ..retrieval.hybrid_search import DocumentStore, InMemoryDocumentStore, hybrid_search


class QueryRequest(BaseModel):
    question: str
    top_k: int = 5


def _build_store_state() -> dict[str, Any]:
    return {"store": InMemoryDocumentStore()}


def create_app(store: DocumentStore | None = None):
    """Return a configured FastAPI application.

    Importing ``fastapi`` is deferred so the library is usable without the
    optional ``server`` extra installed.
    """
    try:
        from fastapi import Depends, FastAPI, HTTPException  # type: ignore[import-not-found]
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError(
            "fastapi is not installed. Install with `pip install -e '.[server]'`."
        ) from exc

    app = FastAPI(title="CTL Knowledge Base", version="0.1.0")
    state = _build_store_state()
    if store is not None:
        state["store"] = store

    def get_store() -> DocumentStore:
        return state["store"]

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/documents")
    def list_documents(store: DocumentStore = Depends(get_store)) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for doc in store.all_documents():
            out.append(
                {
                    "document_id": doc.document_id,
                    "filename": doc.filename,
                    "lineage_role": (doc.lineage.lineage_role.value if doc.lineage else None),
                    "is_canonical": doc.is_canonical(),
                    "is_executed": doc.lineage.is_executed if doc.lineage else None,
                    "execution_date": (
                        doc.lineage.execution_date.isoformat()
                        if doc.lineage and doc.lineage.execution_date
                        else None
                    ),
                }
            )
        return out

    @app.get("/documents/{document_id}")
    def get_document(document_id: str, store: DocumentStore = Depends(get_store)) -> dict[str, Any]:
        if isinstance(store, InMemoryDocumentStore):
            doc = store.get(document_id)
        else:
            doc = next((d for d in store.all_documents() if d.document_id == document_id), None)
        if doc is None:
            raise HTTPException(status_code=404, detail="document not found")
        return {
            "document_id": doc.document_id,
            "filename": doc.filename,
            "extraction": doc.extraction.model_dump(mode="json"),
            "lineage": (
                {
                    "role": doc.lineage.lineage_role.value,
                    "is_canonical": doc.lineage.is_canonical,
                    "is_executed": doc.lineage.is_executed,
                    "execution_date": (
                        doc.lineage.execution_date.isoformat() if doc.lineage.execution_date else None
                    ),
                    "amendment_sequence": doc.lineage.amendment_sequence,
                    "superseded_by": doc.lineage.superseded_by,
                    "review_required": doc.lineage.review_required,
                    "reasons": list(doc.lineage.reasons),
                }
                if doc.lineage
                else None
            ),
        }

    @app.post("/query", response_model=AnswerResponse)
    def query(req: QueryRequest, store: DocumentStore = Depends(get_store)) -> AnswerResponse:
        plan, matching_docs, chunks = hybrid_search(req.question, store, top_k=req.top_k)
        filtered = sum(1 for d in store.all_documents() if not d.is_canonical())
        return compose_answer(
            req.question,
            chunks,
            matching_docs,
            filtered_document_count=filtered,
        )

    return app


__all__ = ["create_app", "QueryRequest"]
