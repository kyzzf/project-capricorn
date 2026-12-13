"""CAPRI's Brain — Claude Haiku CLI (sandboxed --tools ""), Gemini 4 Hydrogen (agy CLI), Ollama, OpenAI-compat, T3 thread, or data-driven i18n fallback."""
from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import requests

from capri.config import get_env_key
from capri.i18n import LanguagePack

_claude_cooldown_until: float = 0.0
_agy_cooldown_until: float = 0.0


def reset_provider_cooldown() -> None:
    global _claude_cooldown_until, _agy_cooldown_until
    _claude_cooldown_until = 0.0
    _agy_cooldown_until = 0.0


def _strip_streaming_tags(raw: str) -> str:
    """Clean partial `[mood:...]`, `[anim:...]`, `[t3:...]`, and `<think>...</think>` tags for live speech-bubble display."""
    text = raw or ""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S | re.I)
    text = re.sub(r"<think>.*$", "", text, flags=re.S | re.I)
    text = _MOOD_RE.sub("", text, count=1)
    text = _ANIM_RE.sub(" ", text)
    text = _T3_ACTION_RE.sub(" ", text)
    # Hide an incomplete trailing/leading tag while it is mid-token (e.g. "[mood:hap" or "<thi")
    text = re.sub(r"\[(?:mood|anim|t3)[^\]]*$", "", text, flags=re.I)
    text = re.sub(r"<t(?:h(?:i(?:n(?:k)?)?)?)?$", "", text, flags=re.I)
    return text.strip()

VALID_MOODS = ("neutral", "happy", "relaxed", "thinking", "surprised", "angry", "sad", "mischievous")
VALID_ANIMS = (
    "idle_sit", "idle_stand", "happy_hop", "wave", "thinking",
    "mischievous_grin", "glitch_eyes", "annoyed", "sleepy", "t3_hack",
)
_MOOD_RE = re.compile(r"^\s*\[mood:([a-z_]+)\]\s*", re.I)
_ANIM_RE = re.compile(r"\s*\[anim:([a-z0-9_]+)\]\s*", re.I)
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
    provider = str(cfg.get("llm_provider", "agy_cli")).lower()
    model = str(cfg.get("model", "gemini-4-hydrogen-low"))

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
        fb_prov = str(cfg.get("llm_fallback_provider", "")).lower()
        fb_model = str(cfg.get("llm_fallback_model", "haiku"))
        claude_bin = find_claude_binary(cfg) if fb_prov == "claude_cli" else None
        if not agy_bin:
            if claude_bin:
                return {
                    "ok": True,
                    "provider": "claude_cli",
                    "model": fb_model,
                    "binary": claude_bin,
                    "detail": f"Antigravity CLI missing; fallback ready via Claude CLI ({fb_model} at {claude_bin})",
                }
            return {"ok": False, "provider": "agy_cli", "model": agy_model, "detail": "Antigravity CLI (`agy`) not found."}
        fb_note = f"; fallback: claude/{fb_model}" if claude_bin else ""
        return {
            "ok": True,
            "provider": "agy_cli",
            "model": agy_model,
            "binary": agy_bin,
            "detail": f"Antigravity CLI ready ({agy_model} at {agy_bin}{fb_note})",
        }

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

    if provider == "airllm":
        from capri.airllm_bridge import get_airllm_bridge

        bridge = get_airllm_bridge(cfg)
        st = bridge.status(check_remote=False)
        return {
            "ok": bool(st.get("ok")),
            "provider": "airllm",
            "model": str(st.get("model") or model or bridge.model),
            "connected": bool(st.get("connected")),
            "mode": st.get("mode", "local"),
            "detail": st.get("detail", "AirLLM status unavailable."),
        }

    if provider == "colab_llm":
        from capri.colab_bridge import get_colab_bridge, resolve_colab_llm_spec

        bridge = get_colab_bridge(cfg)
        spec = resolve_colab_llm_spec(model, bridge.llm_cfg)
        if not bridge.is_installed():
            return {
                "ok": False,
                "provider": "colab_llm",
                "model": spec["model"],
                "detail": "Colab CLI (`colab`) not found. Install with `uv tool install google-colab-cli`.",
            }
        if not bridge.enabled:
            return {
                "ok": False,
                "provider": "colab_llm",
                "model": spec["model"],
                "detail": "Google Colab offload disabled (`compute_backend: local`).",
            }
        state_lbl = "active" if bridge.is_session_active() else "standby"
        return {
            "ok": True,
            "provider": "colab_llm",
            "model": spec["model"],
            "repo_id": spec["repo_id"],
            "quant": spec["quant"],
            "gpu": bridge.gpu,
            "detail": f"Colab LLM ready ({spec['repo_id']} [{spec['quant']}] on {bridge.gpu}, {state_lbl})",
        }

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
    image_path: Path | None = None,
    on_partial: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    global _claude_cooldown_until, _agy_cooldown_until
    provider = str(cfg.get("llm_provider", "agy_cli")).lower()
    model = str(cfg.get("model", "gemini-4-hydrogen-low"))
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
        fb_prov = str(cfg.get("llm_fallback_provider", "")).lower()
        fb_model = str(cfg.get("llm_fallback_model", cfg.get("agy_cli", {}).get("model", "gemini-4-hydrogen-low")))
        # Skip burning ~1.7s per turn on a recently-failed Claude CLI while in cooldown (live streaming turns only)
        if on_partial is not None and fb_prov == "agy_cli" and time.monotonic() < _claude_cooldown_until:
            try:
                raw = _call_agy_cli(
                    system_prompt, recent_history, user_text, fb_model, cfg,
                    image_path=image_path, on_partial=on_partial,
                )
                res = _unpack(raw, "agy_cli", fb_model)
                res["fallback_from"] = "claude_cli"
                return res
            except Exception as agy_exc:
                return _deterministic_fallback(
                    user_text, cfg, i18n, reason=f"agy fallback unavailable ({agy_exc})",
                )
        try:
            raw = _call_claude_cli(
                system_prompt, recent_history, user_text, model, cfg,
                image_path=image_path, on_partial=on_partial,
            )
            _claude_cooldown_until = 0.0
            return _unpack(raw, "claude_cli", model)
        except Exception as claude_exc:
            if on_partial is not None and fb_prov == "agy_cli":
                _claude_cooldown_until = time.monotonic() + float(cfg.get("claude_cli", {}).get("cooldown_seconds", 300))
            if fb_prov == "agy_cli":
                try:
                    raw = _call_agy_cli(
                        system_prompt, recent_history, user_text, fb_model, cfg,
                        image_path=image_path, on_partial=on_partial,
                    )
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
        fb_prov = str(cfg.get("llm_fallback_provider", "")).lower()
        fb_model = str(cfg.get("llm_fallback_model", "haiku"))
        if on_partial is not None and fb_prov == "claude_cli" and time.monotonic() < _agy_cooldown_until:
            try:
                raw = _call_claude_cli(
                    system_prompt, recent_history, user_text, fb_model, cfg,
                    image_path=image_path, on_partial=on_partial,
                )
                res = _unpack(raw, "claude_cli", fb_model)
                res["fallback_from"] = "agy_cli"
                return res
            except Exception as claude_exc:
                return _deterministic_fallback(
                    user_text, cfg, i18n, reason=f"Claude fallback unavailable ({claude_exc})",
                )
        try:
            raw = _call_agy_cli(
                system_prompt, recent_history, user_text, agy_model, cfg,
                image_path=image_path, on_partial=on_partial,
            )
            _agy_cooldown_until = 0.0
            return _unpack(raw, "agy_cli", agy_model)
        except Exception as agy_exc:
            if on_partial is not None and fb_prov == "claude_cli":
                _agy_cooldown_until = time.monotonic() + float(cfg.get("agy_cli", {}).get("cooldown_seconds", 300))
            if fb_prov == "claude_cli":
                try:
                    raw = _call_claude_cli(
                        system_prompt, recent_history, user_text, fb_model, cfg,
                        image_path=image_path, on_partial=on_partial,
                    )
                    res = _unpack(raw, "claude_cli", fb_model)
                    res["fallback_from"] = "agy_cli"
                    return res
                except Exception as claude_exc:
                    return _deterministic_fallback(
                        user_text,
                        cfg,
                        i18n,
                        reason=f"Antigravity CLI unavailable ({agy_exc}); Claude fallback unavailable ({claude_exc})",
                    )
            return _deterministic_fallback(user_text, cfg, i18n, reason=f"Antigravity CLI unavailable ({agy_exc})")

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

    if provider == "colab_llm":
        from capri.colab_bridge import get_colab_bridge

        bridge = get_colab_bridge(cfg)
        colab_model = model if model and model not in ("gemini-4-hydrogen-low", "haiku") else None
        cb_res = bridge.generate_llm(messages, model=colab_model)
        if cb_res.get("ok"):
            used = str(cb_res.get("model") or colab_model or "qwen4-35b-a3b-abliterated")
            out = _unpack(str(cb_res.get("reply") or ""), "colab_llm", used)
            out["thinking"] = cb_res.get("thinking", "")
            out["tokens"] = cb_res.get("tokens", 0)
            out["elapsed"] = cb_res.get("elapsed", 0.0)
            out["tok_per_sec"] = cb_res.get("tok_per_sec", 0.0)
            out["device"] = cb_res.get("device", "")
            return out

        cb_err = str(cb_res.get("error") or "Colab LLM unavailable")
        fb_prov = str(cfg.get("llm_fallback_provider", "")).lower()
        fb_model = str(cfg.get("llm_fallback_model", ""))
        if fb_prov == "agy_cli":
            try:
                raw = _call_agy_cli(
                    system_prompt, recent_history, user_text, fb_model or "gemini-4-hydrogen-low", cfg,
                    image_path=image_path, on_partial=on_partial,
                )
                res = _unpack(raw, "agy_cli", fb_model or "gemini-4-hydrogen-low")
                res["fallback_from"] = "colab_llm"
                return res
            except Exception as fb_exc:
                return _deterministic_fallback(
                    user_text, cfg, i18n,
                    reason=f"Colab LLM unavailable ({cb_err}); agy fallback unavailable ({fb_exc})",
                )
        if fb_prov == "claude_cli":
            try:
                raw = _call_claude_cli(
                    system_prompt, recent_history, user_text, fb_model or "haiku", cfg,
                    image_path=image_path, on_partial=on_partial,
                )
                res = _unpack(raw, "claude_cli", fb_model or "haiku")
                res["fallback_from"] = "colab_llm"
                return res
            except Exception as fb_exc:
                return _deterministic_fallback(
                    user_text, cfg, i18n,
                    reason=f"Colab LLM unavailable ({cb_err}); Claude fallback unavailable ({fb_exc})",
                )
        return _deterministic_fallback(user_text, cfg, i18n, reason=f"Colab LLM unavailable ({cb_err})")

    if provider == "airllm":
        from capri.airllm_bridge import get_airllm_bridge

        bridge = get_airllm_bridge(cfg)
        acfg = cfg.get("airllm", {})
        air_model = model if model and model not in ("gemini-4-hydrogen-low", "haiku") else bridge.model
        if air_model and air_model != bridge.model and not bridge._connected:
            bridge.model = air_model

        def _air_partial(partial_txt: str) -> None:
            if on_partial is None:
                return
            clean = _strip_streaming_tags(partial_txt)
            if clean:
                try:
                    on_partial(clean)
                except Exception:
                    pass

        air_res = bridge.generate(
            messages,
            max_new_tokens=int(acfg.get("max_new_tokens", bridge.max_new_tokens)),
            on_partial=_air_partial if on_partial is not None else None,
            strip_thinking=bool(acfg.get("strip_thinking", bridge.strip_thinking)),
        )
        if air_res.get("ok"):
            used = str(air_res.get("model") or air_model)
            out = _unpack(str(air_res.get("reply") or ""), "airllm", used)
            out["thinking"] = air_res.get("thinking", "")
            out["tokens"] = air_res.get("tokens", 0)
            out["elapsed"] = air_res.get("elapsed", 0.0)
            out["sec_per_tok"] = air_res.get("sec_per_tok", 0.0)
            out["peak_vram_gb"] = air_res.get("peak_vram_gb", 0.0)
            return out

        air_err = str(air_res.get("error") or "AirLLM unavailable")
        fb_prov = str(cfg.get("llm_fallback_provider", "")).lower()
        fb_model = str(cfg.get("llm_fallback_model", ""))
        if fb_prov == "agy_cli":
            try:
                raw = _call_agy_cli(
                    system_prompt, recent_history, user_text, fb_model or "gemini-4-hydrogen-low", cfg,
                    image_path=image_path, on_partial=on_partial,
                )
                res = _unpack(raw, "agy_cli", fb_model or "gemini-4-hydrogen-low")
                res["fallback_from"] = "airllm"
                return res
            except Exception as fb_exc:
                return _deterministic_fallback(
                    user_text,
                    cfg,
                    i18n,
                    reason=f"AirLLM unavailable ({air_err}); agy fallback unavailable ({fb_exc})",
                )
        if fb_prov == "claude_cli":
            try:
                raw = _call_claude_cli(
                    system_prompt, recent_history, user_text, fb_model or "haiku", cfg,
                    image_path=image_path, on_partial=on_partial,
                )
                res = _unpack(raw, "claude_cli", fb_model or "haiku")
                res["fallback_from"] = "airllm"
                return res
            except Exception as fb_exc:
                return _deterministic_fallback(
                    user_text,
                    cfg,
                    i18n,
                    reason=f"AirLLM unavailable ({air_err}); Claude fallback unavailable ({fb_exc})",
                )
        return _deterministic_fallback(user_text, cfg, i18n, reason=f"AirLLM unavailable ({air_err})")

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
    *,
    image_path: Path | None = None,
    on_partial: Callable[[str], None] | None = None,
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
    if image_path is not None and image_path.exists():
        lines.append(
            f"[On-demand screen capture saved at {image_path}. Inspect ONLY this image with the Read tool to answer {cfg.get('user_name', 'User')}'s question concisely.]"
        )
    lines.append(f"{cfg.get('user_name', 'User')}: {user_text}")
    stdin_payload = "\n".join(lines)

    env = dict(os.environ)
    env.pop("CLAUDECODE", None)

    # Windows .cmd/.bat shims break on embedded newlines inside CLI arguments — collapse safely.
    safe_sys_prompt = " ".join(system_prompt.splitlines()) if binary.lower().endswith((".cmd", ".bat")) else system_prompt

    cmd = [binary, "-p", "--model", model]
    if image_path is not None and image_path.exists():
        cmd.extend(["--tools", "Read", "--allowedTools", "Read"])
    elif ccfg.get("disable_tools", True):
        cmd.extend(["--tools", ""])
    cmd.extend(["--no-session-persistence", "--system-prompt", safe_sys_prompt])

    if on_partial is not None:
        cmd.extend(["--verbose", "--output-format", "stream-json", "--include-partial-messages"])
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            cwd=tempfile.gettempdir(),
            env=env,
            **_hidden_subprocess_kwargs(),
        )
        assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None
        try:
            proc.stdin.write(stdin_payload)
            proc.stdin.close()
        except Exception:
            pass
        chunks: list[str] = []
        final_result = ""
        is_err = False
        err_msg = ""
        deadline = time.monotonic() + timeout
        for raw_line in proc.stdout:
            if time.monotonic() > deadline:
                proc.kill()
                raise RuntimeError("Claude CLI timed out")
            line = raw_line.strip()
            if not line:
                continue
            try:
                evt = json.loads(line)
            except Exception:
                continue
            etype = evt.get("type")
            if etype == "stream_event":
                delta = (evt.get("event") or {}).get("delta") or {}
                if delta.get("type") == "text_delta" and delta.get("text"):
                    chunks.append(str(delta["text"]))
                    clean = _strip_streaming_tags("".join(chunks))
                    if clean:
                        try:
                            on_partial(clean)
                        except Exception:
                            pass
            elif etype == "result":
                if evt.get("is_error"):
                    is_err = True
                    err_msg = str(evt.get("result") or "Claude CLI error")
                elif evt.get("result"):
                    final_result = str(evt["result"])
        stderr_out = proc.stderr.read()
        rc = proc.wait(timeout=5)
        if rc != 0 or is_err:
            raise RuntimeError((err_msg or stderr_out or f"exit {rc}").strip()[:220])
        out = ("".join(chunks) or final_result).strip()
        if not out:
            raise RuntimeError("Claude CLI returned empty output")
        return out

    proc = subprocess.run(
        cmd,
        input=stdin_payload,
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
    *,
    image_path: Path | None = None,
    on_partial: Callable[[str], None] | None = None,
) -> str:
    binary = find_agy_binary(cfg)
    if not binary:
        raise RuntimeError("`agy` CLI binary not found")
    acfg = cfg.get("agy_cli", {})
    timeout = int(acfg.get("timeout", 45))

    has_image = image_path is not None and image_path.exists()
    parts: list[str] = []
    if system_prompt:
        rule_line = (
            f"System instructions (follow strictly; ONLY inspect the screenshot at {image_path} using read_file, do not run shell commands or edit files):"
            if has_image
            else "System instructions (follow strictly; do not run tools or shell commands):"
        )
        parts.append(f"{rule_line}\n{system_prompt}")
    if history:
        hist_lines = ["Recent conversation:"]
        for msg in history[-10:]:
            speaker = cfg.get("user_name", "User") if msg["role"] == "user" else cfg.get("name", "Capri")
            hist_lines.append(f"{speaker}: {msg['content']}")
        parts.append("\n".join(hist_lines))
    if has_image:
        parts.append(f"[Temporary screen capture: {image_path} — inspect it with read_file to answer the user concisely.]")
    parts.append(f"{cfg.get('user_name', 'User')}: {user_text}")
    full_prompt = "\n\n".join(parts)

    cmd = [
        binary,
        "--model",
        model,
        "--disable-slash-commands",
        "--output-format",
        "stream-json" if on_partial is not None else "text",
    ]
    if has_image:
        vis_settings = {
            "toolPermission": "request-review",
            "allowNonWorkspaceAccess": True,
            "permissions": {
                "allow": ["read_file"],
                "deny": ["run_command", "write_file", "edit_file"],
            },
        }
        cmd.extend(["--settings", json.dumps(vis_settings)])
    elif acfg.get("disable_tools", True):
        cmd.extend(["--settings", json.dumps({"toolPermission": "strict"})])
    cmd.extend(["-p", full_prompt])

    if on_partial is not None:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            cwd=tempfile.gettempdir(),
            **_hidden_subprocess_kwargs(),
        )
        assert proc.stdout is not None and proc.stderr is not None
        chunks: list[str] = []
        final_resp = ""
        err_msg = ""
        deadline = time.monotonic() + timeout
        for raw_line in proc.stdout:
            if time.monotonic() > deadline:
                proc.kill()
                raise RuntimeError("Antigravity CLI timed out")
            line = raw_line.strip()
            if not line:
                continue
            try:
                evt = json.loads(line)
            except Exception:
                continue
            if evt.get("event") == "step_update":
                su = evt.get("step_update") or {}
                if su.get("step_type") == "agent_response" and su.get("text_delta"):
                    chunks.append(str(su["text_delta"]))
                    clean = _strip_streaming_tags("".join(chunks))
                    if clean:
                        try:
                            on_partial(clean)
                        except Exception:
                            pass
            elif evt.get("event") == "result":
                res_obj = evt.get("result") or evt
                if isinstance(res_obj, dict):
                    if res_obj.get("error"):
                        err_msg = str(res_obj["error"])
                    elif res_obj.get("response"):
                        final_resp = str(res_obj["response"])
        stderr_out = proc.stderr.read()
        rc = proc.wait(timeout=5)
        if rc != 0 or err_msg:
            raise RuntimeError((err_msg or stderr_out or f"exit {rc}").strip()[:220])
        out = ("".join(chunks) or final_resp).strip()
        if not out:
            raise RuntimeError("Antigravity CLI returned empty output")
        return out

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
