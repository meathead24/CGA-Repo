"""Runtime configuration.

Everything reads from environment variables so the same code runs in local
dev (``LLM_STUB_MODE=true``, no Azure) and in CGA's Azure tenant (real
Azure OpenAI + Form Recognizer endpoints).
"""

from __future__ import annotations

import os
from dataclasses import dataclass


def _truthy(val: str | None) -> bool:
    return (val or "").strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    """Immutable snapshot of runtime settings."""

    llm_stub_mode: bool
    azure_openai_endpoint: str | None
    azure_openai_api_key: str | None
    azure_openai_api_version: str
    azure_openai_deployment: str
    azure_openai_embedding_deployment: str
    form_recognizer_endpoint: str | None
    form_recognizer_api_key: str | None
    database_url: str

    @classmethod
    def load(cls) -> Settings:
        return cls(
            llm_stub_mode=_truthy(os.environ.get("LLM_STUB_MODE")),
            azure_openai_endpoint=os.environ.get("AZURE_OPENAI_ENDPOINT"),
            azure_openai_api_key=os.environ.get("AZURE_OPENAI_API_KEY"),
            azure_openai_api_version=os.environ.get(
                "AZURE_OPENAI_API_VERSION", "2024-02-15-preview"
            ),
            azure_openai_deployment=os.environ.get(
                "AZURE_OPENAI_DEPLOYMENT", "gpt-4o"
            ),
            azure_openai_embedding_deployment=os.environ.get(
                "AZURE_OPENAI_EMBEDDING_DEPLOYMENT", "text-embedding-3-large"
            ),
            form_recognizer_endpoint=os.environ.get("FORM_RECOGNIZER_ENDPOINT"),
            form_recognizer_api_key=os.environ.get("FORM_RECOGNIZER_API_KEY"),
            database_url=os.environ.get(
                "CTL_DATABASE_URL", "sqlite+aiosqlite:///./ctl.db"
            ),
        )


def settings() -> Settings:
    """Read settings fresh from environment.

    Not cached: tests mutate the environment and expect to see the changes.
    """
    return Settings.load()
