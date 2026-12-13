"""Slash command and natural-language intent routing for CAPRI and external T3 Code actions."""
from __future__ import annotations

import re
from dataclasses import dataclass

_PROVIDER_RE = re.compile(r"\b(codex|claude|cursor|opencode|antigravity|gemini|grok|kiro)\b", re.I)
_REVIEW_RE = re.compile(
    r"\b(?:have|let|ask)\s+(codex|claude|cursor|opencode|antigravity|gemini|grok|kiro)\s+review\b",
    re.I,
)


@dataclass(frozen=True)
class ParsedCommand:
    kind: str
    arg: str = ""
    ask_before_architecture: bool = False
    target_id: str = ""


@dataclass(frozen=True)
class AgentRoutingHints:
    primary_provider: str | None = None
    reviewer_provider: str | None = None


def parse_command(raw_input: str) -> ParsedCommand:
    trimmed = raw_input.strip()
    if not trimmed:
        return ParsedCommand(kind="chat", arg="")

    # Explicit /airllm, /colab, /capri or /t3 slash commands
    if re.match(r"^/airllm\b", trimmed, re.I):
        rest = re.sub(r"^/airllm\b", "", trimmed, flags=re.I).strip()
        return _parse_airllm_subcommand(rest)

    if re.match(r"^/colab\b", trimmed, re.I):
        rest = re.sub(r"^/colab\b", "", trimmed, flags=re.I).strip()
        return _parse_colab_subcommand(rest)

    if re.match(r"^/t3\b", trimmed, re.I):
        rest = re.sub(r"^/t3\b", "", trimmed, flags=re.I).strip()
        return _parse_t3_subcommand(rest)

    if re.match(r"^/capri\b", trimmed, re.I):
        without = re.sub(r"^/capri\b", "", trimmed, flags=re.I).strip()
        if not without:
            return ParsedCommand(kind="status")
        parts = without.split(None, 1)
        sub = parts[0].lower()
        arg = parts[1].strip() if len(parts) > 1 else ""
        if sub == "t3":
            return _parse_t3_subcommand(arg)
        if sub == "colab":
            return _parse_colab_subcommand(arg)
        if sub == "airllm":
            return _parse_airllm_subcommand(arg)
        mapping = {
            "status": "status",
            "queue": "queue",
            "tasks": "queue",
            "decisions": "decisions",
            "focus": "focus",
            "plan": "plan",
            "review": "review",
            "ask": "ask",
            "memory": "memory",
            "remember": "remember",
            "engrams": "engrams",
            "pause": "pause",
            "resume": "resume",
            "budget": "budget",
            "continue": "continue_ready",
            "dispatch": "dispatch_task",
        }
        if sub in mapping:
            return ParsedCommand(
                kind=mapping[sub],
                arg=arg,
                ask_before_architecture=bool(re.search(r"ask\s+me\s+before\s+deciding", arg, re.I)),
            )
        if sub == "task":
            return ParsedCommand(
                kind="task",
                arg=arg or "Untitled task",
                ask_before_architecture=bool(re.search(r"ask\s+me\s+before\s+deciding", arg, re.I)),
            )
        return ParsedCommand(
            kind="task",
            arg=without,
            ask_before_architecture=bool(re.search(r"ask\s+me\s+before\s+deciding", without, re.I)),
        )

    # Natural-language orchestration / T3 Code intents (keep normal chat conversational!)
    lower = trimmed.lower()

    if re.search(r"\b(t3\s*code|t3)\b", lower):
        if re.search(r"\b(list|show|check|what(?:'s| are)?|status)\b.*\b(threads?|runs?|doing|active)\b", lower):
            return ParsedCommand(kind="t3_threads")
        if re.search(r"\b(workflow|workflows)\b", lower):
            return ParsedCommand(kind="t3_workflows")
        if re.search(r"\b(status|connected|alive|running)\b", lower) and not re.search(r"\b(start|launch|create|send|ask|tell|build|fix)\b", lower):
            return ParsedCommand(kind="t3_status")
        if re.search(r"\b(start|launch|open|create|ask|tell|run|send)\b", lower):
            return ParsedCommand(
                kind="task",
                arg=trimmed,
                ask_before_architecture=bool(re.search(r"ask\s+me\s+before\s+deciding", lower)),
            )

    if re.search(r"\b(what\s+decisions|blocking\s+progress|pending\s+questions|decision\s+queue)\b", lower):
        return ParsedCommand(kind="decisions")
    if re.search(r"\b(continue\s+everything|dispatch\s+ready|run\s+everything\s+that\s+doesn'?t\s+require)\b", lower):
        return ParsedCommand(kind="continue_ready")
    if re.search(r"\b(show\s+queue|list\s+tasks|task\s+queue)\b", lower):
        return ParsedCommand(kind="queue")
    if re.search(r"^(remember\s+that|remember:)\s+", lower):
        note = re.sub(r"^(remember\s+that|remember:)\s+", "", trimmed, flags=re.I).strip()
        return ParsedCommand(kind="remember", arg=note)
    if re.search(r"\b(show\s+memory|what\s+do\s+you\s+remember|mikoshi)\b", lower):
        return ParsedCommand(kind="memory", arg=trimmed)
    if re.match(r"^(pause|halt)\s+capri\b", lower):
        return ParsedCommand(kind="pause")
    if re.match(r"^(resume|unpause)\s+capri\b", lower):
        return ParsedCommand(kind="resume")

    # Default: natural anime companion conversation!
    return ParsedCommand(kind="chat", arg=trimmed)


def _parse_colab_subcommand(arg: str) -> ParsedCommand:
    if not arg:
        return ParsedCommand(kind="colab_status")
    parts = arg.split(None, 1)
    sub = parts[0].lower()
    rest = parts[1].strip() if len(parts) > 1 else ""
    if sub in ("status", "ping"):
        return ParsedCommand(kind="colab_status", arg=rest)
    if sub in ("start", "new", "boot", "up"):
        return ParsedCommand(kind="colab_start", arg=rest)
    if sub in ("stop", "down", "kill"):
        return ParsedCommand(kind="colab_stop", arg=rest)
    if sub in ("sessions", "list", "ls"):
        return ParsedCommand(kind="colab_sessions")
    if sub in ("usage", "quota", "units"):
        return ParsedCommand(kind="colab_usage")
    if sub in ("exec", "py", "eval"):
        return ParsedCommand(kind="colab_exec", arg=rest)
    if sub == "run":
        return ParsedCommand(kind="colab_run", arg=rest)
    if sub == "install":
        return ParsedCommand(kind="colab_install", arg=rest)
    if sub == "url":
        return ParsedCommand(kind="colab_url")
    return ParsedCommand(kind="colab_exec", arg=arg)


def _parse_airllm_subcommand(arg: str) -> ParsedCommand:
    if not arg:
        return ParsedCommand(kind="airllm_status")
    parts = arg.split(None, 1)
    sub = parts[0].lower()
    rest = parts[1].strip() if len(parts) > 1 else ""
    if sub in ("status", "ping", "probe"):
        return ParsedCommand(kind="airllm_status", arg=rest or (sub if sub == "probe" else ""))
    if sub in ("list", "models", "ls"):
        return ParsedCommand(kind="airllm_list")
    if sub in ("connect", "load", "start"):
        return ParsedCommand(kind="airllm_connect", arg=rest)
    if sub in ("disconnect", "unload", "stop"):
        return ParsedCommand(kind="airllm_disconnect")
    if sub in ("prepare", "split", "setup", "download"):
        return ParsedCommand(kind="airllm_prepare", arg=rest)
    if sub in ("use", "brain"):
        return ParsedCommand(kind="airllm_use", arg=rest)
    if sub == "ask":
        return ParsedCommand(kind="airllm_ask", arg=rest)
    return ParsedCommand(kind="airllm_ask", arg=arg)


def _parse_t3_subcommand(arg: str) -> ParsedCommand:
    if not arg:
        return ParsedCommand(kind="t3_status")
    parts = arg.split(None, 1)
    sub = parts[0].lower()
    rest = parts[1].strip() if len(parts) > 1 else ""
    if sub in ("status", "ping"):
        return ParsedCommand(kind="t3_status")
    if sub in ("threads", "list", "ls"):
        return ParsedCommand(kind="t3_threads", arg=rest)
    if sub in ("show", "read"):
        return ParsedCommand(kind="t3_show", target_id=rest.split()[0] if rest else "")
    if sub in ("start", "launch", "new"):
        return ParsedCommand(kind="t3_start", arg=rest)
    if sub == "send":
        send_parts = rest.split(None, 1)
        target = send_parts[0] if send_parts else ""
        msg = send_parts[1].strip() if len(send_parts) > 1 else ""
        return ParsedCommand(kind="t3_send", target_id=target, arg=msg)
    if sub in ("workflows", "workflow"):
        return ParsedCommand(kind="t3_workflows", arg=rest)
    return ParsedCommand(kind="t3_start", arg=arg)


def extract_agent_routing_hints(text: str) -> AgentRoutingHints:
    matches = [m.group(1).lower() for m in _PROVIDER_RE.finditer(text)]
    review_match = _REVIEW_RE.search(text)
    reviewer = review_match.group(1).lower() if review_match else None
    primary = next((m for m in matches if m != reviewer), None)
    return AgentRoutingHints(primary_provider=primary, reviewer_provider=reviewer)
