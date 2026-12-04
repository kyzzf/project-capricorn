import * as Effect from "effect/Effect";
import * as SqlClient from "effect/sql/SqlClient";

export default Effect.gen(function* () {
  const sql = yield* SqlClient.SqlClient;

  yield* sql`
    CREATE TABLE IF NOT EXISTS capri_tasks (
      id TEXT PRIMARY KEY NOT NULL,
      project_id TEXT,
      status TEXT NOT NULL,
      priority TEXT NOT NULL,
      linked_thread_id TEXT,
      payload_json TEXT NOT NULL,
      created_at TEXT NOT NULL,
      updated_at TEXT NOT NULL
    )
  `;

  yield* sql`
    CREATE INDEX IF NOT EXISTS capri_tasks_status_idx
    ON capri_tasks(status, updated_at DESC)
  `;

  yield* sql`
    CREATE INDEX IF NOT EXISTS capri_tasks_thread_idx
    ON capri_tasks(linked_thread_id)
    WHERE linked_thread_id IS NOT NULL
  `;

  yield* sql`
    CREATE TABLE IF NOT EXISTS capri_decisions (
      id TEXT PRIMARY KEY NOT NULL,
      task_id TEXT,
      project_id TEXT,
      thread_id TEXT,
      status TEXT NOT NULL,
      payload_json TEXT NOT NULL,
      created_at TEXT NOT NULL,
      answered_at TEXT
    )
  `;

  yield* sql`
    CREATE INDEX IF NOT EXISTS capri_decisions_status_idx
    ON capri_decisions(status, created_at DESC)
  `;

  yield* sql`
    CREATE TABLE IF NOT EXISTS capri_memories (
      id TEXT PRIMARY KEY NOT NULL,
      tier TEXT NOT NULL,
      scope_id TEXT,
      memory_key TEXT NOT NULL,
      content TEXT NOT NULL,
      tags_json TEXT NOT NULL,
      confidence REAL NOT NULL,
      source TEXT NOT NULL,
      created_at TEXT NOT NULL,
      updated_at TEXT NOT NULL
    )
  `;

  yield* sql`
    CREATE INDEX IF NOT EXISTS capri_memories_tier_scope_idx
    ON capri_memories(tier, scope_id, updated_at DESC)
  `;

  yield* sql`
    CREATE TABLE IF NOT EXISTS capri_engrams (
      id TEXT PRIMARY KEY NOT NULL,
      payload_json TEXT NOT NULL,
      updated_at TEXT NOT NULL
    )
  `;

  yield* sql`
    CREATE TABLE IF NOT EXISTS capri_state (
      key TEXT PRIMARY KEY NOT NULL,
      value_json TEXT NOT NULL,
      updated_at TEXT NOT NULL
    )
  `;

  yield* sql`
    CREATE TABLE IF NOT EXISTS capri_audit_log (
      id TEXT PRIMARY KEY NOT NULL,
      timestamp TEXT NOT NULL,
      action TEXT NOT NULL,
      actor TEXT NOT NULL,
      task_id TEXT,
      outcome TEXT NOT NULL,
      reason TEXT NOT NULL
    )
  `;

  yield* sql`
    CREATE INDEX IF NOT EXISTS capri_audit_log_ts_idx
    ON capri_audit_log(timestamp DESC)
  `;
});
