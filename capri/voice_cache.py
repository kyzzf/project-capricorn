"""Persistent disk cache of pre-rendered Capri voice WAV clips for 0 ms instant playback."""
from __future__ import annotations

import hashlib
import shutil
from pathlib import Path
from typing import Any

from capri.config import load_config, resolve_path
from capri.i18n import LanguagePack


def _sanitize(text: str) -> str:
    cleaned = (text or "").replace("`", "").replace("*", "").replace("#", "").replace("~", "")
    return " ".join(cleaned.split()).strip()


def voice_cache_dir(cfg: dict[str, Any]) -> Path:
    base = resolve_path(cfg.get("voice_cache_dir", "models/voice_cache"))
    backend = str(cfg.get("tts", "chatterbox")).lower()
    locale = str(cfg.get("language", "en")).lower()
    return base / backend / locale


def cache_path_for(text: str, cfg: dict[str, Any]) -> Path:
    cleaned = _sanitize(text)
    digest = hashlib.sha256(cleaned.encode("utf-8")).hexdigest()[:16]
    return voice_cache_dir(cfg) / f"{digest}.wav"


def lookup_cached_wav(text: str, cfg: dict[str, Any]) -> Path | None:
    if not text or not text.strip():
        return None
    p = cache_path_for(text, cfg)
    if p.exists() and p.stat().st_size > 1000:
        return p
    return None


def store_cached_wav(text: str, cfg: dict[str, Any], source_wav: Path) -> Path:
    dest = cache_path_for(text, cfg)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if source_wav.resolve() != dest.resolve():
        shutil.copy2(source_wav, dest)
    return dest


def collect_prewarm_lines(cfg: dict[str, Any], i18n: LanguagePack | None = None) -> list[str]:
    """Collect all startup greetings, thinking cues, and fast-reply lines for pre-rendering."""
    pack = i18n or LanguagePack(
        cfg.get("app", {}).get("paths", {}).get("lang_dir", "lang"),
        cfg.get("language", "en"),
        cfg.get("fallback_language", "en"),
    )
    user_name = str(cfg.get("user_name", "Maxi"))
    seen: set[str] = set()
    lines: list[str] = []

    def _add(raw: Any) -> None:
        if isinstance(raw, list):
            for item in raw:
                _add(item)
            return
        if not isinstance(raw, str) or not raw.strip():
            return
        try:
            rendered = raw.format(user_name=user_name, name=cfg.get("name", "Capri"))
        except Exception:
            rendered = raw
        key = _sanitize(rendered)
        if key and key not in seen:
            seen.add(key)
            lines.append(rendered)

    strings = pack.export_client_bundle().get("strings") or {}
    _add((strings.get("replies") or {}).get("greeting_walk_in"))
    _add((strings.get("ui") or {}).get("peeking_screen"))
    _add(strings.get("thinking_lines"))
    fast = strings.get("fast_replies") or {}
    if isinstance(fast, dict):
        for v in fast.values():
            _add(v)
    reactions = strings.get("reactions") or {}
    if isinstance(reactions, dict):
        for v in reactions.values():
            _add(v)
    return lines


def prewarm_voice_cache(cfg: dict[str, Any] | None = None, *, force: bool = False) -> dict[str, int]:
    """Synthesize and cache any missing instant lines using the active TTS backend."""
    from capri import tts

    active_cfg = cfg or load_config()
    lines = collect_prewarm_lines(active_cfg)
    cached = 0
    generated = 0
    failed = 0

    for idx, line in enumerate(lines, 1):
        if not force and lookup_cached_wav(line, active_cfg) is not None:
            cached += 1
            continue
        dest = cache_path_for(line, active_cfg)
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            meta = tts.speak(line, active_cfg, output_path=dest, use_cache=False)
            if meta.get("ok"):
                generated += 1
                print(f"[voice-cache] ({idx}/{len(lines)}) {meta.get('backend')} {meta.get('duration')}s -> {line!r}", flush=True)
            else:
                failed += 1
        except Exception as exc:
            failed += 1
            print(f"[voice-cache] failed ({idx}/{len(lines)}) {line!r}: {exc}", flush=True)

    return {"total": len(lines), "cached": cached, "generated": generated, "failed": failed}


if __name__ == "__main__":
    stats = prewarm_voice_cache()
    print(f"[voice-cache] done: {stats}", flush=True)
