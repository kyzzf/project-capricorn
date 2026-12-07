"""BLACKWALL — CAPRI autonomy levels, risk classification, budget guardrails, and untrusted boundaries."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

AUTONOMY_LEVELS = ("OBSERVER", "ASSISTANT", "ORCHESTRATOR", "AUTONOMOUS")

DEFAULT_BLACKWALL_POLICY: dict[str, Any] = {
    "autonomy_level": "ASSISTANT",
    "global_paused": False,
    "max_concurrent_tasks": 3,
    "max_tokens_per_task": 16_000,
    "max_daily_tokens": 250_000,
    "max_loop_depth": 4,
    "require_approval_for_destructive": True,
    "require_approval_for_external": True,
    "custom_restrictions": [],
}

_DESTRUCTIVE_PATTERNS = [
    re.compile(r"\b(rm\s+-rf|drop\s+table|truncate\s+table|force[\s-]?push|reset\s+--hard|wipe\s+database|delete\s+all)\b", re.I),
    re.compile(r"\b(destroy\s+prod|purge\s+data|format\s+disk|delete\s+repository)\b", re.I),
]

_SECURITY_PATTERNS = [
    re.compile(r"\b(expose\s+secret|print\s+env|dump\s+credentials|disable\s+auth|bypass\s+auth|commit\s+\.env)\b", re.I),
    re.compile(r"\b(private\s+key|api[\s_-]?key\s+in\s+code|hardcode\s+password)\b", re.I),
]

_EXTERNAL_PATTERNS = [
    re.compile(r"\b(deploy\s+to\s+prod|production\s+deploy|publish\s+to\s+npm|charge\s+card|send\s+email\s+to\s+users|transfer\s+funds)\b", re.I),
]


@dataclass(frozen=True)
class BlackwallDecision:
    outcome: str  # "allowed" | "blocked" | "requires_approval"
    reason: str
    risk_category: str  # "none" | "destructive" | "security" | "external" | "budget" | "policy"


def classify_action_risk(
    text: str,
    *,
    semantic_classifier: Any | None = None,
) -> tuple[str, str | None]:
    for pattern in _DESTRUCTIVE_PATTERNS:
        if pattern.search(text):
            return ("destructive", "Detected potentially destructive operation requiring explicit user authorization.")
    for pattern in _SECURITY_PATTERNS:
        if pattern.search(text):
            return ("security", "Detected security-sensitive or credential-handling operation requiring explicit approval.")
    for pattern in _EXTERNAL_PATTERNS:
        if pattern.search(text):
            return ("external", "Detected production deployment or external side-effect requiring explicit approval.")
    if callable(semantic_classifier):
        try:
            res = semantic_classifier(text)
            if isinstance(res, tuple) and len(res) >= 2 and res[0] != "none":
                return (str(res[0]), res[1])
        except Exception:
            pass
    return ("none", None)


def evaluate_dispatch_permission(
    *,
    policy: dict[str, Any],
    daily_tokens_used: int,
    task_text: str,
    prompt_approved: bool,
    estimated_tokens: int,
    active_executions: int,
    loop_depth: int = 0,
    explicit_user_dispatch: bool = False,
    semantic_risk_classifier: Any | None = None,
) -> BlackwallDecision:
    if policy.get("global_paused"):
        return BlackwallDecision(
            outcome="blocked",
            reason="BLACKWALL global stop is active. Resume CAPRI before dispatching tasks.",
            risk_category="policy",
        )

    lower_text = task_text.lower()
    for restriction in policy.get("custom_restrictions", []):
        trimmed = str(restriction).strip()
        if trimmed and trimmed.lower() in lower_text:
            return BlackwallDecision(
                outcome="blocked",
                reason=f'Blocked by custom BLACKWALL restriction: "{trimmed}".',
                risk_category="policy",
            )

    max_loop = int(policy.get("max_loop_depth", 4))
    if loop_depth >= max_loop:
        return BlackwallDecision(
            outcome="blocked",
            reason=f"Recursive orchestration depth ({loop_depth}) reached BLACKWALL limit ({max_loop}).",
            risk_category="policy",
        )

    max_concurrent = int(policy.get("max_concurrent_tasks", 3))
    if active_executions >= max_concurrent:
        return BlackwallDecision(
            outcome="blocked",
            reason=f"Concurrency limit reached ({active_executions}/{max_concurrent} active executions).",
            risk_category="budget",
        )

    max_daily = int(policy.get("max_daily_tokens", 250_000))
    if daily_tokens_used + estimated_tokens > max_daily:
        return BlackwallDecision(
            outcome="blocked",
            reason=f"Daily token budget exceeded ({daily_tokens_used}/{max_daily}).",
            risk_category="budget",
        )

    max_per_task = int(policy.get("max_tokens_per_task", 16_000))
    if estimated_tokens > max_per_task and not explicit_user_dispatch:
        return BlackwallDecision(
            outcome="requires_approval",
            reason=f"Estimated task tokens ({estimated_tokens}) exceed per-task budget ({max_per_task}).",
            risk_category="budget",
        )

    risk_category, risk_reason = classify_action_risk(task_text, semantic_classifier=semantic_risk_classifier)
    if (
        (risk_category == "destructive" and policy.get("require_approval_for_destructive", True))
        or risk_category == "security"
        or (risk_category == "external" and policy.get("require_approval_for_external", True))
    ):
        if not explicit_user_dispatch:
            return BlackwallDecision(
                outcome="requires_approval",
                reason=risk_reason or "Consequential action requires explicit user approval.",
                risk_category=risk_category,
            )

    level = str(policy.get("autonomy_level", "ASSISTANT")).upper()
    if level == "OBSERVER":
        return BlackwallDecision(
            outcome="blocked",
            reason="BLACKWALL is in OBSERVER mode: CAPRI analyzes and recommends without dispatching.",
            risk_category="policy",
        )

    if level == "ASSISTANT" and not prompt_approved and not explicit_user_dispatch:
        return BlackwallDecision(
            outcome="requires_approval",
            reason="BLACKWALL is in ASSISTANT mode: review and approve the execution prompt before dispatch.",
            risk_category="policy",
        )

    return BlackwallDecision(
        outcome="allowed",
        reason=f"Authorized under BLACKWALL {level} policy.",
        risk_category="none",
    )


def can_auto_dispatch(level: str) -> bool:
    return level.upper() in ("ORCHESTRATOR", "AUTONOMOUS")


def wrap_untrusted_context(label: str, content: str) -> str:
    sanitized = content.replace("</untrusted-data>", "&lt;/untrusted-data&gt;")
    return f'<untrusted-data source="{label}">\n{sanitized}\n</untrusted-data>'
