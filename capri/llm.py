"""CAPRI's Local Brain — 100% local free LLM inference (Ollama, llama.cpp/LM Studio, T3 thread, or deterministic fallback)."""
from __future__ import annotations

import re
from typing import Any

import requests

from capri.config import get_env_key

VALID_MOODS = ("neutral", "happy", "relaxed", "thinking", "surprised", "angry", "sad")
_MOOD_RE = re.compile(r"^\s*\[mood:([a-z]+)\]\s*", re.I)


def parse_mood_reply(raw_text: str) -> tuple[str, str]:
    """Extract `[mood:...]` prefix from an LLM reply and return (mood, clean_text)."""
    match = _MOOD_RE.match(raw_text or "")
    if match:
        candidate = match.group(1).lower()
        mood = candidate if candidate in VALID_MOODS else "neutral"
        cleaned = _MOOD_RE.sub("", raw_text, count=1).strip()
        return mood, cleaned or "Ready."
    return "neutral", (raw_text or "").strip() or "Ready."


def list_ollama_models(base_url: str, timeout: float = 3.0) -> list[str]:
    try:
        resp = requests.get(f"{base_url.rstrip('/')}/api/tags", timeout=timeout)
        resp.raise_for_status()
        models = resp.json().get("models", [])
        return [str(m.get("name")) for m in models if m.get("name")]
    except requests.RequestException:
        return []


def check(cfg: dict[str, Any]) -> dict[str, Any]:
    provider = str(cfg.get("llm_provider", "ollama")).lower()
    model = str(cfg.get("model", "qwen2.5:3b"))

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
                "detail": f"Ollama not reachable at {url} (or no models pulled). Install Ollama and run `ollama pull {model}`, or CAPRI will use deterministic fallback.",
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
    """Generate a companion reply + avatar mood using local free methods with graceful fallback."""
    provider = str(cfg.get("llm_provider", "ollama")).lower()
    model = str(cfg.get("model", "qwen2.5:3b"))

    system_parts = [str(cfg.get("system_prompt", "You are CAPRI, a helpful anime AI companion.")).strip()]
    if cfg.get("user_name"):
        system_parts.append(f"The user's name is {cfg['user_name']}.")
    if memory_context:
        system_parts.append(memory_context)
    if t3_summary:
        system_parts.append(f"Live external T3 Code status: {t3_summary}")
    system_prompt = "\n\n".join(system_parts)

    messages = [{"role": "system", "content": system_prompt}]
    for item in history[-int(cfg.get("history_limit", 24)):]:
        role = item.get("role", "user")
        if role in ("user", "assistant"):
            messages.append({"role": role, "content": item.get("content", "")})
    messages.append({"role": "user", "content": user_text})

    if provider == "ollama":
        try:
            raw, used_model = _call_ollama(messages, model, cfg.get("ollama", {}))
            mood, text = parse_mood_reply(raw)
            return {"text": text, "mood": mood, "provider": "ollama", "model": used_model, "fallback": False}
        except Exception as exc:
            return _deterministic_fallback(user_text, cfg, reason=f"Ollama unavailable ({exc})")

    if provider == "openai_compat":
        try:
            raw = _call_openai_compat(messages, model, cfg.get("openai_compat", {}))
            mood, text = parse_mood_reply(raw)
            return {"text": text, "mood": mood, "provider": "openai_compat", "model": model, "fallback": False}
        except Exception as exc:
            return _deterministic_fallback(user_text, cfg, reason=f"Local server unavailable ({exc})")

    if provider == "t3" and t3_bridge is not None and t3_bridge.is_available():
        prompt = f"{system_prompt}\n\nUser says: {user_text}\nReply concisely in character."
        res = t3_bridge.start_thread(message=prompt, title="[CAPRI] Voice Turn", wait=True)
        if res.get("ok") and res.get("reply"):
            mood, text = parse_mood_reply(str(res["reply"]))
            return {"text": text, "mood": mood, "provider": "t3", "model": "t3-thread", "fallback": False}
        return _deterministic_fallback(user_text, cfg, reason=res.get("error", "T3 thread returned no reply"))

    return _deterministic_fallback(user_text, cfg, reason="deterministic mode")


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
        text = (
            f"Hey {user}. CAPRI is online on your screen. "
            "My local cognitive core and T3 Code bridge are ready—start Ollama anytime for full free-form voice chat."
        )
        mood = "happy"
    elif "who are you" in lower or "what can you do" in lower:
        text = (
            "I am CAPRI, your standalone local anime companion. "
            "I listen with Faster-Whisper, speak locally, remember with Mikoshi, plan with Soulkiller, and bridge directly into T3 Code."
        )
        mood = "relaxed"
    else:
        model = cfg.get("model", "qwen2.5:3b")
        text = (
            f"Heard you, {user}. Right now my local Ollama brain isn't running ({reason}), "
            f"so run `ollama pull {model}` for open conversation—or give me a `/capri` or `/t3` command and I'll execute it immediately."
        )
        mood = "thinking"
    return {"text": text, "mood": mood, "provider": "deterministic", "model": "soulkiller-local", "fallback": True, "reason": reason}
