"""Critic pass: inspect a structured extraction for internal consistency.

The critic runs *after* the extractor and is free to demote confidence or
raise issues. It never rewrites values — only flags.

In production the critic is an LLM call. In stub mode (and in unit tests) the
critic runs a small rule-based pass so the critic → extractor contract is
still exercised end-to-end.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..schema.common import Confidence, ExtractedField
from .llm_client import LLMClient


@dataclass(frozen=True)
class CriticIssue:
    field: str
    severity: str  # "info" | "warn" | "error"
    message: str


@dataclass(frozen=True)
class CriticReport:
    verdict: str  # "pass" | "review" | "fail"
    issues: tuple[CriticIssue, ...]

    def has_errors(self) -> bool:
        return any(i.severity == "error" for i in self.issues)


def _rule_based_critique(extraction: Any) -> CriticReport:
    """Cheap local sanity checks that don't need an LLM."""
    issues: list[CriticIssue] = []
    # Walk pydantic fields one level deep looking for ExtractedField objects.
    data = extraction.model_dump() if hasattr(extraction, "model_dump") else extraction
    for key, val in data.items():
        if not isinstance(val, dict):
            continue
        if "confidence" not in val:
            continue
        confidence = val.get("confidence")
        citations = val.get("citations") or []
        value = val.get("value")
        if (
            confidence in (Confidence.HIGH.value, Confidence.MEDIUM.value)
            and value is not None
            and not citations
        ):
            issues.append(
                CriticIssue(
                    field=key,
                    severity="warn",
                    message="High/Medium-confidence field has no citations.",
                )
            )
        if confidence == Confidence.HIGH.value and not value and value is not False:
            issues.append(
                CriticIssue(
                    field=key,
                    severity="warn",
                    message="High-confidence field has empty value.",
                )
            )

    if any(i.severity == "error" for i in issues):
        verdict = "fail"
    elif issues:
        verdict = "review"
    else:
        verdict = "pass"
    return CriticReport(verdict=verdict, issues=tuple(issues))


def critique(extraction: Any, *, client: LLMClient | None = None) -> CriticReport:
    """Run the critic over an extraction. In stub mode this is rule-based only."""
    rule_report = _rule_based_critique(extraction)
    client = client or LLMClient()
    if client.is_stubbed:
        return rule_report
    # Real mode: combine rule-based with LLM critique (simple concatenation).
    # The LLM prompt intentionally kept minimal; full prompt lives in ops docs.
    resp = client.complete_json(
        system_prompt=(
            "You are a critic verifying a legal-document extraction. "
            "Return JSON with keys verdict (pass|review|fail) and issues "
            "(list of {field, severity, message})."
        ),
        user_prompt=(extraction.model_dump_json() if hasattr(extraction, "model_dump_json") else str(extraction)),
        temperature=0.0,
        max_tokens=512,
    )
    llm_data = resp.structured or {}
    llm_issues = tuple(
        CriticIssue(
            field=str(i.get("field", "")),
            severity=str(i.get("severity", "info")),
            message=str(i.get("message", "")),
        )
        for i in llm_data.get("issues", [])
        if isinstance(i, dict)
    )
    combined = rule_report.issues + llm_issues
    verdict = str(llm_data.get("verdict", rule_report.verdict))
    return CriticReport(verdict=verdict, issues=combined)


def apply_critic_demotion(extraction: Any, report: CriticReport) -> None:
    """Demote confidence to LOW on fields flagged at severity >= warn."""
    flagged = {i.field for i in report.issues if i.severity in {"warn", "error"}}
    if not flagged:
        return
    for field in flagged:
        attr = getattr(extraction, field, None)
        if isinstance(attr, ExtractedField) and attr.confidence in {
            Confidence.HIGH,
            Confidence.MEDIUM,
        }:
            attr.confidence = Confidence.LOW
