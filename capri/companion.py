"""Unified CAPRI Companion Controller — connects voice, local brain, cognitive core, T3 Code bridge, and 3D avatar state."""
from __future__ import annotations

import threading
import time
from typing import Any

from capri import asr, llm, tts
from capri.config import resolve_path
from capri.core.commands import parse_command
from capri.core.mikoshi import format_memories_for_prompt, select_relevant_memories
from capri.core.orchestrator import CapriOrchestrator
from capri.core.store import CapriStore
from capri.t3_bridge import T3Bridge


class CapriCompanion:
    """Central runtime for standalone Project Capricorn (CAPRI)."""

    def __init__(self, cfg: dict[str, Any], *, db_path: str | None = None, t3_bridge: T3Bridge | None = None):
        self.cfg = cfg
        resolved_db = resolve_path(db_path or cfg.get("db_path", "data/capri.sqlite"))
        self.store = CapriStore(resolved_db)
        self.t3 = t3_bridge or T3Bridge(cfg)
        self.orchestrator = CapriOrchestrator(
            self.store,
            t3_bridge=self.t3,
            default_project=cfg.get("t3", {}).get("default_project", "."),
        )
        self._state_lock = threading.RLock()
        self._behavioral_state: str = "dormant"
        self._mood: str = "relaxed"
        self._subtitle: str = "CAPRI online. Click to enable audio, then talk or type."
        self._last_updated: float = time.time()
        self._speech_callback: Any = None

    def set_speech_callback(self, callback: Any) -> None:
        self._speech_callback = callback

    def set_avatar_state(self, behavioral_state: str, *, mood: str | None = None, subtitle: str | None = None) -> None:
        with self._state_lock:
            self._behavioral_state = behavioral_state
            if mood is not None:
                self._mood = mood
            if subtitle is not None:
                self._subtitle = subtitle
            self._last_updated = time.time()

    def diagnostics(self, *, eager_asr: bool = False) -> dict[str, Any]:
        avatar_path = resolve_path(self.cfg.get("vrm_model", "character_files/sample_avatar.vrm"))
        return {
            "avatar": {
                "ok": avatar_path.exists(),
                "path": str(avatar_path),
                "name": avatar_path.name,
            },
            "asr": asr.check(self.cfg, eager_load=eager_asr),
            "llm": llm.check(self.cfg),
            "tts": tts.check(self.cfg),
            "t3": self.t3.status(),
        }

    def snapshot(self) -> dict[str, Any]:
        with self._state_lock:
            avatar_state = {
                "behavioral_state": self._behavioral_state,
                "mood": self._mood,
                "subtitle": self._subtitle,
                "updated_at": self._last_updated,
            }
        return {
            "name": self.cfg.get("name", "CAPRI"),
            "user_name": self.cfg.get("user_name", "Maxi"),
            "avatar": avatar_state,
            "stage": self.cfg.get("viewer", {}).get("default_stage", "cyber"),
            "config_summary": {
                "llm_provider": self.cfg.get("llm_provider", "ollama"),
                "model": self.cfg.get("model", "qwen2.5:3b"),
                "asr": self.cfg.get("asr", "local"),
                "tts": self.cfg.get("tts", "kokoro"),
                "vrm_model": self.cfg.get("vrm_model", "character_files/sample_avatar.vrm"),
            },
            "policy": self.store.get_policy(),
            "telemetry": self.store.get_telemetry(),
            "tasks": self.store.list_tasks(limit=50),
            "decisions": self.store.list_decisions(),
            "memories": self.store.list_memories(limit=100),
            "engrams": self.store.list_engrams(),
            "audit": self.store.list_audit(limit=30),
            "messages": self.store.list_messages(limit=40),
            "t3_available": self.t3.is_available(),
        }

    def handle_input(self, raw_text: str, *, speak_reply: bool = True, source: str = "chat") -> dict[str, Any]:
        text = (raw_text or "").strip()
        if not text:
            return {"ok": False, "error": "Empty input"}

        self.store.append_message("user", text, mood="neutral", source=source)
        self.store.bump_telemetry(turns=1)
        self.set_avatar_state("thinking", mood="thinking", subtitle="Thinking...")

        parsed = parse_command(text)
        try:
            outcome = self._execute_parsed(parsed, text)
        except Exception as exc:
            self.set_avatar_state("error", mood="sad", subtitle=f"Error: {exc}")
            err_reply = f"Hit a snag: {exc}"
            self.store.append_message("assistant", err_reply, mood="sad", source="error")
            return {"ok": False, "reply": err_reply, "mood": "sad", "state": "error", "error": str(exc)}

        reply_text = outcome["reply"]
        mood = outcome.get("mood", "neutral")
        state = outcome.get("state", "completed")

        self.store.append_message("assistant", reply_text, mood=mood, source=outcome.get("source", parsed.kind))
        self.set_avatar_state(state, mood=mood, subtitle=reply_text)

        audio_meta: dict[str, Any] | None = None
        if speak_reply and reply_text:
            try:
                audio_meta = tts.speak(reply_text, self.cfg)
                if self._speech_callback is not None:
                    self._speech_callback(audio_meta["path"], mood, reply_text)
            except Exception as exc:
                audio_meta = {"ok": False, "error": str(exc)}

        return {
            "ok": True,
            "kind": parsed.kind,
            "reply": reply_text,
            "mood": mood,
            "state": state,
            "audio": {
                "ok": bool(audio_meta and audio_meta.get("ok")),
                "backend": audio_meta.get("backend") if audio_meta else None,
                "duration": audio_meta.get("duration") if audio_meta else None,
                "fallback_used": audio_meta.get("fallback_used") if audio_meta else False,
            } if audio_meta else None,
            "data": outcome.get("data"),
        }

    def handle_voice_wav(self, wav_bytes: bytes, *, speak_reply: bool = True) -> dict[str, Any]:
        self.set_avatar_state("listening", mood="thinking", subtitle="Transcribing your voice...")
        transcript = asr.transcribe(wav_bytes, self.cfg)
        if not transcript:
            self.set_avatar_state("dormant", mood="neutral", subtitle="Didn't catch that—try again.")
            return {"ok": False, "transcript": "", "error": "Heard nothing, try again."}
        result = self.handle_input(transcript, speak_reply=speak_reply, source="voice")
        result["transcript"] = transcript
        return result

    def _execute_parsed(self, parsed: Any, original_text: str) -> dict[str, Any]:
        kind = parsed.kind

        if kind == "status":
            policy = self.store.get_policy()
            tasks = self.store.list_tasks()
            pending_dec = self.store.list_decisions(status="pending")
            t3_on = "connected" if self.t3.is_available() else "offline"
            reply = (
                f"CAPRI systems nominal. Autonomy is {policy['autonomy_level']}"
                f"{' (PAUSED)' if policy['global_paused'] else ''}, "
                f"{len(tasks)} task(s) in queue, {len(pending_dec)} pending decision(s), "
                f"and T3 Code bridge is {t3_on}."
            )
            return {"reply": reply, "mood": "relaxed", "state": "completed"}

        if kind == "pause":
            self.store.update_policy({"global_paused": True})
            self.store.record_audit("blackwall.pause", "paused", "User paused CAPRI via BLACKWALL.")
            return {"reply": "BLACKWALL engaged. All autonomous dispatches are paused until you say resume.", "mood": "neutral", "state": "warning"}

        if kind == "resume":
            self.store.update_policy({"global_paused": False})
            self.store.record_audit("blackwall.resume", "active", "User resumed CAPRI.")
            return {"reply": "BLACKWALL cleared. CAPRI is active and ready to orchestrate.", "mood": "happy", "state": "completed"}

        if kind == "queue":
            tasks = self.store.list_tasks(limit=10)
            if not tasks:
                return {"reply": "Your task queue is completely clear right now.", "mood": "relaxed", "state": "completed", "data": []}
            lines = ", ".join(f"{t['title']} ({t['status']})" for t in tasks[:4])
            return {"reply": f"You have {len(tasks)} task(s): {lines}.", "mood": "neutral", "state": "completed", "data": tasks}

        if kind == "decisions":
            pending = self.store.list_decisions(status="pending")
            if not pending:
                return {"reply": "No decisions are blocking progress right now.", "mood": "happy", "state": "completed", "data": []}
            first = pending[0]
            return {
                "reply": f"{len(pending)} decision(s) waiting on you. First up: {first['question']} Open the Relic Console to pick an option.",
                "mood": "thinking",
                "state": "awaiting_input",
                "data": pending,
            }

        if kind == "engrams":
            engrams = self.store.list_engrams()
            enabled = [e["name"] for e in engrams if e.get("enabled", True)]
            return {"reply": f"SOULKILLER has {len(enabled)} of {len(engrams)} Engrams active: {', '.join(enabled[:6])}.", "mood": "relaxed", "state": "completed", "data": engrams}

        if kind == "remember":
            note = parsed.arg.strip()
            if not note:
                return {"reply": "Tell me what you want me to store in Mikoshi.", "mood": "thinking", "state": "awaiting_input"}
            saved = self.store.upsert_memory(tier="user", key=note[:40], content=note, tags=["user-note"], source="user")
            return {"reply": f"Stored in Mikoshi: {note}", "mood": "happy", "state": "completed", "data": saved}

        if kind == "memory":
            mems = self.store.list_memories(limit=50)
            relevant = select_relevant_memories(mems, parsed.arg or "", max_items=4) or mems[:4]
            summary = "; ".join(f"{m['key']}: {m['content'][:60]}" for m in relevant[:3])
            return {"reply": f"Mikoshi holds {len(mems)} memories. Highlights: {summary}.", "mood": "relaxed", "state": "completed", "data": relevant}

        if kind == "budget":
            policy = self.store.get_policy()
            tel = self.store.get_telemetry()
            return {
                "reply": f"Daily token usage is {tel['daily_tokens_used']} of {policy['max_daily_tokens']}, max {policy['max_concurrent_tasks']} concurrent tasks.",
                "mood": "neutral",
                "state": "completed",
            }

        if kind == "continue_ready":
            self.set_avatar_state("dispatching", mood="happy", subtitle="Dispatching ready tasks...")
            results = self.orchestrator.continue_ready_tasks()
            dispatched = sum(1 for r in results if r.get("dispatched"))
            return {
                "reply": f"Checked your queue and dispatched {dispatched} ready task(s) to T3 Code.",
                "mood": "happy" if dispatched else "neutral",
                "state": "executing" if dispatched else "completed",
                "data": results,
            }

        if kind in ("task", "plan", "review", "focus", "ask"):
            self.set_avatar_state("synthesizing", mood="thinking", subtitle="Running SOULKILLER synthesis...")
            objective = parsed.arg or original_text
            created = self.orchestrator.create_task(
                objective,
                ask_before_architecture=parsed.ask_before_architecture,
            )
            task = created["task"]
            decisions = created["decisions"]
            mode = task["synthesis"]["mode"]
            if decisions:
                reply = (
                    f"Synthesized in {mode} mode. Before I send this to T3 Code, I need one decision: "
                    f"{decisions[0]['question']}"
                )
                return {"reply": reply, "mood": "thinking", "state": "awaiting_input", "data": created}
            if task["status"] == "EXECUTING":
                reply = f"Synthesized in {mode} mode and launched T3 Code thread {task['t3_thread_id']} for {task['title']}."
                return {"reply": reply, "mood": "happy", "state": "executing", "data": created}
            if task["status"] == "BLOCKED":
                reply = f"BLACKWALL held {task['title']}: {task.get('last_error')}"
                return {"reply": reply, "mood": "angry", "state": "warning", "data": created}
            reply = (
                f"Task queued in {mode} mode: {task['title']}. "
                "Approve and dispatch it to T3 Code from the Queue tab, or say 'continue everything'."
            )
            return {"reply": reply, "mood": "happy", "state": "completed", "data": created}

        # ── External T3 Code Commands ───────────────────────
        if kind == "t3_status":
            st = self.t3.status()
            if st.get("ok"):
                return {"reply": f"T3 Code bridge is live via {st['binary']}.", "mood": "happy", "state": "completed", "data": st}
            return {"reply": f"T3 Code bridge isn't reachable right now: {st.get('summary')}", "mood": "sad", "state": "warning", "data": st}

        if kind == "t3_threads":
            res = self.t3.list_threads(project=parsed.arg or None, limit=8)
            if not res.get("ok"):
                return {"reply": f"Couldn't read T3 Code threads: {res.get('error')}", "mood": "sad", "state": "error", "data": res}
            threads = res.get("threads", [])
            if not threads:
                return {"reply": "No T3 Code threads found for this project yet.", "mood": "relaxed", "state": "completed", "data": res}
            running = [t for t in threads if t.get("status") in ("running", "starting", "queued")]
            top = "; ".join(f"{t['title']} ({t['status']})" for t in threads[:3])
            reply = f"Found {res['count']} T3 Code threads ({len(running)} active). Latest: {top}."
            return {"reply": reply, "mood": "happy", "state": "completed", "data": res}

        if kind == "t3_show":
            res = self.t3.show_thread(parsed.target_id, messages=5)
            if not res.get("ok"):
                return {"reply": f"Couldn't inspect thread: {res.get('error')}", "mood": "sad", "state": "error", "data": res}
            return {"reply": f"Loaded T3 Code thread {parsed.target_id}. Check the T3 Code tab for full messages.", "mood": "relaxed", "state": "completed", "data": res}

        if kind == "t3_start":
            if not parsed.arg:
                return {"reply": "Tell me what message you want to send to the new T3 Code thread.", "mood": "thinking", "state": "awaiting_input"}
            self.set_avatar_state("dispatching", mood="happy", subtitle="Launching T3 Code thread...")
            res = self.t3.start_thread(message=parsed.arg, title=f"[CAPRI] {parsed.arg[:48]}")
            if not res.get("ok"):
                return {"reply": f"Couldn't start T3 Code thread: {res.get('error')}", "mood": "sad", "state": "error", "data": res}
            return {"reply": f"Launched T3 Code thread {res.get('thread_id')}.", "mood": "happy", "state": "executing", "data": res}

        if kind == "t3_send":
            res = self.t3.send_message(parsed.target_id, parsed.arg)
            if not res.get("ok"):
                return {"reply": f"Couldn't message thread: {res.get('error')}", "mood": "sad", "state": "error", "data": res}
            return {"reply": f"Sent your message to T3 Code thread {parsed.target_id}.", "mood": "happy", "state": "executing", "data": res}

        if kind == "t3_workflows":
            res = self.t3.list_workflows()
            if not res.get("ok"):
                return {"reply": f"Couldn't list T3 workflows: {res.get('error')}", "mood": "sad", "state": "error", "data": res}
            return {"reply": f"T3 Code has {res.get('count', 0)} workflow run(s).", "mood": "relaxed", "state": "completed", "data": res}

        # ── Default: Conversational Local Anime Companion ───
        memories = select_relevant_memories(self.store.list_memories(), original_text, max_items=5)
        mem_ctx = format_memories_for_prompt(memories)
        history = [
            {"role": m["role"], "content": m["content"]}
            for m in self.store.list_messages(limit=int(self.cfg.get("history_limit", 24)))[:-1]
        ]
        t3_note = "available via `t3` CLI" if self.t3.is_available() else "offline"
        res = llm.generate_reply(
            user_text=original_text,
            cfg=self.cfg,
            history=history,
            memory_context=mem_ctx,
            t3_summary=t3_note,
            t3_bridge=self.t3,
        )
        return {
            "reply": res["text"],
            "mood": res["mood"],
            "state": "completed",
            "source": res["provider"],
            "data": res,
        }
