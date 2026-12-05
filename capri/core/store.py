"""Self-contained SQLite persistence for CAPRI (MIKOSHI, Tasks, Decisions, Engrams, BLACKWALL, Chat)."""
from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from capri.core.blackwall import DEFAULT_BLACKWALL_POLICY
from capri.core.engrams import DEFAULT_CAPRI_ENGRAMS

DEFAULT_IDENTITY_MEMORIES = [
    {
        "id": "capri-identity-core",
        "key": "construct-identity",
        "content": (
            "Project Capricorn (CAPRI) is a standalone on-screen anime AI companion and "
            "persistent cognitive construct running locally on the user's PC, with an external "
            "bridge to T3 Code."
        ),
        "tags": ["identity", "core", "companion"],
    },
    {
        "id": "capri-identity-efficiency",
        "key": "local-free-efficiency",
        "content": (
            "Prefer 100% local, free inference (Faster-Whisper, Ollama, Kokoro/System TTS) and "
            "the cheapest adequate SOULKILLER mode (REFLEX -> SYNTHESIS -> CONVERGENCE -> COUNCIL)."
        ),
        "tags": ["identity", "efficiency", "soulkiller"],
    },
    {
        "id": "capri-identity-blackwall",
        "key": "blackwall-safety-principle",
        "content": (
            "Always respect BLACKWALL autonomy levels, token/concurrency budgets, and require "
            "explicit authorization for destructive, security-sensitive, or external actions."
        ),
        "tags": ["identity", "security", "blackwall"],
    },
]


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class CapriStore:
    """Thread-safe SQLite store for all standalone CAPRI state."""

    def __init__(self, db_path: Path | str):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._init_schema()
            self._seed_defaults()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _init_schema(self) -> None:
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS capri_memories (
                id TEXT PRIMARY KEY,
                tier TEXT NOT NULL,
                scope_id TEXT,
                memory_key TEXT NOT NULL,
                content TEXT NOT NULL,
                tags_json TEXT NOT NULL DEFAULT '[]',
                confidence REAL NOT NULL DEFAULT 0.9,
                source TEXT NOT NULL DEFAULT 'user',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS capri_tasks (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                objective TEXT NOT NULL,
                status TEXT NOT NULL,
                project_path TEXT,
                t3_thread_id TEXT,
                t3_thread_link TEXT,
                primary_provider TEXT,
                reviewer_provider TEXT,
                prompt_approved INTEGER NOT NULL DEFAULT 0,
                generated_prompt TEXT NOT NULL,
                synthesis_json TEXT NOT NULL,
                acceptance_json TEXT NOT NULL DEFAULT '[]',
                dependencies_json TEXT NOT NULL DEFAULT '[]',
                estimated_tokens INTEGER NOT NULL DEFAULT 0,
                last_error TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS capri_decisions (
                id TEXT PRIMARY KEY,
                task_id TEXT NOT NULL,
                question TEXT NOT NULL,
                context TEXT NOT NULL,
                options_json TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                chosen_option_id TEXT,
                chosen_answer TEXT,
                created_at TEXT NOT NULL,
                resolved_at TEXT
            );

            CREATE TABLE IF NOT EXISTS capri_engrams (
                id TEXT PRIMARY KEY,
                payload_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS capri_kv (
                key TEXT PRIMARY KEY,
                value_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS capri_audit (
                id TEXT PRIMARY KEY,
                event_type TEXT NOT NULL,
                outcome TEXT NOT NULL,
                summary TEXT NOT NULL,
                details_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS capri_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                mood TEXT NOT NULL DEFAULT 'neutral',
                source TEXT NOT NULL DEFAULT 'chat',
                created_at TEXT NOT NULL
            );
            """
        )
        self._conn.commit()

    def _seed_defaults(self) -> None:
        now = utc_now_iso()
        for mem in DEFAULT_IDENTITY_MEMORIES:
            self._conn.execute(
                """
                INSERT OR IGNORE INTO capri_memories
                (id, tier, scope_id, memory_key, content, tags_json, confidence, source, created_at, updated_at)
                VALUES (?, 'identity', NULL, ?, ?, ?, 1.0, 'system', ?, ?)
                """,
                (mem["id"], mem["key"], mem["content"], json.dumps(mem["tags"]), now, now),
            )

        for engram in DEFAULT_CAPRI_ENGRAMS:
            self._conn.execute(
                """
                INSERT OR IGNORE INTO capri_engrams (id, payload_json, updated_at)
                VALUES (?, ?, ?)
                """,
                (engram["id"], json.dumps(engram), now),
            )

        self._conn.execute(
            "INSERT OR IGNORE INTO capri_kv (key, value_json, updated_at) VALUES ('blackwall_policy', ?, ?)",
            (json.dumps(DEFAULT_BLACKWALL_POLICY), now),
        )
        self._conn.execute(
            "INSERT OR IGNORE INTO capri_kv (key, value_json, updated_at) VALUES ('telemetry', ?, ?)",
            (json.dumps({"daily_tokens_used": 0, "total_turns": 0, "tasks_dispatched": 0}), now),
        )
        self._conn.commit()

    # ── Memories (MIKOSHI) ──────────────────────────────────
    def list_memories(self, limit: int = 200) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM capri_memories ORDER BY updated_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [self._row_to_memory(r) for r in rows]

    def upsert_memory(
        self,
        *,
        tier: str,
        key: str,
        content: str,
        tags: list[str] | None = None,
        scope_id: str | None = None,
        confidence: float = 0.9,
        source: str = "user",
        memory_id: str | None = None,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        mid = (memory_id or "").strip() or f"mem:{uuid.uuid4().hex[:12]}"
        tags_list = tags or []
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO capri_memories
                (id, tier, scope_id, memory_key, content, tags_json, confidence, source, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                  tier = excluded.tier,
                  scope_id = excluded.scope_id,
                  memory_key = excluded.memory_key,
                  content = excluded.content,
                  tags_json = excluded.tags_json,
                  confidence = excluded.confidence,
                  updated_at = excluded.updated_at
                """,
                (mid, tier, scope_id, key.strip(), content.strip(), json.dumps(tags_list), confidence, source, now, now),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM capri_memories WHERE id = ?", (mid,)).fetchone()
        return self._row_to_memory(row)

    def delete_memory(self, memory_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM capri_memories WHERE id = ?", (memory_id,))
            self._conn.commit()
            return cur.rowcount > 0

    @staticmethod
    def _row_to_memory(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "tier": row["tier"],
            "scope_id": row["scope_id"],
            "key": row["memory_key"],
            "content": row["content"],
            "tags": json.loads(row["tags_json"] or "[]"),
            "confidence": float(row["confidence"]),
            "source": row["source"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    # ── Engrams ─────────────────────────────────────────────
    def list_engrams(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT payload_json FROM capri_engrams ORDER BY id ASC").fetchall()
        engrams = [json.loads(r["payload_json"]) for r in rows]
        engrams.sort(key=lambda e: float(e.get("importance", 0.5)), reverse=True)
        return engrams

    def set_engram_enabled(self, engram_id: str, enabled: bool) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT payload_json FROM capri_engrams WHERE id = ?", (engram_id,)).fetchone()
            if not row:
                return None
            payload = json.loads(row["payload_json"])
            payload["enabled"] = bool(enabled)
            self._conn.execute(
                "UPDATE capri_engrams SET payload_json = ?, updated_at = ? WHERE id = ?",
                (json.dumps(payload), utc_now_iso(), engram_id),
            )
            self._conn.commit()
        return payload

    # ── Policy & Telemetry ──────────────────────────────────
    def get_policy(self) -> dict[str, Any]:
        with self._lock:
            row = self._conn.execute("SELECT value_json FROM capri_kv WHERE key = 'blackwall_policy'").fetchone()
        merged = dict(DEFAULT_BLACKWALL_POLICY)
        if row:
            merged.update(json.loads(row["value_json"]))
        return merged

    def update_policy(self, updates: dict[str, Any]) -> dict[str, Any]:
        policy = self.get_policy()
        for key, value in updates.items():
            if key in DEFAULT_BLACKWALL_POLICY:
                policy[key] = value
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO capri_kv (key, value_json, updated_at) VALUES ('blackwall_policy', ?, ?)",
                (json.dumps(policy), utc_now_iso()),
            )
            self._conn.commit()
        return policy

    def get_telemetry(self) -> dict[str, Any]:
        with self._lock:
            row = self._conn.execute("SELECT value_json FROM capri_kv WHERE key = 'telemetry'").fetchone()
        return json.loads(row["value_json"]) if row else {"daily_tokens_used": 0, "total_turns": 0, "tasks_dispatched": 0}

    def bump_telemetry(self, *, tokens: int = 0, turns: int = 0, dispatched: int = 0) -> dict[str, Any]:
        tel = self.get_telemetry()
        tel["daily_tokens_used"] = int(tel.get("daily_tokens_used", 0)) + tokens
        tel["total_turns"] = int(tel.get("total_turns", 0)) + turns
        tel["tasks_dispatched"] = int(tel.get("tasks_dispatched", 0)) + dispatched
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO capri_kv (key, value_json, updated_at) VALUES ('telemetry', ?, ?)",
                (json.dumps(tel), utc_now_iso()),
            )
            self._conn.commit()
        return tel

    # ── Tasks & Decisions ───────────────────────────────────
    def save_task(self, task: dict[str, Any]) -> dict[str, Any]:
        now = utc_now_iso()
        task.setdefault("created_at", now)
        task["updated_at"] = now
        with self._lock:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO capri_tasks (
                    id, title, objective, status, project_path, t3_thread_id, t3_thread_link,
                    primary_provider, reviewer_provider, prompt_approved, generated_prompt,
                    synthesis_json, acceptance_json, dependencies_json, estimated_tokens,
                    last_error, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    task["id"],
                    task["title"],
                    task["objective"],
                    task["status"],
                    task.get("project_path"),
                    task.get("t3_thread_id"),
                    task.get("t3_thread_link"),
                    task.get("primary_provider"),
                    task.get("reviewer_provider"),
                    1 if task.get("prompt_approved") else 0,
                    task["generated_prompt"],
                    json.dumps(task["synthesis"]),
                    json.dumps(task.get("acceptance_criteria", [])),
                    json.dumps(task.get("dependencies", [])),
                    int(task.get("estimated_tokens", 0)),
                    task.get("last_error"),
                    task["created_at"],
                    task["updated_at"],
                ),
            )
            self._conn.commit()
        return task

    def list_tasks(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM capri_tasks ORDER BY updated_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [self._row_to_task(r) for r in rows]

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM capri_tasks WHERE id = ?", (task_id,)).fetchone()
        return self._row_to_task(row) if row else None

    @staticmethod
    def _row_to_task(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "title": row["title"],
            "objective": row["objective"],
            "status": row["status"],
            "project_path": row["project_path"],
            "t3_thread_id": row["t3_thread_id"],
            "t3_thread_link": row["t3_thread_link"],
            "primary_provider": row["primary_provider"],
            "reviewer_provider": row["reviewer_provider"],
            "prompt_approved": bool(row["prompt_approved"]),
            "generated_prompt": row["generated_prompt"],
            "synthesis": json.loads(row["synthesis_json"]),
            "acceptance_criteria": json.loads(row["acceptance_json"] or "[]"),
            "dependencies": json.loads(row["dependencies_json"] or "[]"),
            "estimated_tokens": int(row["estimated_tokens"]),
            "last_error": row["last_error"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def save_decision(self, decision: dict[str, Any]) -> dict[str, Any]:
        now = utc_now_iso()
        decision.setdefault("created_at", now)
        with self._lock:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO capri_decisions
                (id, task_id, question, context, options_json, status, chosen_option_id, chosen_answer, created_at, resolved_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    decision["id"],
                    decision["task_id"],
                    decision["question"],
                    decision["context"],
                    json.dumps(decision["options"]),
                    decision["status"],
                    decision.get("chosen_option_id"),
                    decision.get("chosen_answer"),
                    decision["created_at"],
                    decision.get("resolved_at"),
                ),
            )
            self._conn.commit()
        return decision

    def list_decisions(self, status: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            if status:
                rows = self._conn.execute(
                    "SELECT * FROM capri_decisions WHERE status = ? ORDER BY created_at DESC", (status,)
                ).fetchall()
            else:
                rows = self._conn.execute("SELECT * FROM capri_decisions ORDER BY created_at DESC").fetchall()
        return [self._row_to_decision(r) for r in rows]

    def get_decision(self, decision_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM capri_decisions WHERE id = ?", (decision_id,)).fetchone()
        return self._row_to_decision(row) if row else None

    @staticmethod
    def _row_to_decision(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "task_id": row["task_id"],
            "question": row["question"],
            "context": row["context"],
            "options": json.loads(row["options_json"] or "[]"),
            "status": row["status"],
            "chosen_option_id": row["chosen_option_id"],
            "chosen_answer": row["chosen_answer"],
            "created_at": row["created_at"],
            "resolved_at": row["resolved_at"],
        }

    # ── Audit Log ───────────────────────────────────────────
    def record_audit(self, event_type: str, outcome: str, summary: str, details: dict[str, Any] | None = None) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO capri_audit (id, event_type, outcome, summary, details_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (f"aud:{uuid.uuid4().hex[:10]}", event_type, outcome, summary, json.dumps(details or {}), utc_now_iso()),
            )
            self._conn.commit()

    def list_audit(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM capri_audit ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [
            {
                "id": r["id"],
                "event_type": r["event_type"],
                "outcome": r["outcome"],
                "summary": r["summary"],
                "details": json.loads(r["details_json"] or "{}"),
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    # ── Conversation History ────────────────────────────────
    def append_message(self, role: str, content: str, mood: str = "neutral", source: str = "chat") -> dict[str, Any]:
        now = utc_now_iso()
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO capri_messages (role, content, mood, source, created_at) VALUES (?, ?, ?, ?, ?)",
                (role, content, mood, source, now),
            )
            self._conn.commit()
            msg_id = cur.lastrowid
        return {"id": msg_id, "role": role, "content": content, "mood": mood, "source": source, "created_at": now}

    def list_messages(self, limit: int = 40) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM capri_messages ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        items = [
            {
                "id": r["id"],
                "role": r["role"],
                "content": r["content"],
                "mood": r["mood"],
                "source": r["source"],
                "created_at": r["created_at"],
            }
            for r in rows
        ]
        items.reverse()
        return items

    def clear_messages(self) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM capri_messages")
            self._conn.commit()
