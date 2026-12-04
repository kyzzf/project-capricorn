import type { CapriMemoryEntry, CapriMemoryTier, CapriUpsertMemoryInput } from "@t3tools/contracts";
import * as DateTime from "effect/DateTime";
import * as Effect from "effect/Effect";
import * as SqlClient from "effect/sql/SqlClient";
import { randomUuidV4 } from "@t3tools/provider-core/server/randomUuid";

interface MemoryRow {
  readonly id: string;
  readonly tier: string;
  readonly scope_id: string | null;
  readonly memory_key: string;
  readonly content: string;
  readonly tags_json: string;
  readonly confidence: number;
  readonly source: string;
  readonly created_at: string;
  readonly updated_at: string;
}

const DEFAULT_IDENTITY_MEMORIES: ReadonlyArray<{
  readonly id: string;
  readonly key: string;
  readonly content: string;
  readonly tags: ReadonlyArray<string>;
}> = [
  {
    id: "capri-identity-core",
    key: "construct-identity",
    content:
      "Project Capricorn (CAPRI) is a unified cognitive orchestration construct residing inside T3 Code (the Relic). Engrams are internal reasoning perspectives; coding agents are execution units.",
    tags: ["identity", "core", "relic"],
  },
  {
    id: "capri-identity-efficiency",
    key: "token-efficiency-principle",
    content:
      "Select the cheapest adequate reasoning mode (REFLEX -> SYNTHESIS -> CONVERGENCE -> COUNCIL). Use deterministic logic and application events instead of polling LLMs.",
    tags: ["identity", "efficiency", "soulkiller"],
  },
  {
    id: "capri-identity-blackwall",
    key: "blackwall-safety-principle",
    content:
      "Always respect BLACKWALL autonomy levels, token/concurrency budgets, and require explicit authorization for destructive, security-sensitive, or external actions.",
    tags: ["identity", "security", "blackwall"],
  },
];

function serializeTags(tags: ReadonlyArray<string>): string {
  return JSON.stringify(tags);
}

function rowToMemory(row: MemoryRow): CapriMemoryEntry {
  let tags: string[] = [];
  try {
    const parsed: unknown = JSON.parse(row.tags_json);
    if (Array.isArray(parsed)) {
      tags = parsed.filter((item): item is string => typeof item === "string");
    }
  } catch {
    tags = [];
  }
  return {
    id: row.id,
    tier: row.tier as CapriMemoryTier,
    scopeId: row.scope_id,
    key: row.memory_key,
    content: row.content,
    tags,
    confidence: row.confidence,
    source: row.source as CapriMemoryEntry["source"],
    createdAt: row.created_at,
    updatedAt: row.updated_at,
  };
}

export const seedIdentityMemories = Effect.fn("Mikoshi.seedIdentityMemories")(function* () {
  const sql = yield* SqlClient.SqlClient;
  const now = DateTime.formatIso(yield* DateTime.now);
  for (const seed of DEFAULT_IDENTITY_MEMORIES) {
    yield* sql`
      INSERT OR IGNORE INTO capri_memories (
        id, tier, scope_id, memory_key, content, tags_json, confidence, source, created_at, updated_at
      ) VALUES (
        ${seed.id},
        ${"identity"},
        ${null},
        ${seed.key},
        ${seed.content},
        ${serializeTags(seed.tags)},
        ${1.0},
        ${"system"},
        ${now},
        ${now}
      )
    `;
  }
});

export const listMemories = Effect.fn("Mikoshi.listMemories")(function* (limit = 200) {
  const sql = yield* SqlClient.SqlClient;
  const rows = yield* sql<MemoryRow>`
    SELECT id, tier, scope_id, memory_key, content, tags_json, confidence, source, created_at, updated_at
    FROM capri_memories
    ORDER BY updated_at DESC
    LIMIT ${limit}
  `;
  return rows.map(rowToMemory);
});

export const upsertMemory = Effect.fn("Mikoshi.upsertMemory")(function* (
  input: CapriUpsertMemoryInput,
  source: CapriMemoryEntry["source"] = "user",
) {
  const sql = yield* SqlClient.SqlClient;
  const now = DateTime.formatIso(yield* DateTime.now);
  const generatedId = yield* randomUuidV4;
  const id = input.id?.trim() || `mem:${generatedId}`;
  const tags = input.tags ?? [];
  const confidence = input.confidence ?? 0.9;
  const scopeId = input.scopeId ?? null;

  yield* sql`
    INSERT INTO capri_memories (
      id, tier, scope_id, memory_key, content, tags_json, confidence, source, created_at, updated_at
    ) VALUES (
      ${id},
      ${input.tier},
      ${scopeId},
      ${input.key.trim()},
      ${input.content.trim()},
      ${serializeTags(tags)},
      ${confidence},
      ${source},
      ${now},
      ${now}
    )
    ON CONFLICT(id) DO UPDATE SET
      tier = excluded.tier,
      scope_id = excluded.scope_id,
      memory_key = excluded.memory_key,
      content = excluded.content,
      tags_json = excluded.tags_json,
      confidence = excluded.confidence,
      updated_at = excluded.updated_at
  `;

  return id;
});

export const deleteMemory = Effect.fn("Mikoshi.deleteMemory")(function* (memoryId: string) {
  const sql = yield* SqlClient.SqlClient;
  yield* sql`DELETE FROM capri_memories WHERE id = ${memoryId}`;
});

/** Selective, token-bounded memory retrieval without dumping full history. */
export function selectRelevantMemories(
  allMemories: ReadonlyArray<CapriMemoryEntry>,
  query: string,
  projectId: string | null,
  maxItems = 6,
): ReadonlyArray<CapriMemoryEntry> {
  const tokens = query
    .toLowerCase()
    .split(/[^a-z0-9]+/)
    .filter((token) => token.length >= 3);

  const scored = allMemories
    .filter((entry) => entry.tier !== "identity")
    .map((entry) => {
      let score = entry.confidence * 5;
      if (projectId && entry.scopeId === projectId) score += 25;
      if (entry.tier === "user" || entry.tier === "procedural") score += 8;
      const haystack = `${entry.key} ${entry.content} ${entry.tags.join(" ")}`.toLowerCase();
      for (const token of tokens) {
        if (haystack.includes(token)) score += 12;
      }
      return { entry, score };
    })
    .filter((item) => item.score >= 12);

  scored.sort((a, b) => b.score - a.score);
  return scored.slice(0, maxItems).map((item) => item.entry);
}
