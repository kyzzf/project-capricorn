"""Loads character_config.yaml, .env overrides, and resolves local paths."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


def load_config(config_path: Path | str | None = None) -> dict[str, Any]:
    path = Path(config_path) if config_path else ROOT / "character_config.yaml"
    with open(path, encoding="utf-8") as handle:
        cfg = yaml.safe_load(handle) or {}

    # Optional environment overrides (keep secrets out of YAML)
    ollama_host = os.getenv("OLLAMA_HOST")
    if ollama_host:
        cfg.setdefault("ollama", {})["url"] = ollama_host.rstrip("/")

    compat_url = os.getenv("CAPRI_LLM_BASE_URL")
    if compat_url:
        cfg.setdefault("openai_compat", {})["base_url"] = compat_url.rstrip("/")

    t3_home = os.getenv("T3CODE_HOME")
    if t3_home and not cfg.get("t3", {}).get("base_dir"):
        cfg.setdefault("t3", {})["base_dir"] = t3_home

    return cfg


def resolve_path(rel_or_abs: str | Path) -> Path:
    path = Path(rel_or_abs).expanduser()
    return path if path.is_absolute() else (ROOT / path)


def get_env_key(name: str) -> str | None:
    value = os.getenv(name, "").strip()
    return value or None
