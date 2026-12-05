"""MIKOSHI — Six-tier persistent memory with selective, token-bounded retrieval."""
from __future__ import annotations

import re
from typing import Any

MEMORY_TIERS = ("identity", "user", "project", "episodic", "procedural", "working")


def select_relevant_memories(
    all_memories: list[dict[str, Any]],
    query: str,
    scope_id: str | None = None,
    max_items: int = 6,
) -> list[dict[str, Any]]:
    tokens = [tok for tok in re.split(r"[^a-z0-9]+", query.lower()) if len(tok) >= 3]
    scored: list[tuple[float, dict[str, Any]]] = []
    for entry in all_memories:
        if entry.get("tier") == "identity":
            continue
        score = float(entry.get("confidence", 0.9)) * 5.0
        if scope_id and entry.get("scope_id") == scope_id:
            score += 25.0
        if entry.get("tier") in ("user", "procedural"):
            score += 8.0
        haystack = f"{entry.get('key', '')} {entry.get('content', '')} {' '.join(entry.get('tags', []))}".lower()
        for token in tokens:
            if token in haystack:
                score += 12.0
        if score >= 12.0:
            scored.append((score, entry))

    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [item[1] for item in scored[:max_items]]


def format_memories_for_prompt(memories: list[dict[str, Any]]) -> str:
    if not memories:
        return ""
    lines = [f"- [{m['tier']}] {m['key']}: {m['content']}" for m in memories]
    return "Relevant MIKOSHI memories:\n" + "\n".join(lines)
