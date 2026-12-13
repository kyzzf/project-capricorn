"""Data-driven Configuration Manager — loads config/app.yaml, config/character.yaml, config/animations.yaml."""
from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


def resolve_path(rel_or_abs: str | Path) -> Path:
    path = Path(rel_or_abs).expanduser()
    return path if path.is_absolute() else (ROOT / path)


def get_env_key(name: str) -> str | None:
    value = os.getenv(name, "").strip()
    return value or None


def _read_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    with open(path, encoding="utf-8") as handle:
        return yaml.safe_load(handle) or {}


def _write_yaml(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        yaml.safe_dump(data, handle, sort_keys=False, allow_unicode=True)


def _deep_merge(base: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for k, v in patch.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def load_config(config_dir: Path | str | None = None) -> dict[str, Any]:
    """Load unified data-driven config from config/*.yaml with backwards-compatible top-level views."""
    cdir = Path(config_dir) if config_dir else (ROOT / "config")
    app = _read_yaml(cdir / "app.yaml")
    character = _read_yaml(cdir / "character.yaml")
    animations = _read_yaml(cdir / "animations.yaml")

    # Optional environment overrides
    if os.getenv("OLLAMA_HOST"):
        app.setdefault("brain", {}).setdefault("ollama", {})["url"] = os.getenv("OLLAMA_HOST", "").rstrip("/")
    if os.getenv("CAPRI_LLM_BASE_URL"):
        app.setdefault("brain", {}).setdefault("openai_compat", {})["base_url"] = os.getenv("CAPRI_LLM_BASE_URL", "").rstrip("/")
    if os.getenv("T3CODE_HOME") and not app.get("t3", {}).get("base_dir"):
        app.setdefault("t3", {})["base_dir"] = os.getenv("T3CODE_HOME", "")
    if os.getenv("CAPRI_T3_PROJECT"):
        app.setdefault("t3", {})["default_project"] = os.getenv("CAPRI_T3_PROJECT", "")
    if os.getenv("KEV_BASE_URL") and not app.get("kev", {}).get("server_url"):
        app.setdefault("kev", {})["server_url"] = os.getenv("KEV_BASE_URL", "").rstrip("/")
    if os.getenv("CAPRI_COLAB_GPU"):
        app.setdefault("colab", {})["gpu"] = os.getenv("CAPRI_COLAB_GPU", "").strip()
    if os.getenv("CAPRI_COLAB_SESSION"):
        app.setdefault("colab", {})["session_name"] = os.getenv("CAPRI_COLAB_SESSION", "").strip()
    if os.getenv("CAPRI_COLAB_AUTH"):
        app.setdefault("colab", {})["auth"] = os.getenv("CAPRI_COLAB_AUTH", "").strip().lower()
    if os.getenv("CAPRI_AIRLLM_REPO_PATH") or os.getenv("AIRLLM_LOCAL_DIR"):
        app.setdefault("airllm", {})["repo_path"] = (
            os.getenv("CAPRI_AIRLLM_REPO_PATH") or os.getenv("AIRLLM_LOCAL_DIR") or ""
        ).strip()
    if os.getenv("CAPRI_AIRLLM_URL"):
        app.setdefault("airllm", {})["remote_url"] = os.getenv("CAPRI_AIRLLM_URL", "").strip().rstrip("/")
    if os.getenv("CAPRI_AIRLLM_PYTHON"):
        app.setdefault("airllm", {})["python_path"] = os.getenv("CAPRI_AIRLLM_PYTHON", "").strip()

    brain = app.get("brain", {})
    asr_cfg = app.get("asr", {})
    tts_cfg = app.get("tts", {})
    voice_cfg = character.get("voice", {})

    # Unified config object preserving clean structured sections AND legacy flat keys for any modules/tests
    cfg: dict[str, Any] = {
        "config_dir": str(cdir),
        "app": app,
        "character": character,
        "animations": animations,
        # Convenience top-level accessors derived directly from config/*.yaml
        "language": app.get("language", "en"),
        "fallback_language": app.get("fallback_language", "en"),
        "compute_backend": str(app.get("compute_backend", "colab")).lower(),
        "colab": app.get("colab", {}),
        "name": character.get("name", "Capri"),
        "user_name": character.get("user_name", "Maxi"),
        "avatar_mode": character.get("avatar_mode", "capri_3d"),
        "communication_style": str(character.get("communication_style", "wild")),
        "communication_styles": character.get("communication_styles", {}),
        "vrm_model": character.get("vrm_model", "character_files/sample_avatar.vrm"),
        "reference_image": (character.get("reference_images") or ["character_files/capri_reference.jpg"])[0],
        "system_prompt": character.get("system_prompt", ""),
        "db_path": app.get("paths", {}).get("db", "data/capri.sqlite"),
        "history_limit": int(brain.get("history_limit", 20)),
        "llm_provider": brain.get("provider", "agy_cli"),
        "model": brain.get("model", "gemini-4-hydrogen-low"),
        "llm_fallback_provider": brain.get("fallback_provider", "claude_cli"),
        "llm_fallback_model": brain.get("fallback_model", "haiku"),
        "fast_replies_enabled": bool(brain.get("fast_replies_enabled", True)),
        "claude_cli": brain.get("claude_cli", {}),
        "agy_cli": brain.get("agy_cli", {}),
        "ollama": brain.get("ollama", {}),
        "openai_compat": brain.get("openai_compat", {}),
        "airllm": app.get("airllm", {}),
        "asr": asr_cfg.get("backend", "local"),
        "whisper": asr_cfg.get("whisper", {}),
        "tts": tts_cfg.get("backend", "kokoro"),
        "tts_fallback": tts_cfg.get("fallback", "system"),
        "tts_muted": bool(tts_cfg.get("muted", False)),
        "voice_cache_dir": str(tts_cfg.get("voice_cache_dir", "models/voice_cache")),
        "use_voice_cache": bool(tts_cfg.get("use_voice_cache", True)),
        "thinking_voice_enabled": bool(tts_cfg.get("thinking_voice_enabled", True)),
        "chatterbox": tts_cfg.get("chatterbox", {}),
        "kokoro": {
            **tts_cfg.get("kokoro", {}),
            "voice_blend": voice_cfg.get("kokoro_blend", {"af_bella": 0.45, "af_sky": 0.35, "af_nova": 0.20}),
            "speed": float(voice_cfg.get("kokoro_speed", 1.13)),
            "lang": str(voice_cfg.get("kokoro_lang", "en-us")),
        },
        "system_tts": tts_cfg.get("system_tts", {}),
        "edge": tts_cfg.get("edge", {}),
        "sovits": tts_cfg.get("sovits", {}),
        "viewer": app.get("viewer", {}),
        "vision": app.get("vision", {"enabled": True, "auto_detect": True, "max_width": 1280, "jpeg_quality": 80}),
        "kev": app.get("kev", {}),
        "overlay": app.get("overlay", {}),
        "kits": app.get("kits", {}),
        "t3": app.get("t3", {}),
    }
    return cfg


def update_config_files(updates: dict[str, Any], config_dir: Path | str | None = None) -> dict[str, Any]:
    """Persist runtime config edits cleanly back into config/app.yaml, character.yaml, or animations.yaml."""
    cdir = Path(config_dir) if config_dir else (ROOT / "config")
    if isinstance(updates.get("app"), dict):
        app = _deep_merge(_read_yaml(cdir / "app.yaml"), updates["app"])
        _write_yaml(cdir / "app.yaml", app)
    if isinstance(updates.get("character"), dict):
        char = _deep_merge(_read_yaml(cdir / "character.yaml"), updates["character"])
        _write_yaml(cdir / "character.yaml", char)
    if isinstance(updates.get("animations"), dict):
        anim = _deep_merge(_read_yaml(cdir / "animations.yaml"), updates["animations"])
        _write_yaml(cdir / "animations.yaml", anim)
    return load_config(cdir)
