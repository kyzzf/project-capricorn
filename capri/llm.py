"""CAPRI's Brain — Claude Haiku CLI (sandboxed --tools ""), Gemini 4 Hydrogen (agy CLI), Ollama, OpenAI-compat, T3 thread, or data-driven i18n fallback."""
from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import requests

from capri.config import get_env_key
from capri.i18n import LanguagePack

VALID_MOODS = ("neutral", "happy", "relaxed", "thinking", "surprised", "angry", "sad", "mischievous")
VALID_ANIMS = (
    "idle_sit", "idle_stand", "happy_hop", "wave", "thinking",
    "mischievous_grin", "glitch_eyes", "annoyed", "sleepy", "t3_hack",
)
_MOOD_RE = re.compile(r"^\s*\[mood:([a-z_]+)\]\s*", re.I)
_ANIM_RE = re.compile(r"\s*\[anim:([a-z_]+)\]\s*", re.I)
_T3_ACTION_RE = re.compile(r"\s*\[t3:(start|threads|send|status)(?:\s+([^\]]+))?\]\s*", re.I)


def parse_mood_reply(raw_text: str) -> tuple[str, str]:
    match = _MOOD_RE.match(raw_text or "")
    if match:
        candidate = match.group(1).lower()
        mood = candidate if candidate in VALID_MOODS else "neutral"
        cleaned = _MOOD_RE.sub("", raw_text, count=1).strip()
        return mood, cleaned or "..."
    return "neutral", (raw_text or "").strip() or "..."


def parse_animation_tag(text: str) -> tuple[str | None, str]:
    match = _ANIM_RE.search(text or "")
    if not match:
        return None, (text or "").strip()
    candidate = match.group(1).lower()
    anim = candidate if candidate in VALID_ANIMS else None
    cleaned = _ANIM_RE.sub(" ", text).strip()
    return anim, cleaned


def parse_t3_action(text: str) -> tuple[str, dict[str, str] | None]:
    match = _T3_ACTION_RE.search(text or "")
    if not match:
        return (text or "").strip(), None
    action = match.group(1).lower()
    arg = (match.group(2) or "").strip()
    cleaned = _T3_ACTION_RE.sub(" ", text).strip()
    if action == "send":
        parts = [p.strip() for p in arg.split("|", 1)]
        return cleaned, {"action": "send", "thread_id": parts[0] if parts else "", "message": parts[1] if len(parts) > 1 else ""}
    return cleaned, {"action": action, "arg": arg}


def _hidden_subprocess_kwargs() -> dict[str, Any]:
    if platform.system() == "Windows":
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        if flags:
            return {"creationflags": flags}
    return {}


def find_claude_binary(cfg: dict[str, Any]) -> str | None:
    name = str(cfg.get("claude_cli", {}).get("binary", "claude"))
    found = shutil.which(name)
    if found:
        return found
    candidates: list[Path] = [
        Path.home() / ".local" / "bin" / "claude",
        Path.home() / ".local" / "bin" / "claude.exe",
        Path("/usr/local/bin/claude"),
        Path("/opt/homebrew/bin/claude"),
    ]
    if platform.system() == "Windows":
        appdata = os.environ.get("APPDATA")
        local_appdata = os.environ.get("LOCALAPPDATA")
        if appdata:
            candidates.extend([
                Path(appdata) / "npm" / "claude.cmd",
                Path(appdata) / "npm" / "claude.exe",
            ])
        if local_appdata:
            candidates.extend([
                Path(local_appdata) / "Programs" / "claude" / "claude.exe",
                Path(local_appdata) / "Microsoft" / "WinGet" / "Links" / "claude.exe",
            ])
    for candidate in candidates:
        if candidate.exists() and (platform.system() == "Windows" or os.access(candidate, os.X_OK)):
            return str(candidate)
    return None


def find_agy_binary(cfg: dict[str, Any]) -> str | None:
    name = str(cfg.get("agy_cli", {}).get("binary", "agy"))
    found = shutil.which(name)
    if found:
        return found
    candidates: list[Path] = [
        Path.home() / ".local" / "bin" / "agy",
        Path.home() / ".local" / "bin" / "agy.exe",
        Path("/usr/local/bin/agy"),
        Path("/opt/homebrew/bin/agy"),
    ]
    if platform.system() == "Windows":
        local_appdata = os.environ.get("LOCALAPPDATA")
        if local_appdata:
            candidates.extend([
                Path(local_appdata) / "agy" / "bin" / "agy.exe",
                Path(local_appdata) / "Microsoft" / "WinGet" / "Links" / "agy.exe",
            ])
    for candidate in candidates:
        if candidate.exists() and (platform.system() == "Windows" or os.access(candidate, os.X_OK)):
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
        fb_prov = str(cfg.get("llm_fallback_provider", "")).lower()
        fb_model = str(cfg.get("llm_fallback_model", "gemini-4-hydrogen-low"))
        agy_bin = find_agy_binary(cfg) if fb_prov == "agy_cli" else None
        if not binary:
            if agy_bin:
                return {
                    "ok": True,
                    "provider": "agy_cli",
                    "model": fb_model,
                    "binary": agy_bin,
                    "detail": f"Claude CLI missing; fallback ready via agy CLI ({fb_model} at {agy_bin})",
                }
            return {"ok": False, "provider": "claude_cli", "model": model, "detail": "Claude CLI (`claude`) not found."}
        fb_note = f"; fallback: agy/{fb_model}" if agy_bin else ""
        return {
            "ok": True,
            "provider": "claude_cli",
            "model": model,
            "binary": binary,
            "detail": f"Claude CLI ready ({model}, --tools \"\" at {binary}{fb_note})",
        }

    if provider == "agy_cli":
        agy_bin = find_agy_binary(cfg)
        agy_model = model if model and model != "haiku" else str(cfg.get("agy_cli", {}).get("model", "gemini-4-hydrogen-low"))
        if not agy_bin:
            return {"ok": False, "provider": "agy_cli", "model": agy_model, "detail": "Antigravity CLI (`agy`) not found."}
        return {"ok": True, "provider": "agy_cli", "model": agy_model, "binary": agy_bin, "detail": f"Antigravity CLI ready ({agy_model} at {agy_bin})"}

    if provider == "deterministic":
        return {"ok": True, "provider": "deterministic", "model": "soulkiller-local", "detail": "Offline deterministic brain."}

    if provider == "t3":
        return {"ok": True, "provider": "t3", "model": "t3-thread", "detail": "Routes chat via external `t3` CLI."}

    if provider == "ollama":
        url = str(cfg.get("ollama", {}).get("url", "http://127.0.0.1:11434")).rstrip("/")
        models = list_ollama_models(url)
        if not models:
            return {"ok": False, "provider": "ollama", "model": model, "detail": f"Ollama unreachable at {url}."}
        chosen = model if model in models else models[0]
        return {"ok": True, "provider": "ollama", "model": chosen, "installed_models": models, "detail": f"Ollama ready ({chosen})"}

    if provider == "openai_compat":
        base_url = str(cfg.get("openai_compat", {}).get("base_url", "http://127.0.0.1:1234/v1")).rstrip("/")
        try:
            requests.get(f"{base_url}/models", timeout=3).raise_for_status()
            return {"ok": True, "provider": "openai_compat", "model": model, "detail": f"OpenAI-compat ready at {base_url}"}
        except requests.RequestException:
            return {"ok": False, "provider": "openai_compat", "model": model, "detail": f"No server at {base_url}."}

    return {"ok": False, "provider": provider, "model": model, "detail": f"Unknown provider: {provider}"}


def generate_reply(
    *,
    user_text: str,
    cfg: dict[str, Any],
    history: list[dict[str, str]],
    i18n: LanguagePack | None = None,
    memory_context: str = "",
    t3_summary: str = "",
    t3_bridge: Any | None = None,
) -> dict[str, Any]:
    provider = str(cfg.get("llm_provider", "claude_cli")).lower()
    model = str(cfg.get("model", "haiku"))
    user_name = str(cfg.get("user_name", "Maxi"))

    raw_prompt = str(cfg.get("system_prompt", "")).strip()
    try:
        rendered_prompt = raw_prompt.format(user_name=user_name, name=cfg.get("name", "Capri"))
    except Exception:
        rendered_prompt = raw_prompt

    locale = cfg.get("language", "en")
    system_parts = [rendered_prompt]
    style_key = str(cfg.get("communication_style", "")).strip().lower()
    style_map = cfg.get("communication_styles") or {}
    if style_key and isinstance(style_map, dict) and style_map.get(style_key):
        try:
            style_note = str(style_map[style_key]).format(user_name=user_name, name=cfg.get("name", "Capri"))
        except Exception:
            style_note = str(style_map[style_key])
        system_parts.append(style_note)
    if locale and locale != "en":
        system_parts.append(f"Respond in language locale `{locale}` while keeping the `[mood:...]` / `[anim:...]` / `[t3:...]` tags in English.")
    if memory_context:
        system_parts.append(memory_context)
    if t3_summary:
        system_parts.append(f"Live external T3 Code status: {t3_summary}")
    system_prompt = "\n\n".join(p for p in system_parts if p)

    recent_history = [
        {"role": item.get("role", "user"), "content": item.get("content", "")}
        for item in history[-int(cfg.get("history_limit", 20)):]
        if item.get("role") in ("user", "assistant")
    ]
    messages = [{"role": "system", "content": system_prompt}, *recent_history, {"role": "user", "content": user_text}]

    def _unpack(raw: str, prov: str, used_model: str) -> dict[str, Any]:
        mood, step1 = parse_mood_reply(raw)
        anim, step2 = parse_animation_tag(step1)
        clean_text, t3_action = parse_t3_action(step2)
        return {
            "text": clean_text or "...",
            "mood": mood,
            "animation": anim,
            "t3_action": t3_action,
            "provider": prov,
            "model": used_model,
            "fallback": False,
        }

    if provider == "claude_cli":
        try:
            raw = _call_claude_cli(system_prompt, recent_history, user_text, model, cfg)
            return _unpack(raw, "claude_cli", model)
        except Exception as claude_exc:
            fb_prov = str(cfg.get("llm_fallback_provider", "")).lower()
            fb_model = str(cfg.get("llm_fallback_model", cfg.get("agy_cli", {}).get("model", "gemini-4-hydrogen-low")))
            if fb_prov == "agy_cli":
                try:
                    raw = _call_agy_cli(system_prompt, recent_history, user_text, fb_model, cfg)
                    res = _unpack(raw, "agy_cli", fb_model)
                    res["fallback_from"] = "claude_cli"
                    return res
                except Exception as agy_exc:
                    return _deterministic_fallback(
                        user_text,
                        cfg,
                        i18n,
                        reason=f"Claude CLI unavailable ({claude_exc}); agy fallback unavailable ({agy_exc})",
                    )
            return _deterministic_fallback(user_text, cfg, i18n, reason=f"Claude CLI unavailable ({claude_exc})")

    if provider == "agy_cli":
        agy_model = model if model and model != "haiku" else str(cfg.get("agy_cli", {}).get("model", "gemini-4-hydrogen-low"))
        try:
            raw = _call_agy_cli(system_prompt, recent_history, user_text, agy_model, cfg)
            return _unpack(raw, "agy_cli", agy_model)
        except Exception as exc:
            return _deterministic_fallback(user_text, cfg, i18n, reason=f"Antigravity CLI unavailable ({exc})")

    if provider == "ollama":
        try:
            raw, used = _call_ollama(messages, model, cfg.get("ollama", {}))
            return _unpack(raw, "ollama", used)
        except Exception as exc:
            return _deterministic_fallback(user_text, cfg, i18n, reason=f"Ollama unavailable ({exc})")

    if provider == "openai_compat":
        try:
            raw = _call_openai_compat(messages, model, cfg.get("openai_compat", {}))
            return _unpack(raw, "openai_compat", model)
        except Exception as exc:
            return _deterministic_fallback(user_text, cfg, i18n, reason=f"Local server unavailable ({exc})")

    if provider == "t3" and t3_bridge is not None and t3_bridge.is_available():
        prompt = f"{system_prompt}\n\n{user_name}: {user_text}"
        res = t3_bridge.start_thread(message=prompt, title="[CAPRI] Turn", wait=True)
        if res.get("ok") and res.get("reply"):
            return _unpack(str(res["reply"]), "t3", "t3-thread")
        return _deterministic_fallback(user_text, cfg, i18n, reason=res.get("error", "T3 empty"))

    return _deterministic_fallback(user_text, cfg, i18n, reason="deterministic mode")


def _call_claude_cli(
    system_prompt: str,
    history: list[dict[str, str]],
    user_text: str,
    model: str,
    cfg: dict[str, Any],
) -> str:
    binary = find_claude_binary(cfg)
    if not binary:
        raise RuntimeError("`claude` CLI binary not found")
    ccfg = cfg.get("claude_cli", {})
    timeout = int(ccfg.get("timeout", 45))

    lines: list[str] = []
    if history:
        lines.append("Recent conversation:")
        for msg in history[-10:]:
            speaker = cfg.get("user_name", "User") if msg["role"] == "user" else cfg.get("name", "Capri")
            lines.append(f"{speaker}: {msg['content']}")
        lines.append("")
    lines.append(f"{cfg.get('user_name', 'User')}: {user_text}")

    env = dict(os.environ)
    env.pop("CLAUDECODE", None)

    # Windows .cmd/.bat shims break on embedded newlines inside CLI arguments — collapse safely.
    safe_sys_prompt = " ".join(system_prompt.splitlines()) if binary.lower().endswith((".cmd", ".bat")) else system_prompt

    cmd = [binary, "-p", "--model", model]
    if ccfg.get("disable_tools", True):
        cmd.extend(["--tools", ""])
    cmd.extend(["--no-session-persistence", "--system-prompt", safe_sys_prompt])

    proc = subprocess.run(
        cmd,
        input="\n".join(lines),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        cwd=tempfile.gettempdir(),
        env=env,
        check=False,
        **_hidden_subprocess_kwargs(),
    )
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()[:220])
    out = (proc.stdout or "").strip()
    if not out:
        raise RuntimeError("Claude CLI returned empty output")
    return out


def _call_agy_cli(
    system_prompt: str,
    history: list[dict[str, str]],
    user_text: str,
    model: str,
    cfg: dict[str, Any],
) -> str:
    binary = find_agy_binary(cfg)
    if not binary:
        raise RuntimeError("`agy` CLI binary not found")
    acfg = cfg.get("agy_cli", {})
    timeout = int(acfg.get("timeout", 45))

    parts: list[str] = []
    if system_prompt:
        parts.append(f"System instructions (follow strictly; do not run tools or shell commands):\n{system_prompt}")
    if history:
        hist_lines = ["Recent conversation:"]
        for msg in history[-10:]:
            speaker = cfg.get("user_name", "User") if msg["role"] == "user" else cfg.get("name", "Capri")
            hist_lines.append(f"{speaker}: {msg['content']}")
        parts.append("\n".join(hist_lines))
    parts.append(f"{cfg.get('user_name', 'User')}: {user_text}")
    full_prompt = "\n\n".join(parts)

    cmd = [
        binary,
        "--model",
        model,
        "--disable-slash-commands",
        "--output-format",
        "text",
    ]
    if acfg.get("disable_tools", True):
        cmd.extend(["--settings", json.dumps({"toolPermission": "strict"})])
    cmd.extend(["-p", full_prompt])

    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        cwd=tempfile.gettempdir(),
        check=False,
        **_hidden_subprocess_kwargs(),
    )
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()[:220])
    out = (proc.stdout or "").strip()
    if not out:
        raise RuntimeError("Antigravity CLI returned empty output")
    return out


def _call_ollama(messages: list[dict[str, str]], model: str, ocfg: dict[str, Any]) -> tuple[str, str]:
    base_url = str(ocfg.get("url", "http://127.0.0.1:11434")).rstrip("/")
    timeout = int(ocfg.get("timeout", 90))
    installed = list_ollama_models(base_url, timeout=2.5)
    if not installed:
        raise RuntimeError(f"Ollama is not running at {base_url}")
    chosen = model if model in installed else installed[0]
    resp = requests.post(
        f"{base_url}/api/chat",
        json={"model": chosen, "messages": messages, "stream": False},
        timeout=timeout,
    )
    resp.raise_for_status()
    return str(resp.json().get("message", {}).get("content", "")).strip(), chosen


def _call_openai_compat(messages: list[dict[str, str]], model: str, ccfg: dict[str, Any]) -> str:
    base_url = str(ccfg.get("base_url", "http://127.0.0.1:1234/v1")).rstrip("/")
    timeout = int(ccfg.get("timeout", 90))
    api_key = get_env_key(str(ccfg.get("api_key_env", "CAPRI_LLM_API_KEY"))) or "local"
    resp = requests.post(
        f"{base_url}/chat/completions",
        headers={"Authorization": f"Bearer {api_key}"},
        json={"model": model, "messages": messages, "temperature": 0.75},
        timeout=timeout,
    )
    resp.raise_for_status()
    choices = resp.json().get("choices", [])
    if not choices:
        raise RuntimeError("Empty response from OpenAI-compatible server")
    return str(choices[0].get("message", {}).get("content", "")).strip()


def _deterministic_fallback(user_text: str, cfg: dict[str, Any], i18n: LanguagePack | None, reason: str) -> dict[str, Any]:
    lower = user_text.lower()
    user = cfg.get("user_name", "Maxi")
    pack = i18n or LanguagePack(cfg.get("app", {}).get("paths", {}).get("lang_dir", "lang"), cfg.get("language", "en"))
    if any(w in lower for w in ("hello", "hi ", "hey", "yo ", "tja", "hej")) or lower in ("hi", "hey", "hello", "hej"):
        text = pack.t("replies.fallback_hi", user_name=user)
        mood, anim = "happy", "wave"
    elif "who are you" in lower or "what can you do" in lower or "vem är du" in lower:
        text = pack.t("replies.fallback_who", user_name=user)
        mood, anim = "mischievous", "mischievous_grin"
    else:
        text = pack.t("replies.fallback_default", user_name=user, reason=reason)
        mood, anim = "thinking", "thinking"
    return {
        "text": text,
        "mood": mood,
        "animation": anim,
        "t3_action": None,
        "provider": "deterministic",
        "model": "soulkiller-local",
        "fallback": True,
        "reason": reason,
    }
