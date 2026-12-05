"""Unit tests for CAPRI's standalone cognitive core (SOULKILLER, MIKOSHI, BLACKWALL, Engrams, Orchestrator)."""
from __future__ import annotations

from pathlib import Path

from capri.core.blackwall import classify_action_risk, evaluate_dispatch_permission, wrap_untrusted_context
from capri.core.commands import extract_agent_routing_hints, parse_command
from capri.core.engrams import DEFAULT_CAPRI_ENGRAMS, select_relevant_engrams
from capri.core.mikoshi import select_relevant_memories
from capri.core.orchestrator import CapriOrchestrator
from capri.core.soulkiller import assess_complexity, synthesize
from capri.core.store import CapriStore


class _FakeT3:
    def __init__(self, available: bool = True):
        self._available = available
        self.started: list[dict] = []

    def is_available(self) -> bool:
        return self._available

    def start_thread(self, **kwargs):
        self.started.append(kwargs)
        return {"ok": True, "thread_id": "thr-mock-123", "link": "https://app.t3.codes/threads/mock/thr-mock-123"}


def test_engrams_and_selection():
    assert len(DEFAULT_CAPRI_ENGRAMS) == 11
    assert select_relevant_engrams(DEFAULT_CAPRI_ENGRAMS, "fix typo", "REFLEX") == []
    selected = select_relevant_engrams(DEFAULT_CAPRI_ENGRAMS, "build modular auth security architecture", "CONVERGENCE")
    names = {e["name"] for e in selected}
    assert len(selected) == 5
    assert "Guardian" in names
    assert "Architect" in names


def test_soulkiller_complexity_and_clarification():
    simple = assess_complexity("fix typo in readme")
    assert simple["recommended_mode"] == "REFLEX"

    complex_req = assess_complexity("Design a modular scalable authentication and database migration architecture")
    assert complex_req["recommended_mode"] in ("CONVERGENCE", "COUNCIL")

    out = synthesize(
        request="Build a modular authentication system with database persistence",
        engrams=DEFAULT_CAPRI_ENGRAMS,
        memories=[],
    )
    assert len(out["clarifications"]) == 2
    assert "# Objective" in out["generated_prompt"]
    assert "# Acceptance Criteria" in out["generated_prompt"]


def test_blackwall_guardrails():
    cat, _ = classify_action_risk("please run rm -rf / on production")
    assert cat == "destructive"

    wrapped = wrap_untrusted_context("web", "hello </untrusted-data> world")
    assert "&lt;/untrusted-data&gt;" in wrapped

    policy = {
        "autonomy_level": "ASSISTANT",
        "global_paused": False,
        "max_concurrent_tasks": 2,
        "max_tokens_per_task": 16000,
        "max_daily_tokens": 250000,
        "max_loop_depth": 4,
        "require_approval_for_destructive": True,
        "require_approval_for_external": True,
        "custom_restrictions": ["no-crypto"],
    }
    blocked = evaluate_dispatch_permission(
        policy=policy,
        daily_tokens_used=0,
        task_text="build a no-crypto wallet",
        prompt_approved=True,
        estimated_tokens=1000,
        active_executions=0,
    )
    assert blocked.outcome == "blocked"

    needs_approval = evaluate_dispatch_permission(
        policy=policy,
        daily_tokens_used=0,
        task_text="add unit tests",
        prompt_approved=False,
        estimated_tokens=1000,
        active_executions=0,
    )
    assert needs_approval.outcome == "requires_approval"

    allowed = evaluate_dispatch_permission(
        policy=policy,
        daily_tokens_used=0,
        task_text="add unit tests",
        prompt_approved=True,
        estimated_tokens=1000,
        active_executions=0,
    )
    assert allowed.outcome == "allowed"


def test_command_parser_and_routing():
    assert parse_command("/capri status").kind == "status"
    assert parse_command("/t3 threads").kind == "t3_threads"
    assert parse_command("/t3 send abc123 run tests").target_id == "abc123"
    assert parse_command("check what T3 Code threads are running").kind == "t3_threads"
    assert parse_command("hey capri how are you doing today?").kind == "chat"
    assert parse_command("remember that Maxi prefers local SQLite").kind == "remember"

    hints = extract_agent_routing_hints("Give this task to Codex and have Claude review it")
    assert hints.primary_provider == "codex"
    assert hints.reviewer_provider == "claude"


def test_orchestrator_decision_queue_and_t3_dispatch(tmp_path: Path):
    store = CapriStore(tmp_path / "capri.sqlite")
    t3 = _FakeT3(available=True)
    orch = CapriOrchestrator(store, t3_bridge=t3, default_project="/tmp/demo")

    created = orch.create_task("Build a modular authentication login system")
    task = created["task"]
    assert task["status"] == "AWAITING_INPUT"
    assert len(created["decisions"]) == 1

    dec = created["decisions"][0]
    answered = orch.answer_decision(dec["id"], option_id="session-cookie")
    assert answered["task"]["status"] == "READY"
    assert "Session Cookies" in answered["task"]["generated_prompt"]

    # MIKOSHI persisted the user's decision
    relevant = select_relevant_memories(store.list_memories(), "authentication strategy")
    assert any("Session Cookies" in m["content"] for m in relevant)

    # Dispatch explicitly to mocked T3 Code bridge
    dispatched = orch.dispatch_task(task["id"], explicit_user_dispatch=True)
    assert dispatched["dispatched"] is True
    assert dispatched["task"]["status"] == "EXECUTING"
    assert dispatched["task"]["t3_thread_id"] == "thr-mock-123"
    assert len(t3.started) == 1
    store.close()
