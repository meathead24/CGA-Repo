"""Thin wrapper around Azure OpenAI with an offline stub mode.

Every place in the codebase that calls an LLM goes through :class:`LLMClient`.
When ``LLM_STUB_MODE=true`` in the environment, all methods return
deterministic canned responses so tests and local runs never hit the network.

Stub behaviour is intentionally dumb: it inspects the prompt for a few
well-known markers and returns matching canned JSON. This lets us exercise the
full classify → extract → resolve → answer pipeline without Azure credentials.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from typing import Any

from ..config import settings

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class LLMResponse:
    """Normalised LLM output.

    ``text`` always holds the model's raw response (possibly a JSON string).
    ``structured`` is populated when the caller requested JSON mode and the
    response parsed cleanly.
    """

    text: str
    structured: dict[str, Any] | None = None


class LLMClient:
    """Call Azure OpenAI, or return a canned response in stub mode."""

    def __init__(self) -> None:
        self._settings = settings()
        self._azure_client: Any | None = None  # lazily imported

    @property
    def is_stubbed(self) -> bool:
        return self._settings.llm_stub_mode

    def complete_json(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        temperature: float = 0.0,
        max_tokens: int = 1024,
    ) -> LLMResponse:
        """Request a JSON response.

        The caller is expected to instruct the model to respond with JSON in
        the system prompt. We do best-effort JSON parsing and return both
        ``text`` and ``structured``.
        """
        if self.is_stubbed:
            stub = _stub_response(system_prompt, user_prompt)
            return LLMResponse(text=json.dumps(stub), structured=stub)

        client = self._get_azure_client()
        completion = client.chat.completions.create(  # type: ignore[attr-defined]
            model=self._settings.azure_openai_deployment,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            temperature=temperature,
            max_tokens=max_tokens,
            response_format={"type": "json_object"},
        )
        text = completion.choices[0].message.content or ""
        try:
            structured = json.loads(text)
        except json.JSONDecodeError:
            structured = None
        return LLMResponse(text=text, structured=structured)

    def embed(self, texts: list[str]) -> list[list[float]]:
        """Return one embedding per input string.

        Stub mode returns deterministic pseudo-embeddings derived from a hash
        of the text, suitable for integration tests that need pgvector-shaped
        data but not real semantic similarity.
        """
        if self.is_stubbed:
            return [_stub_embedding(t) for t in texts]
        client = self._get_azure_client()
        resp = client.embeddings.create(  # type: ignore[attr-defined]
            model=self._settings.azure_openai_embedding_deployment,
            input=texts,
        )
        return [d.embedding for d in resp.data]

    # -- internals --------------------------------------------------------

    def _get_azure_client(self) -> Any:
        if self._azure_client is not None:
            return self._azure_client
        try:
            from openai import AzureOpenAI  # type: ignore[import-not-found]
        except ImportError as exc:  # pragma: no cover — optional dep
            raise RuntimeError(
                "openai package not installed. "
                "Install with `pip install -e '.[azure]'` or set LLM_STUB_MODE=true."
            ) from exc
        if not self._settings.azure_openai_endpoint or not self._settings.azure_openai_api_key:
            raise RuntimeError(
                "AZURE_OPENAI_ENDPOINT / AZURE_OPENAI_API_KEY not configured. "
                "Set them or run with LLM_STUB_MODE=true."
            )
        self._azure_client = AzureOpenAI(
            api_key=self._settings.azure_openai_api_key,
            azure_endpoint=self._settings.azure_openai_endpoint,
            api_version=self._settings.azure_openai_api_version,
        )
        return self._azure_client


# ---------------------------------------------------------------------------
# Stub responses — intentionally simple. They're enough for tests.
# ---------------------------------------------------------------------------

_CLASSIFIER_MARKERS: tuple[tuple[str, str], ...] = (
    # Markers are normalised the same way the user prompt is (see _normalise_prompt).
    ("subordination non disturbance", "snda"),
    ("snda", "snda"),
    ("estoppel certificate", "estoppel"),
    ("hell or high water", "hohw"),
    ("environmental indemnity", "environmental_indemnity"),
    ("loan agreement", "loan_agreement"),
    ("promissory note", "loan_agreement"),
    ("guaranty of lease", "guaranty"),
    ("purchase option", "purchase_option"),
    ("first amendment", "amendment"),
    ("second amendment", "amendment"),
    ("amendment to lease", "amendment"),
    ("lease agreement", "base_lease"),
    ("deed of lease", "base_lease"),
)


def _normalise_prompt(text: str) -> str:
    """Fold hyphens, underscores, dots, commas, and runs of whitespace into single spaces."""
    folded = re.sub(r"[_\-.,]+", " ", text.lower())
    return re.sub(r"\s+", " ", folded).strip()


def _stub_response(system_prompt: str, user_prompt: str) -> dict[str, Any]:
    combined = f"{system_prompt}\n{user_prompt}".lower()
    if "classify" in combined and "document" in combined:
        return _stub_classifier(user_prompt)
    if "extract" in combined and "lease" in combined:
        return _stub_lease_extraction(user_prompt)
    if "extract" in combined and "loan" in combined:
        return _stub_loan_extraction(user_prompt)
    if "critic" in combined or "verify" in combined:
        return {"verdict": "pass", "issues": []}
    if "answer" in combined and "citations" in combined:
        return _stub_answer(user_prompt)
    return {}


def _stub_classifier(user_prompt: str) -> dict[str, Any]:
    text = _normalise_prompt(user_prompt)
    for marker, doc_type in _CLASSIFIER_MARKERS:
        if marker in text:
            return {"document_type": doc_type, "confidence": "high", "reason": f"marker:{marker}"}
    return {"document_type": "unknown", "confidence": "low", "reason": "no markers matched"}


def _stub_lease_extraction(user_prompt: str) -> dict[str, Any]:
    # Unescape JSON-encoded newlines so line-anchored regexes work.
    text = user_prompt.replace("\\n", "\n").replace("\\r", "\n")
    tenant_match = re.search(
        r"(?:tenant|borrower|lessee)[:\s]+([A-Z][A-Za-z0-9 &,.'\-]+?)(?:,|\n|$)",
        text,
        re.IGNORECASE | re.MULTILINE,
    )
    address_match = re.search(
        r"(\d+\s+[A-Z][A-Za-z0-9 .]+?(?:Street|St\.?|Avenue|Ave\.?|Boulevard|Blvd\.?|Road|Rd\.?|Drive|Dr\.?|Lane|Ln\.?|Way|Parkway|Pkwy\.?|Highway|Hwy\.?))",
        text,
    )
    city_match = re.search(r",\s*([A-Z][A-Za-z ]+?),\s*([A-Z]{2})\b", text)
    date_match = re.search(r"(?:execution_date|dated as of|dated)[:\s]+(\d{4}-\d{2}-\d{2})", text, re.I)
    if not date_match:
        date_match = re.search(r"(\d{4}-\d{2}-\d{2})", text)
    out: dict[str, Any] = {
        "tenant": tenant_match.group(1).strip().rstrip(",") if tenant_match else "Acme Co.",
        "landlord": "Sample Landlord LLC",
        "property_address": address_match.group(1) if address_match else "100 Main St",
        "execution_date": date_match.group(1) if date_match else "2018-12-15",
        "initial_annual_rent": "100000.00",
        "initial_term_years": 20,
    }
    if city_match:
        out["property_city"] = city_match.group(1).strip()
        out["property_state"] = city_match.group(2).strip()
    return out


def _stub_loan_extraction(user_prompt: str) -> dict[str, Any]:
    text = user_prompt.replace("\\n", "\n").replace("\\r", "\n")
    borrower_match = re.search(r"borrower[:\s]+([A-Z][A-Za-z0-9 &,.'\-]+?)(?:,|\n|$)", text, re.I | re.M)
    lender_match = re.search(r"lender[:\s]+([A-Z][A-Za-z0-9 &,.'\-]+?)(?:,|\n|$)", text, re.I | re.M)
    principal_match = re.search(r"principal[:\s]+\$?([\d,]+(?:\.\d{2})?)", text, re.I)
    maturity_match = re.search(r"maturity[:\s]+(\d{4}-\d{2}-\d{2})", text, re.I)
    return {
        "borrower": borrower_match.group(1).strip().rstrip(",") if borrower_match else "Sample Borrower LLC",
        "lender": lender_match.group(1).strip().rstrip(",") if lender_match else "Sample Lender Bank",
        "principal": (principal_match.group(1).replace(",", "") if principal_match else "10000000.00"),
        "interest_rate_type": "fixed",
        "interest_rate_fixed": "0.0625",
        "maturity_date": maturity_match.group(1) if maturity_match else "2035-12-15",
    }


def _stub_answer(user_prompt: str) -> dict[str, Any]:
    return {
        "answer": (
            "Stubbed answer. Enable Azure OpenAI by unsetting LLM_STUB_MODE "
            "to receive a real response."
        ),
        "citations": [],
        "superseded_warning": False,
    }


def _stub_embedding(text: str, dim: int = 16) -> list[float]:
    import hashlib

    digest = hashlib.sha256(text.encode("utf-8")).digest()
    # Turn bytes into stable floats in [-1, 1].
    return [(b / 127.5) - 1.0 for b in digest[:dim]]
