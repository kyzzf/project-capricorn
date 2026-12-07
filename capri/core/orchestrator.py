"""ORCHESTRATOR — 12-state CAPRI task queue, Decision Queue, and external T3 Code dispatch."""
from __future__ import annotations

import uuid
from typing import Any

from capri.core.blackwall import can_auto_dispatch, evaluate_dispatch_permission
from capri.core.commands import extract_agent_routing_hints
from capri.core.mikoshi import select_relevant_memories
from capri.core.soulkiller import synthesize
from capri.core.store import CapriStore, utc_now_iso

TASK_STATES = (
    "INBOX", "ANALYZING", "AWAITING_INPUT", "PLANNING", "QUEUED", "READY",
    "EXECUTING", "VERIFYING", "BLOCKED", "COMPLETED", "FAILED", "CANCELLED",
)


class CapriOrchestrator:
    """Manages CAPRI's cognitive task lifecycle and dispatches authorized work to T3 Code."""

    def __init__(
        self,
        store: CapriStore,
        t3_bridge: Any | None = None,
        default_project: str | None = None,
        engrams_provider: Any | None = None,
        kev_risk_classifier: Any | None = None,
        kev_soulkiller_triager: Any | None = None,
    ):
        self.store = store
        self.t3 = t3_bridge
        self.default_project = default_project or "."
        self._engrams_provider = engrams_provider
        self._kev_risk_classifier = kev_risk_classifier
        self._kev_soulkiller_triager = kev_soulkiller_triager

    def _get_engrams(self) -> list[dict[str, Any]]:
        if callable(self._engrams_provider):
            loaded = self._engrams_provider()
            if loaded:
                return loaded
        return self.store.list_engrams()

    def create_task(
        self,
        objective: str,
        *,
        project_path: str | None = None,
        ask_before_architecture: bool = False,
        force_mode: str | None = None,
    ) -> dict[str, Any]:
        target_project = project_path or self.default_project
        all_memories = self.store.list_memories()
        relevant = select_relevant_memories(all_memories, objective, scope_id=target_project)
        engrams = self._get_engrams()
        routing = extract_agent_routing_hints(objective)

        kev_triage = None
        if callable(self._kev_soulkiller_triager):
            try:
                kev_triage = self._kev_soulkiller_triager(objective, relevant, engrams)
            except Exception:
                kev_triage = None

        result = synthesize(
            request=objective,
            engrams=engrams,
            memories=relevant,
            project_path=target_project,
            force_mode=force_mode,
            ask_before_architecture=ask_before_architecture,
            kev_triage=kev_triage,
            semantic_risk_classifier=self._kev_risk_classifier,
        )

        task_id = f"task:{uuid.uuid4().hex[:10]}"
        has_clarifications = bool(result["clarifications"])
        has_objection = bool(result["synthesis"].get("overriding_objection"))

        if has_clarifications:
            status = "AWAITING_INPUT"
        elif has_objection:
            status = "BLOCKED"
        else:
            status = "READY"

        task = {
            "id": task_id,
            "title": result["title"],
            "objective": result["objective"],
            "status": status,
            "project_path": target_project,
            "t3_thread_id": None,
            "t3_thread_link": None,
            "primary_provider": routing.primary_provider,
            "reviewer_provider": routing.reviewer_provider,
            "prompt_approved": False,
            "generated_prompt": result["generated_prompt"],
            "synthesis": result["synthesis"],
            "acceptance_criteria": result["acceptance_criteria"],
            "dependencies": [],
            "estimated_tokens": result["estimated_execution_tokens"],
            "last_error": result["synthesis"].get("overriding_objection"),
        }
        self.store.save_task(task)
        self.store.bump_telemetry(tokens=int(result["synthesis"].get("estimated_tokens", 0)))

        created_decisions: list[dict[str, Any]] = []
        for draft in result["clarifications"]:
            dec = {
                "id": f"dec:{uuid.uuid4().hex[:10]}",
                "task_id": task_id,
                "question": draft["question"],
                "context": draft["context"],
                "options": draft["options"],
                "status": "pending",
            }
            self.store.save_decision(dec)
            created_decisions.append(dec)

        self.store.record_audit(
            "task.created",
            status.lower(),
            f"Created task {task_id}: {task['title']} ({result['synthesis']['mode']})",
            {"task_id": task_id, "clarifications": len(created_decisions)},
        )

        # Auto-dispatch only if BLACKWALL allows AND no clarifications/objections exist
        policy = self.store.get_policy()
        if status == "READY" and can_auto_dispatch(policy["autonomy_level"]):
            dispatched = self.dispatch_task(task_id, explicit_user_dispatch=False)
            task = dispatched["task"]

        return {"task": task, "decisions": created_decisions}

    def answer_decision(self, decision_id: str, option_id: str | None = None, custom_answer: str | None = None) -> dict[str, Any]:
        dec = self.store.get_decision(decision_id)
        if not dec:
            raise ValueError(f"Decision not found: {decision_id}")

        chosen_label = (custom_answer or "").strip()
        if option_id:
            match = next((o for o in dec["options"] if o["id"] == option_id), None)
            if match:
                chosen_label = match["label"]
        if not chosen_label:
            raise ValueError("An option_id or custom_answer is required.")

        dec["status"] = "resolved"
        dec["chosen_option_id"] = option_id
        dec["chosen_answer"] = chosen_label
        dec["resolved_at"] = utc_now_iso()
        self.store.save_decision(dec)

        # Persist user preference in MIKOSHI
        self.store.upsert_memory(
            tier="project",
            key=f"decision:{dec['question'][:48]}",
            content=f"{dec['question']} -> {chosen_label}",
            tags=["decision", "architecture"],
            source="decision",
        )

        task = self.store.get_task(dec["task_id"])
        if task:
            pending_for_task = [d for d in self.store.list_decisions(status="pending") if d["task_id"] == task["id"]]
            resolved_for_task = [
                {"question": d["question"], "answer": d["chosen_answer"] or ""}
                for d in self.store.list_decisions(status="resolved")
                if d["task_id"] == task["id"]
            ]
            if not pending_for_task:
                resynth = synthesize(
                    request=task["objective"],
                    engrams=self._get_engrams(),
                    memories=select_relevant_memories(self.store.list_memories(), task["objective"], task.get("project_path")),
                    project_path=task.get("project_path"),
                    user_decisions=resolved_for_task,
                )
                task["generated_prompt"] = resynth["generated_prompt"]
                task["synthesis"] = resynth["synthesis"]
                task["status"] = "READY"
                self.store.save_task(task)
                self.store.record_audit("decision.resolved", "ready", f"Resolved {decision_id}; task {task['id']} is READY.")

        return {"decision": dec, "task": task}

    def dispatch_task(self, task_id: str, *, explicit_user_dispatch: bool = True) -> dict[str, Any]:
        task = self.store.get_task(task_id)
        if not task:
            raise ValueError(f"Task not found: {task_id}")

        policy = self.store.get_policy()
        telemetry = self.store.get_telemetry()
        active_count = sum(1 for t in self.store.list_tasks() if t["status"] in ("EXECUTING", "VERIFYING"))

        verdict = evaluate_dispatch_permission(
            policy=policy,
            daily_tokens_used=int(telemetry.get("daily_tokens_used", 0)),
            task_text=f"{task['objective']}\n{task['generated_prompt']}",
            prompt_approved=bool(task.get("prompt_approved")),
            estimated_tokens=int(task.get("estimated_tokens", 2000)),
            active_executions=active_count,
            explicit_user_dispatch=explicit_user_dispatch,
            semantic_risk_classifier=self._kev_risk_classifier,
        )

        if verdict.outcome != "allowed":
            task["status"] = "BLOCKED" if verdict.outcome == "blocked" else "AWAITING_INPUT"
            task["last_error"] = verdict.reason
            self.store.save_task(task)
            self.store.record_audit("task.dispatch", verdict.outcome, verdict.reason, {"task_id": task_id})
            return {"dispatched": False, "verdict": verdict.__dict__, "task": task}

        if explicit_user_dispatch:
            task["prompt_approved"] = True

        if not self.t3 or not self.t3.is_available():
            task["status"] = "QUEUED"
            task["last_error"] = "T3 Code CLI (`t3`) is not available on this machine yet."
            self.store.save_task(task)
            self.store.record_audit("task.dispatch", "queued", task["last_error"], {"task_id": task_id})
            return {"dispatched": False, "verdict": verdict.__dict__, "task": task, "error": task["last_error"]}

        result = self.t3.start_thread(
            project=task.get("project_path") or self.default_project,
            message=task["generated_prompt"],
            title=f"[CAPRI] {task['title']}",
            provider=task.get("primary_provider"),
        )

        if not result.get("ok"):
            task["status"] = "FAILED"
            task["last_error"] = result.get("error", "Failed to start T3 Code thread")
            self.store.save_task(task)
            self.store.record_audit("task.dispatch", "failed", task["last_error"], {"task_id": task_id})
            return {"dispatched": False, "verdict": verdict.__dict__, "task": task, "error": task["last_error"]}

        task["status"] = "EXECUTING"
        task["t3_thread_id"] = result.get("thread_id")
        task["t3_thread_link"] = result.get("link")
        task["last_error"] = None
        self.store.save_task(task)
        self.store.bump_telemetry(tokens=int(task.get("estimated_tokens", 0)), dispatched=1)
        self.store.record_audit(
            "task.dispatch",
            "executing",
            f"Dispatched {task_id} to T3 Code thread {task['t3_thread_id']}",
            {"task_id": task_id, "t3_thread_id": task["t3_thread_id"]},
        )
        return {"dispatched": True, "verdict": verdict.__dict__, "task": task, "t3": result}

    def continue_ready_tasks(self) -> list[dict[str, Any]]:
        results = []
        for task in self.store.list_tasks():
            if task["status"] in ("READY", "QUEUED"):
                results.append(self.dispatch_task(task["id"], explicit_user_dispatch=True))
        return results
