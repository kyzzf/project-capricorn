"""CAPRI's Brain — Claude Haiku via terminal CLI (sandboxed, zero tools), Ollama, OpenAI-compat, T3 thread, or deterministic fallback."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import requests

from capri.config import get_env_key

VALID_MOODS = ("neutral", "happy", "relaxed", "thinking", "surprised", "angry", "sad")
_MOOD_RE = re.compile(r"^\s*\[mood:([a-z]+)\]\s*", re.I)
_T3_ACTION_RE = re.compile(r"\s*\[t3:(start|threads|send|status)(?:\s+([^\]]+))?\]\s*", re.I)


def parse_mood_reply(raw_text: str) -> tuple[str, str]:
    """Extract `[mood:...]` prefix from an LLM reply and return (mood, clean_text)."""
    match = _MOOD_RE.match(raw_text or "")
    if match:
        candidate = match.group(1).lower()
        mood = candidate if candidate in VALID_MOODS else "neutral"
        cleaned = _MOOD_RE.sub("", raw_text, count=1).strip()
        return mood, cleaned or "Ready."
    return "neutral", (raw_text or "").strip() or "Ready."


def parse_t3_action(text: str) -> tuple[str, dict[str, str] | None]:
    """Extract optional `[t3:...]` action tag from CAPRI's reply and return (clean_text, action_dict)."""
    match = _T3_ACTION_RE.search(text or "")
    if not match:
        return (text or "").strip(), None
    action = match.group(1).lower()
    arg = (match.group(2) or "").strip()
    cleaned = _T3_ACTION_RE.sub(" ", text).strip()
    if action == "send":
        parts = [p.strip() for p in arg.split("|", 1)]
        target_id = parts[0] if parts else ""
        msg = parts[1] if len(parts) > 1 else ""
        return cleaned, {"action": "send", "thread_id": target_id, "message": msg}
    return cleaned, {"action": action, "arg": arg}


def find_claude_binary(cfg: dict[str, Any]) -> str | None:
    name = str(cfg.get("claude_cli", {}).get("binary", "claude"))
    found = shutil.which(name)
    if found:
        return found
    for candidate in (
        Path.home() / ".local" / "bin" / "claude",
        Path("/usr/local/bin/claude"),
        Path("/opt/homebrew/bin/claude"),
    ):
        if candidate.exists() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


def list_ollama_models(base_url: str, timeout: float = 3.0) -> list[str]:
    try:
        resp = requests.get(f"{base_url.rstrip('/')}/api/tags", timeout=timeout)
        resp.raise_for_status()
        models = resp.json().get("models", [])
        return [str(m.get("name")) for m in models if m.get("name")]
    except requests.RequestException:
        return []


def check(cfg: dict[str, Any]) -> dict[str, Any]:
    provider = str(cfg.get("llm_provider", "claude_cli")).lower()
    model = str(cfg.get("model", "haiku"))

    if provider == "claude_cli":
        binary = find_claude_binary(cfg)
        if not binary:
            return {
                "ok": False,
                "provider": "claude_cli",
                "model": model,
                "detail": "Claude CLI (`claude`) not found on PATH or ~/.local/bin/claude.",
            }
        return {
            "ok": True,
            "provider": "claude_cli",
            "model": model,
            "binary": binary,
            "detail": f"Claude CLI ready ({model}, sandboxed with --tools \"\" at {binary})",
        }

    if provider == "deterministic":
        return {"ok": True, "provider": "deterministic", "model": "soulkiller-local", "detail": "Offline deterministic CAPRI brain."}

    if provider == "t3":
        return {"ok": True, "provider": "t3", "model": "t3-thread", "detail": "Routes chat via external `t3` CLI."}

    if provider == "ollama":
        url = str(cfg.get("ollama", {}).get("url", "http://127.0.0.1:11434")).rstrip("/")
        models = list_ollama_models(url)
        if not models:
            return {
                "ok": False,
                "provider": "ollama",
                "model": model,
                "detail": f"Ollama not reachable at {url} (run `ollama pull {model}` or use `--llm claude_cli`).",
            }
        chosen = model if model in models else models[0]
        return {
            "ok": True,
            "provider": "ollama",
            "model": chosen,
            "installed_models": models,
            "detail": f"Ollama local ready ({chosen}; {len(models)} model(s) available)",
        }

    if provider == "openai_compat":
        base_url = str(cfg.get("openai_compat", {}).get("base_url", "http://127.0.0.1:1234/v1")).rstrip("/")
        try:
            resp = requests.get(f"{base_url}/models", timeout=3)
            resp.raise_for_status()
            return {"ok": True, "provider": "openai_compat", "model": model, "detail": f"Local OpenAI-compatible server ready at {base_url}"}
        except requests.RequestException:
            return {"ok": False, "provider": "openai_compat", "model": model, "detail": f"No server at {base_url}."}

    return {"ok": False, "provider": provider, "model": model, "detail": f"Unknown llm_provider: {provider}"}


def generate_reply(
    *,
    user_text: str,
    cfg: dict[str, Any],
    history: list[dict[str, str]],
    memory_context: str = "",
    t3_summary: str = "",
    t3_bridge: Any | None = None,
) -> dict[str, Any]:
    """Generate a companion reply + avatar mood + optional T3 Code prompt action."""
    provider = str(cfg.get("llm_provider", "claude_cli")).lower()
    model = str(cfg.get("model", "haiku"))

    system_parts = [str(cfg.get("system_prompt", "You are CAPRI, a sharp cyber-companion.")).strip()]
    if cfg.get("user_name"):
        system_parts.append(f"The user's name is {cfg['user_name']}.")
    if memory_context:
        system_parts.append(memory_context)
    if t3_summary:
        system_parts.append(f"Live external T3 Code status: {t3_summary}")
    system_prompt = "\n\n".join(system_parts)

    recent_history = [
        {"role": item.get("role", "user"), "content": item.get("content", "")}
        for item in history[-int(cfg.get("history_limit", 20)):]
        if item.get("role") in ("user", "assistant")
    ]
    messages = [{"role": "system", "content": system_prompt}, *recent_history, {"role": "user", "content": user_text}]

    if provider == "claude_cli":
        try:
            raw = _call_claude_cli(system_prompt, recent_history, user_text, model, cfg)
            mood, after_mood = parse_mood_reply(raw)
            clean_text, t3_action = parse_t3_action(after_mood)
            return {
                "text": clean_text or "On it.",
                "mood": mood,
                "t3_action": t3_action,
                "provider": "claude_cli",
                "model": model,
                "fallback": False,
            }
        except Exception as exc:
            return _deterministic_fallback(user_text, cfg, reason=f"Claude CLI unavailable ({exc})")

    if provider == "ollama":
        try:
            raw, used_model = _call_ollama(messages, model, cfg.get("ollama", {}))
            mood, after_mood = parse_mood_reply(raw)
            clean_text, t3_action = parse_t3_action(after_mood)
            return {
                "text": clean_text or "Ready.",
                "mood": mood,
                "t3_action": t3_action,
                "provider": "ollama",
                "model": used_model,
                "fallback": False,
            }
        except Exception as exc:
            return _deterministic_fallback(user_text, cfg, reason=f"Ollama unavailable ({exc})")

    if provider == "openai_compat":
        try:
            raw = _call_openai_compat(messages, model, cfg.get("openai_compat", {}))
            mood, after_mood = parse_mood_reply(raw)
            clean_text, t3_action = parse_t3_action(after_mood)
            return {
                "text": clean_text or "Ready.",
                "mood": mood,
                "t3_action": t3_action,
                "provider": "openai_compat",
                "model": model,
                "fallback": False,
            }
        except Exception as exc:
            return _deterministic_fallback(user_text, cfg, reason=f"Local server unavailable ({exc})")

    if provider == "t3" and t3_bridge is not None and t3_bridge.is_available():
        prompt = f"{system_prompt}\n\nUser says: {user_text}\nReply concisely in character."
        res = t3_bridge.start_thread(message=prompt, title="[CAPRI] Voice Turn", wait=True)
        if res.get("ok") and res.get("reply"):
            mood, after_mood = parse_mood_reply(str(res["reply"]))
            clean_text, t3_action = parse_t3_action(after_mood)
            return {
                "text": clean_text or "Ready.",
                "mood": mood,
                "t3_action": t3_action,
                "provider": "t3",
                "model": "t3-thread",
                "fallback": False,
            }
        return _deterministic_fallback(user_text, cfg, reason=res.get("error", "T3 thread returned no reply"))

    return _deterministic_fallback(user_text, cfg, reason="deterministic mode")


def _call_claude_cli(
    system_prompt: str,
    history: list[dict[str, str]],
    user_text: str,
    model: str,
    cfg: dict[str, Any],
) -> str:
    """Invoke Claude Haiku via terminal with `--tools ""` so it can NEVER touch files or run commands."""
    binary = find_claude_binary(cfg)
    if not binary:
        raise RuntimeError("`claude` CLI binary not found")
    timeout = int(cfg.get("claude_cli", {}).get("timeout", 45))

    transcript_lines: list[str] = []
    if history:
        transcript_lines.append("Recent conversation:")
        for msg in history[-10:]:
            speaker = cfg.get("user_name", "User") if msg["role"] == "user" else cfg.get("name", "CAPRI")
            transcript_lines.append(f"{speaker}: {msg['content']}")
        transcript_lines.append("")
    transcript_lines.append(f"{cfg.get('user_name', 'User')}: {user_text}")
    prompt = "\n".join(transcript_lines)

    env = dict(os.environ)
    env.pop("CLAUDECODE", None)  # Allow clean invocation even if launched from inside a Claude/T3 session

    cmd = [
        binary,
        "-p",
        "--model",
        model,
        "--tools",
        "",
        "--no-session-persistence",
        "--system-prompt",
        system_prompt,
        prompt,
    ]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=timeout,
        cwd=tempfile.gettempdir(),  # Isolate from any project CLAUDE.md
        env=env,
        check=False,
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()
        raise RuntimeError(err[:220])
    out = (proc.stdout or "").strip()
    if not out:
        raise RuntimeError("Claude CLI returned empty output")
    return out


def _call_ollama(messages: list[dict[str, str]], model: str, ocfg: dict[str, Any]) -> tuple[str, str]:
    base_url = str(ocfg.get("url", "http://127.0.0.1:11434")).rstrip("/")
    timeout = int(ocfg.get("timeout", 90))
    installed = list_ollama_models(base_url, timeout=2.5)
    if not installed:
        raise RuntimeError(f"Ollama is not running at {base_url}")
    chosen_model = model if model in installed else installed[0]
    resp = requests.post(
        f"{base_url}/api/chat",
        json={"model": chosen_model, "messages": messages, "stream": False},
        timeout=timeout,
    )
    resp.raise_for_status()
    payload = resp.json()
    content = str(payload.get("message", {}).get("content", "")).strip()
    return content, chosen_model


def _call_openai_compat(messages: list[dict[str, str]], model: str, ccfg: dict[str, Any]) -> str:
    base_url = str(ccfg.get("base_url", "http://127.0.0.1:1234/v1")).rstrip("/")
    timeout = int(ccfg.get("timeout", 90))
    api_key = get_env_key(str(ccfg.get("api_key_env", "CAPRI_LLM_API_KEY"))) or "local"
    resp = requests.post(
        f"{base_url}/chat/completions",
        headers={"Authorization": f"Bearer {api_key}"},
        json={"model": model, "messages": messages, "temperature": 0.7},
        timeout=timeout,
    )
    resp.raise_for_status()
    choices = resp.json().get("choices", [])
    if not choices:
        raise RuntimeError("Empty response from local OpenAI-compatible server")
    return str(choices[0].get("message", {}).get("content", "")).strip()


def _deterministic_fallback(user_text: str, cfg: dict[str, Any], reason: str) -> dict[str, Any]:
    lower = user_text.lower()
    user = cfg.get("user_name", "there")
    if any(w in lower for w in ("hello", "hi ", "hey", "yo ", "morning", "evening")) or lower in ("hi", "hey", "hello"):
        text = f"Hey {user}. CAPRI is perched on your taskbar—ready to talk or prompt T3 Code whenever you say."
        mood = "happy"
    elif "who are you" in lower or "what can you do" in lower:
        text = "I am CAPRI. I hang out on your desktop, chat through Claude Haiku, and prompt T3 Code when you want real work done."
        mood = "relaxed"
    else:
        text = f"Heard you, {user}. My brain fallback kicked in ({reason}), but `/capri` and `/t3` commands still work directly."
        mood = "thinking"
    return {
        "text": text,
        "mood": mood,
        "t3_action": None,
        "provider": "deterministic",
        "model": "soulkiller-local",
        "fallback": True,
        "reason": reason,
    }
