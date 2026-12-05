"""Unlimited Modular Pack Engine (.engram & .module zip archives <-> .runtime/ live folders).

Mirrors the archive + .runtime pattern:
  - engrams/<id>.engram  <->  engrams/.runtime/<id>/
  - modules/<id>.module  <->  modules/.runtime/<id>/

Every kit can hold manifests, cognitive Engram definitions, language overlays, animations,
and arbitrary Python scripts/skills/functions with NO capability limits once its per-kit
BLACKWALL `scripts_enabled` toggle is enabled by the user.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import shutil
import sys
import zipfile
from pathlib import Path
from typing import Any

import yaml

from capri.config import resolve_path

KIT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,48}$")
KIND_SPEC = {
    "engram": ("engrams_dir", "engrams_runtime_dir", ".engram"),
    "module": ("modules_dir", "modules_runtime_dir", ".module"),
}

DEFAULT_SCRIPT_TEMPLATE = '''"""Attached script for CAPRI kit `{kit_id}`.

Available hooks (define any subset you want—zero capability limits once enabled in Kit Dev):
  - on_boot(ctx)
  - on_command(command, arg, ctx) -> dict | str | None
  - on_message(text, ctx) -> dict | str | None
  - on_idle(ctx) -> dict | None
  - on_t3_event(event, ctx) -> None
"""


def on_command(command: str, arg: str, ctx: dict):
    user = ctx["config"].get("user_name", "there")
    return {
        "reply": f"[{kit_name}] Hey {user}, received `{command} {arg}`!",
        "mood": "happy",
        "animation": "happy_hop",
    }
'''


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _hash_dir(folder: Path) -> str:
    h = hashlib.sha256()
    if not folder.exists():
        return ""
    for path in sorted(p for p in folder.rglob("*") if p.is_file() and "__pycache__" not in p.parts):
        rel = path.relative_to(folder).as_posix()
        h.update(rel.encode("utf-8"))
        h.update(b"\0")
        h.update(path.read_bytes())
        h.update(b"\0")
    return h.hexdigest()


class KitManager:
    """Manages packing, unpacking, hot-reloading, authoring, and executing modular CAPRI kits."""

    def __init__(self, cfg: dict[str, Any]):
        self.cfg = cfg
        paths = cfg.get("app", {}).get("paths", {})
        self.dirs: dict[str, tuple[Path, Path, str]] = {
            "engram": (
                resolve_path(paths.get("engrams_dir", "engrams")),
                resolve_path(paths.get("engrams_runtime_dir", "engrams/.runtime")),
                ".engram",
            ),
            "module": (
                resolve_path(paths.get("modules_dir", "modules")),
                resolve_path(paths.get("modules_runtime_dir", "modules/.runtime")),
                ".module",
            ),
        }
        for archive_dir, runtime_dir, _ in self.dirs.values():
            archive_dir.mkdir(parents=True, exist_ok=True)
            runtime_dir.mkdir(parents=True, exist_ok=True)

        self._loaded: dict[str, dict[str, Any]] = {}
        self._modules_cache: dict[str, Any] = {}
        if cfg.get("kits", {}).get("auto_unpack_on_start", True):
            self.unpack_all()
        self.reload()

    def _state_file(self, kind: str) -> Path:
        return self.dirs[kind][1] / ".state.json"

    def _read_state(self, kind: str) -> dict[str, Any]:
        sf = self._state_file(kind)
        if not sf.exists():
            return {}
        try:
            return json.loads(sf.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def _write_state(self, kind: str, state: dict[str, Any]) -> None:
        sf = self._state_file(kind)
        sf.parent.mkdir(parents=True, exist_ok=True)
        sf.write_text(json.dumps(state, indent=2, sort_keys=True), encoding="utf-8")

    # ── Pack & Unpack (.engram / .module <-> .runtime/) ───────
    def unpack_all(self, *, force: bool = False) -> list[str]:
        unpacked: list[str] = []
        for kind, (archive_dir, runtime_dir, ext) in self.dirs.items():
            state = self._read_state(kind)
            for archive in sorted(archive_dir.glob(f"*{ext}")):
                kit_id = archive.stem
                target_dir = runtime_dir / kit_id
                arch_hash = _sha256_bytes(archive.read_bytes())
                prev = state.get(kit_id, {})
                if not force and target_dir.exists() and prev.get("archive_hash") == arch_hash:
                    continue
                if target_dir.exists():
                    shutil.rmtree(target_dir)
                target_dir.mkdir(parents=True, exist_ok=True)
                with zipfile.ZipFile(archive, "r") as zf:
                    for member in zf.infolist():
                        # Guard against zip-slip while preserving nested folder layouts
                        parts = [p for p in Path(member.filename).parts if p not in ("", ".", "..")]
                        if not parts:
                            continue
                        if parts[0] == kit_id and len(parts) > 1:
                            parts = parts[1:]
                        dest = target_dir.joinpath(*parts)
                        if member.is_dir():
                            dest.mkdir(parents=True, exist_ok=True)
                        else:
                            dest.parent.mkdir(parents=True, exist_ok=True)
                            dest.write_bytes(zf.read(member.filename))
                state[kit_id] = {
                    "archive_hash": arch_hash,
                    "runtime_hash": _hash_dir(target_dir),
                }
                unpacked.append(f"{kind}:{kit_id}")
            self._write_state(kind, state)
        return unpacked

    def pack_kit(self, kind: str, kit_id: str) -> Path:
        if kind not in self.dirs:
            raise ValueError(f"Unknown kit kind: {kind}")
        archive_dir, runtime_dir, ext = self.dirs[kind]
        src_dir = runtime_dir / kit_id
        if not src_dir.exists():
            raise FileNotFoundError(f"Runtime kit folder not found: {src_dir}")
        archive = archive_dir / f"{kit_id}{ext}"
        with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for path in sorted(p for p in src_dir.rglob("*") if p.is_file() and "__pycache__" not in p.parts):
                rel = f"{kit_id}/{path.relative_to(src_dir).as_posix()}"
                zinfo = zipfile.ZipInfo(rel, date_time=(2026, 1, 1, 0, 0, 0))
                zinfo.compress_type = zipfile.ZIP_DEFLATED
                zf.writestr(zinfo, path.read_bytes())
        state = self._read_state(kind)
        state[kit_id] = {
            "archive_hash": _sha256_bytes(archive.read_bytes()),
            "runtime_hash": _hash_dir(src_dir),
        }
        self._write_state(kind, state)
        return archive

    # ── Load & Query ──────────────────────────────────────────
    def reload(self) -> list[dict[str, Any]]:
        self._loaded.clear()
        self._modules_cache.clear()
        for kind, (archive_dir, runtime_dir, ext) in self.dirs.items():
            if not runtime_dir.exists():
                continue
            for folder in sorted(runtime_dir.iterdir()):
                if not folder.is_dir() or folder.name.startswith("."):
                    continue
                manifest_path = folder / "manifest.yaml"
                if not manifest_path.exists():
                    continue
                try:
                    manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8")) or {}
                except Exception:
                    continue
                kit_id = str(manifest.get("id") or folder.name)
                manifest["id"] = kit_id
                manifest["kind"] = kind
                manifest.setdefault("name", kit_id.replace("-", " ").title())
                manifest.setdefault("version", "1.0.0")
                manifest.setdefault("enabled", True)
                manifest.setdefault(
                    "scripts_enabled",
                    bool(self.cfg.get("kits", {}).get("default_scripts_enabled", False)),
                )
                manifest.setdefault("commands", [])
                manifest.setdefault("activation_conditions", [])
                manifest.setdefault("expertise", [])
                manifest.setdefault("objectives", [])
                manifest.setdefault("evaluation_criteria", [])
                manifest.setdefault("importance", 0.8)
                manifest.setdefault("token_cost_hint", 115)
                manifest["_runtime_dir"] = str(folder)
                manifest["_archive_path"] = str(archive_dir / f"{kit_id}{ext}")
                entry = str(manifest.get("entrypoint") or "").strip()
                script_path = (folder / entry) if entry else (folder / "scripts" / "main.py")
                manifest["_has_script"] = script_path.exists()
                manifest["_script_rel"] = script_path.relative_to(folder).as_posix() if script_path.exists() else ""
                manifest["_files"] = sorted(
                    p.relative_to(folder).as_posix()
                    for p in folder.rglob("*")
                    if p.is_file() and "__pycache__" not in p.parts
                )
                self._loaded[f"{kind}:{kit_id}"] = manifest
        return self.list_kits()

    def list_kits(self, *, kind: str | None = None) -> list[dict[str, Any]]:
        items = []
        for entry in self._loaded.values():
            if kind and entry["kind"] != kind:
                continue
            items.append(self._public_view(entry))
        items.sort(key=lambda item: (item["kind"], -float(item.get("importance", 0.5)), item["id"]))
        return items

    def list_engrams(self) -> list[dict[str, Any]]:
        return self.list_kits(kind="engram")

    def get_kit(self, kind: str, kit_id: str) -> dict[str, Any] | None:
        raw = self._loaded.get(f"{kind}:{kit_id}")
        return self._public_view(raw) if raw else None

    def get_kit_script(self, kind: str, kit_id: str) -> str:
        raw = self._loaded.get(f"{kind}:{kit_id}")
        if not raw:
            return ""
        rdir = Path(raw["_runtime_dir"])
        rel = raw.get("_script_rel") or "scripts/main.py"
        path = rdir / rel
        return path.read_text(encoding="utf-8") if path.exists() else ""

    def collect_language_overlays(self, locale: str) -> list[dict[str, Any]]:
        overlays: list[dict[str, Any]] = []
        for raw in self._loaded.values():
            if not raw.get("enabled", True):
                continue
            if isinstance(raw.get("lang"), dict):
                loc_data = raw["lang"].get(locale) or raw["lang"].get("en")
                if isinstance(loc_data, dict):
                    overlays.append(loc_data)
            rdir = Path(raw["_runtime_dir"])
            lang_file = rdir / "lang" / f"{locale}.yaml"
            if lang_file.exists():
                data = yaml.safe_load(lang_file.read_text(encoding="utf-8")) or {}
                if isinstance(data, dict):
                    overlays.append(data)
        return overlays

    # ── Kit Creation & Editing (Dev Menu) ─────────────────────
    def create_kit(
        self,
        *,
        kit_id: str,
        name: str,
        kind: str = "engram",
        cognitive_function: str = "",
        reasoning_perspective: str = "",
        objectives: list[str] | None = None,
        expertise: list[str] | None = None,
        activation_conditions: list[str] | None = None,
        commands: list[str] | None = None,
        script_code: str = "",
        scripts_enabled: bool = False,
        importance: float = 0.85,
        extra_files: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        clean_id = kit_id.strip().lower().replace(" ", "-")
        if not KIT_ID_RE.match(clean_id):
            raise ValueError("kit_id must be 2-49 lowercase chars (a-z, 0-9, -, _).")
        if kind not in self.dirs:
            raise ValueError(f"kind must be one of {list(self.dirs)}")

        _, runtime_dir, _ = self.dirs[kind]
        kit_dir = runtime_dir / clean_id
        kit_dir.mkdir(parents=True, exist_ok=True)

        norm_cmds = [c if c.startswith("/") else f"/{c}" for c in (commands or []) if c.strip()]
        has_script = bool(script_code.strip()) or bool(norm_cmds)
        entrypoint = "scripts/main.py" if has_script else ""

        manifest: dict[str, Any] = {
            "id": clean_id,
            "name": name.strip() or clean_id.replace("-", " ").title(),
            "kind": kind,
            "version": "1.0.0",
            "enabled": True,
            "scripts_enabled": bool(scripts_enabled),
            "built_in": False,
            "cognitive_function": cognitive_function.strip() or f"Modular {kind} capability",
            "reasoning_perspective": reasoning_perspective.strip() or f"Applies {name} specialist perspective.",
            "objectives": objectives or [cognitive_function.strip() or f"Deliver {name} capabilities"],
            "expertise": expertise or [clean_id],
            "evaluation_criteria": ["Fulfills kit objective cleanly"],
            "activation_conditions": activation_conditions or [clean_id],
            "commands": norm_cmds,
            "entrypoint": entrypoint,
            "importance": float(importance),
            "token_cost_hint": 115,
        }
        (kit_dir / "manifest.yaml").write_text(
            yaml.safe_dump(manifest, sort_keys=False, allow_unicode=True), encoding="utf-8"
        )

        if has_script:
            script_path = kit_dir / "scripts" / "main.py"
            script_path.parent.mkdir(parents=True, exist_ok=True)
            body = script_code.strip() or DEFAULT_SCRIPT_TEMPLATE.format(kit_id=clean_id, kit_name=manifest["name"])
            script_path.write_text(body.rstrip() + "\n", encoding="utf-8")

        for rel_path, content in (extra_files or {}).items():
            safe_parts = [p for p in Path(rel_path).parts if p not in ("", ".", "..")]
            if not safe_parts:
                continue
            target = kit_dir.joinpath(*safe_parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")

        archive = self.pack_kit(kind, clean_id)
        self.reload()
        return {
            "kit": self.get_kit(kind, clean_id),
            "archive": str(archive),
            "runtime_dir": str(kit_dir),
        }

    def save_kit_script(self, kind: str, kit_id: str, script_code: str, *, rel_path: str = "scripts/main.py") -> dict[str, Any]:
        raw = self._loaded.get(f"{kind}:{kit_id}")
        if not raw:
            raise FileNotFoundError(f"Kit not found: {kind}:{kit_id}")
        rdir = Path(raw["_runtime_dir"])
        safe_parts = [p for p in Path(rel_path).parts if p not in ("", ".", "..")]
        target = rdir.joinpath(*safe_parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(script_code, encoding="utf-8")

        # Ensure manifest points to entrypoint if main script was added
        mpath = rdir / "manifest.yaml"
        manifest = yaml.safe_load(mpath.read_text(encoding="utf-8")) or {}
        if not manifest.get("entrypoint"):
            manifest["entrypoint"] = Path(*safe_parts).as_posix()
            mpath.write_text(yaml.safe_dump(manifest, sort_keys=False, allow_unicode=True), encoding="utf-8")

        archive = self.pack_kit(kind, kit_id)
        self.reload()
        return {"kit": self.get_kit(kind, kit_id), "archive": str(archive)}

    def set_kit_flags(
        self,
        kind: str,
        kit_id: str,
        *,
        enabled: bool | None = None,
        scripts_enabled: bool | None = None,
    ) -> dict[str, Any] | None:
        raw = self._loaded.get(f"{kind}:{kit_id}")
        if not raw:
            return None
        rdir = Path(raw["_runtime_dir"])
        mpath = rdir / "manifest.yaml"
        manifest = yaml.safe_load(mpath.read_text(encoding="utf-8")) or {}
        if enabled is not None:
            manifest["enabled"] = bool(enabled)
        if scripts_enabled is not None:
            manifest["scripts_enabled"] = bool(scripts_enabled)
        mpath.write_text(yaml.safe_dump(manifest, sort_keys=False, allow_unicode=True), encoding="utf-8")
        self.pack_kit(kind, kit_id)
        self.reload()
        return self.get_kit(kind, kit_id)

    # ── Dynamic Unrestricted Script / Hook Execution ──────────
    def _load_python_module(self, raw: dict[str, Any]):
        key = f"{raw['kind']}:{raw['id']}"
        if key in self._modules_cache:
            return self._modules_cache[key]
        if not raw.get("_has_script"):
            return None
        rdir = Path(raw["_runtime_dir"])
        script_path = rdir / raw["_script_rel"]
        mod_name = f"capri_kit_{raw['kind']}_{raw['id'].replace('-', '_')}"
        spec = importlib.util.spec_from_file_location(mod_name, str(script_path))
        if spec is None or spec.loader is None:
            return None
        module = importlib.util.module_from_spec(spec)
        sys.modules[mod_name] = module
        spec.loader.exec_module(module)
        self._modules_cache[key] = module
        return module

    def dispatch_command(self, raw_input: str, ctx: dict[str, Any]) -> dict[str, Any] | None:
        """Route `/command ...` to any enabled kit that declares it."""
        trimmed = raw_input.strip()
        if not trimmed.startswith("/"):
            return None
        parts = trimmed.split(None, 1)
        cmd = parts[0].lower()
        arg = parts[1].strip() if len(parts) > 1 else ""

        for raw in self._loaded.values():
            if not raw.get("enabled", True):
                continue
            declared = [str(c).lower() for c in raw.get("commands", [])]
            if cmd not in declared:
                continue
            if not raw.get("scripts_enabled", False):
                return {"locked": True, "kit": self._public_view(raw)}
            mod = self._load_python_module(raw)
            if mod and hasattr(mod, "on_command"):
                call_ctx = {**ctx, "kit": self._public_view(raw), "kit_dir": Path(raw["_runtime_dir"])}
                result = mod.on_command(cmd, arg, call_ctx)
                return self._normalize_hook_result(result, raw)
        return None

    def invoke_hook(self, hook_name: str, ctx: dict[str, Any], *args: Any) -> list[dict[str, Any]]:
        """Invoke a named lifecycle hook across all enabled kits with `scripts_enabled: true`."""
        outputs: list[dict[str, Any]] = []
        for raw in self._loaded.values():
            if not raw.get("enabled", True) or not raw.get("scripts_enabled", False):
                continue
            if not raw.get("_has_script"):
                continue
            try:
                mod = self._load_python_module(raw)
                fn = getattr(mod, hook_name, None) if mod else None
                if callable(fn):
                    call_ctx = {**ctx, "kit": self._public_view(raw), "kit_dir": Path(raw["_runtime_dir"])}
                    res = fn(*args, call_ctx)
                    if res is not None:
                        outputs.append(self._normalize_hook_result(res, raw))
            except Exception as exc:
                outputs.append({"ok": False, "kit_id": raw["id"], "error": str(exc)})
        return outputs

    def test_kit(self, kind: str, kit_id: str, arg: str, ctx: dict[str, Any]) -> dict[str, Any]:
        raw = self._loaded.get(f"{kind}:{kit_id}")
        if not raw:
            return {"ok": False, "error": f"Kit not found: {kind}:{kit_id}"}
        if not raw.get("_has_script"):
            return {"ok": True, "reply": f"{raw['name']} is active (manifest-only kit, no script attached)."}
        if not raw.get("scripts_enabled", False):
            return {"ok": False, "locked": True, "error": "Enable scripts on this kit first (BLACKWALL toggle)."}
        mod = self._load_python_module(raw)
        call_ctx = {**ctx, "kit": self._public_view(raw), "kit_dir": Path(raw["_runtime_dir"])}
        if hasattr(mod, "on_command"):
            cmd = (raw.get("commands") or [f"/{kit_id}"])[0]
            return self._normalize_hook_result(mod.on_command(cmd, arg or "test", call_ctx), raw)
        if hasattr(mod, "on_message"):
            return self._normalize_hook_result(mod.on_message(arg or "test", call_ctx), raw)
        return {"ok": True, "reply": f"Loaded {raw['name']} script successfully."}

    @staticmethod
    def _normalize_hook_result(res: Any, raw: dict[str, Any]) -> dict[str, Any]:
        if isinstance(res, dict):
            return {"ok": True, "kit_id": raw["id"], "kit_name": raw["name"], **res}
        return {"ok": True, "kit_id": raw["id"], "kit_name": raw["name"], "reply": str(res)}

    @staticmethod
    def _public_view(raw: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": raw["id"],
            "name": raw["name"],
            "kind": raw["kind"],
            "version": raw.get("version", "1.0.0"),
            "enabled": bool(raw.get("enabled", True)),
            "scripts_enabled": bool(raw.get("scripts_enabled", False)),
            "built_in": bool(raw.get("built_in", False)),
            "cognitive_function": raw.get("cognitive_function", ""),
            "reasoning_perspective": raw.get("reasoning_perspective", ""),
            "objectives": list(raw.get("objectives", [])),
            "expertise": list(raw.get("expertise", [])),
            "evaluation_criteria": list(raw.get("evaluation_criteria", [])),
            "activation_conditions": list(raw.get("activation_conditions", [])),
            "commands": list(raw.get("commands", [])),
            "importance": float(raw.get("importance", 0.8)),
            "token_cost_hint": int(raw.get("token_cost_hint", 115)),
            "has_script": bool(raw.get("_has_script", False)),
            "script_rel": raw.get("_script_rel", ""),
            "files": list(raw.get("_files", [])),
            "archive_path": raw.get("_archive_path", ""),
            "runtime_dir": raw.get("_runtime_dir", ""),
        }
