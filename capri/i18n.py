"""Data-driven Language / i18n Manager — loads lang/<locale>.yaml with zero hardcoded user strings."""
from __future__ import annotations

import random
from pathlib import Path
from typing import Any

import yaml

from capri.config import resolve_path


class LanguagePack:
    """Loads locale YAML packs, resolves dotted keys with formatting, and supports hot-switching."""

    def __init__(self, lang_dir: Path | str, locale: str = "en", fallback_locale: str = "en"):
        self.lang_dir = resolve_path(lang_dir)
        self.locale = locale
        self.fallback_locale = fallback_locale
        self._primary: dict[str, Any] = {}
        self._fallback: dict[str, Any] = {}
        self.reload(locale)

    def available_locales(self) -> list[dict[str, str]]:
        locales: list[dict[str, str]] = []
        if not self.lang_dir.exists():
            return locales
        for path in sorted(self.lang_dir.glob("*.yaml")):
            data = self._load_file(path)
            meta = data.get("meta", {})
            locales.append({
                "locale": str(meta.get("locale") or path.stem),
                "label": str(meta.get("label") or path.stem),
            })
        return locales

    @staticmethod
    def _load_file(path: Path) -> dict[str, Any]:
        if not path.exists():
            return {}
        with open(path, encoding="utf-8") as handle:
            return yaml.safe_load(handle) or {}

    def reload(self, locale: str | None = None) -> None:
        if locale:
            self.locale = locale
        self._fallback = self._load_file(self.lang_dir / f"{self.fallback_locale}.yaml")
        self._primary = self._load_file(self.lang_dir / f"{self.locale}.yaml") if self.locale != self.fallback_locale else self._fallback

    def merge_overlay(self, overlay: dict[str, Any]) -> None:
        """Allow modular .engram / .module kits to contribute their own language keys at runtime."""
        if not overlay:
            return
        self._deep_update(self._primary, overlay)

    @classmethod
    def _deep_update(cls, target: dict[str, Any], patch: dict[str, Any]) -> None:
        for key, val in patch.items():
            if isinstance(val, dict) and isinstance(target.get(key), dict):
                cls._deep_update(target[key], val)
            else:
                target[key] = val

    def _lookup(self, source: dict[str, Any], key: str) -> Any:
        node: Any = source
        for part in key.split("."):
            if not isinstance(node, dict) or part not in node:
                return None
            node = node[part]
        return node

    def get(self, key: str, default: Any = None) -> Any:
        val = self._lookup(self._primary, key)
        if val is None:
            val = self._lookup(self._fallback, key)
        return default if val is None else val

    def t(self, key: str, **kwargs: Any) -> str:
        val = self.get(key, default=key)
        if isinstance(val, list):
            val = random.choice(val) if val else key
        text = str(val)
        if kwargs:
            try:
                return text.format(**kwargs)
            except Exception:
                return text
        return text

    def export_client_bundle(self) -> dict[str, Any]:
        """Return full merged UI/reactions dictionary so frontend JS has zero hardcoded copy."""
        merged = dict(self._fallback)
        self._deep_update(merged, self._primary)
        return {
            "locale": self.locale,
            "available": self.available_locales(),
            "strings": merged,
        }
