"""Self-contained AirLLM worker, low-RAM 4-bit stream splitter, and optional HTTP server.

CRITICAL: Keep top-level imports strictly Python standard-library ONLY (no `capri.*`,
`yaml`, `requests`, `torch`, `airllm`, etc.) so both CAPRI's `.venv` and an external
`airllm-local/.venv` Python interpreter can execute this file directly.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from contextlib import redirect_stdout
import gc
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import struct
import sys
import threading
import time
import traceback
from typing import Any, Callable
import urllib.parse

AIRLLM_EVENT_PREFIX = "__CAPRI_AIRLLM_EVENT__:"

MODEL_PRESETS: dict[str, dict[str, str]] = {
    "deepseek-r1-32b": {
        "repo_id": "deepseek-ai/DeepSeek-R1-Distill-Qwen-32B",
        "notes": "32B dense reasoning model (Qwen2.5 arch), ungated, ~18 GB in 4-bit shards",
    },
    "deepseek-r1-70b": {
        "repo_id": "deepseek-ai/DeepSeek-R1-Distill-Llama-70B",
        "notes": "70B dense reasoning model (Llama 3.3 arch), ungated, ~40 GB in 4-bit shards",
    },
    "qwen3-32b": {
        "repo_id": "Qwen/Qwen3-32B",
        "notes": "32B dense Qwen3 model, ungated, ~18 GB in 4-bit shards",
    },
    "qwen3-30b-a3b": {
        "repo_id": "Qwen/Qwen3-30B-A3B",
        "notes": "30B MoE (3B active) Qwen3 model, ungated",
    },
}

_THINK_BLOCK_RE = re.compile(r"<think>(.*?)</think>", re.DOTALL | re.IGNORECASE)
_THINK_OPEN_TAIL_RE = re.compile(r"<think>(.*)$", re.DOTALL | re.IGNORECASE)
_THINK_TAG_RE = re.compile(r"</?think>", re.IGNORECASE)


def _looks_like_airllm_repo(path: Path) -> bool:
    return (
        (path / "run_airllm.py").is_file()
        or (path / "setup_model.py").is_file()
        or (path / "models" / "shards").is_dir()
    )


def _resolve_dir(raw_path: str | Path, base_root: Path) -> Path:
    p = Path(raw_path).expanduser()
    return p if p.is_absolute() else (base_root / p)


def resolve_layout(
    repo_path: str = "",
    storage_dir: str = "models/airllm",
    base_root: Path | None = None,
) -> dict[str, Any]:
    """Return directory layout for either an `airllm-local` repo or CAPRI standalone storage."""
    root = Path(base_root) if base_root is not None else Path(__file__).resolve().parent.parent
    repo_str = (repo_path or "").strip()
    if repo_str:
        base = _resolve_dir(repo_str, root)
        return {
            "layout": "airllm_local",
            "base_dir": base,
            "hf_home": base / "models" / "hf_cache",
            "shards_root": base / "models" / "shards",
            "tmp_dir": base / "cache" / "tmp",
        }

    base = _resolve_dir((storage_dir or "models/airllm").strip() or "models/airllm", root)
    if _looks_like_airllm_repo(base):
        return {
            "layout": "airllm_local",
            "base_dir": base,
            "hf_home": base / "models" / "hf_cache",
            "shards_root": base / "models" / "shards",
            "tmp_dir": base / "cache" / "tmp",
        }
    return {
        "layout": "standalone",
        "base_dir": base,
        "hf_home": base / "hf_cache",
        "shards_root": base / "shards",
        "tmp_dir": base / "tmp",
    }


def configure_environment(layout: dict[str, Any], hf_token: str | None = None) -> None:
    """Pin Hugging Face caches and temp files inside the configured layout directories."""
    hf_home = Path(layout["hf_home"])
    shards_root = Path(layout["shards_root"])
    tmp_dir = Path(layout["tmp_dir"])
    for directory in (hf_home, shards_root, tmp_dir):
        directory.mkdir(parents=True, exist_ok=True)

    os.environ["HF_HOME"] = str(hf_home)
    os.environ["HF_HUB_CACHE"] = str(hf_home / "hub")
    os.environ["HUGGINGFACE_HUB_CACHE"] = str(hf_home / "hub")
    os.environ["HF_XET_CACHE"] = str(hf_home / "xet")
    os.environ["HF_XET_HIGH_PERFORMANCE"] = "1"
    os.environ["TMP"] = str(tmp_dir)
    os.environ["TEMP"] = str(tmp_dir)
    if hf_token:
        os.environ["HF_TOKEN"] = hf_token


def resolve_model(
    name_or_repo: str,
    shards_root: Path,
    *,
    create: bool = False,
) -> tuple[str, str, Path]:
    """Return `(hf_repo_id, slug, shard_saving_dir)` matching `airllm-local` naming."""
    raw = (name_or_repo or "").strip() or "deepseek-r1-32b"
    if raw in MODEL_PRESETS:
        repo_id = MODEL_PRESETS[raw]["repo_id"]
        slug = raw
    else:
        matched_preset = next(
            (key for key, info in MODEL_PRESETS.items() if info["repo_id"].lower() == raw.lower()),
            None,
        )
        if matched_preset:
            repo_id = MODEL_PRESETS[matched_preset]["repo_id"]
            slug = matched_preset
        elif "/" not in raw and "__" in raw:
            repo_id = raw.replace("__", "/", 1)
            slug = raw.lower()
        else:
            repo_id = raw
            slug = repo_id.replace("/", "__").lower()

    shard_dir = Path(shards_root) / slug
    if create:
        shard_dir.mkdir(parents=True, exist_ok=True)
    return repo_id, slug, shard_dir


def dir_size_gb(path: Path) -> float:
    p = Path(path)
    if not p.exists():
        return 0.0
    total = 0
    for item in p.rglob("*"):
        try:
            if item.is_file():
                total += item.stat().st_size
        except OSError:
            continue
    return round(total / (1024 ** 3), 2)


def free_disk_gb(path: Path) -> float:
    target = Path(path)
    while not target.exists() and target.parent != target:
        target = target.parent
    try:
        return round(shutil.disk_usage(target).free / (1024 ** 3), 1)
    except OSError:
        return 0.0


def scan_models(layout: dict[str, Any]) -> list[dict[str, Any]]:
    """List built-in presets and any extra custom split shard directories under `shards_root`."""
    shards_root = Path(layout["shards_root"])
    entries: list[dict[str, Any]] = []

    def _inspect_dir(shard_dir: Path) -> tuple[list[str], float]:
        if not shard_dir.is_dir():
            return [], 0.0
        variants = sorted(
            p.name for p in shard_dir.iterdir()
            if p.is_dir() and p.name.startswith("splitted_model")
        )
        if not variants:
            return [], 0.0
        return variants, dir_size_gb(shard_dir)

    for key, info in MODEL_PRESETS.items():
        shard_dir = shards_root / key
        variants, size_gb = _inspect_dir(shard_dir)
        entries.append({
            "id": key,
            "repo_id": info["repo_id"],
            "notes": info["notes"],
            "preset": True,
            "installed": len(variants) > 0,
            "variants": variants,
            "size_gb": size_gb,
            "shard_dir": str(shard_dir),
        })

    if shards_root.is_dir():
        for child in sorted(shards_root.iterdir(), key=lambda p: p.name.lower()):
            if not child.is_dir() or child.name in MODEL_PRESETS:
                continue
            variants, size_gb = _inspect_dir(child)
            if not variants:
                continue
            entries.append({
                "id": child.name,
                "repo_id": child.name.replace("__", "/", 1),
                "notes": "Custom split AirLLM model",
                "preset": False,
                "installed": True,
                "variants": variants,
                "size_gb": size_gb,
                "shard_dir": str(child),
            })

    return entries


def split_thinking(raw_text: str, *, streaming: bool = False) -> tuple[str, str]:
    """Separate `<think>...</think>` reasoning from the visible answer.

    When `streaming=True`, hides an unclosed `<think>...` tail so live bubbles
    do not flash internal chain-of-thought. When `streaming=False`, if the reply
    was truncated inside `<think>` with nothing outside it, falls back to the
    stripped body so the visible reply is never empty.
    """
    text = (raw_text or "").strip()
    if not text:
        return "", ""

    think_parts = [m.strip() for m in _THINK_BLOCK_RE.findall(text) if m.strip()]
    cleaned = _THINK_BLOCK_RE.sub("", text).strip()

    open_match = _THINK_OPEN_TAIL_RE.search(cleaned)
    if open_match:
        tail_think = open_match.group(1).strip()
        if tail_think:
            think_parts.append(tail_think)
        cleaned = _THINK_OPEN_TAIL_RE.sub("", cleaned).strip()

    # Also trim partial opening tag fragments like "<thi" when streaming live
    if streaming:
        cleaned = re.sub(r"<t(?:h(?:i(?:n(?:k)?)?)?)?$", "", cleaned, flags=re.IGNORECASE).strip()
        return "\n\n".join(think_parts), cleaned

    thinking = "\n\n".join(think_parts).strip()
    if not cleaned:
        fallback_answer = _THINK_TAG_RE.sub("", text).strip()
        return thinking, fallback_answer
    return thinking, cleaned


def patch_airllm_windows_cleanup() -> None:
    """Fix upstream `airllm.utils.remove_real_and_linked_file` on Windows."""
    import airllm.utils as airllm_utils

    def _safe_remove(to_delete: Any) -> None:
        p = Path(to_delete)
        real = Path(os.path.realpath(str(p)))
        if p.exists() or p.is_symlink():
            p.unlink()
        if real != p and real.exists():
            real.unlink()

    airllm_utils.remove_real_and_linked_file = _safe_remove


def _safetensors_dtype(dtype_name: str) -> Any:
    import torch

    mapping: dict[str, Any] = {
        "BF16": torch.bfloat16,
        "F16": torch.float16,
        "F32": torch.float32,
        "F64": torch.float64,
        "I8": torch.int8,
        "U8": torch.uint8,
        "I16": torch.int16,
        "I32": torch.int32,
        "I64": torch.int64,
        "BOOL": torch.bool,
    }
    if hasattr(torch, "float8_e4m3fn"):
        mapping["F8_E4M3"] = torch.float8_e4m3fn
    if hasattr(torch, "float8_e5m2"):
        mapping["F8_E5M2"] = torch.float8_e5m2
    if dtype_name not in mapping:
        raise ValueError(f"Unsupported safetensors dtype: {dtype_name}")
    return mapping[dtype_name]


def _read_safetensors_header(path: Path) -> tuple[int, dict[str, Any]]:
    with open(path, "rb") as fp:
        header_len = struct.unpack("<Q", fp.read(8))[0]
        header = json.loads(fp.read(header_len).decode("utf-8"))
    return 8 + header_len, header


def _read_tensors_from_shard(path: Path, keys: list[str]) -> dict[str, Any]:
    """Read only the requested tensor keys from a safetensors shard via seek+read."""
    import torch

    data_start, header = _read_safetensors_header(path)
    tensors: dict[str, Any] = {}
    with open(path, "rb") as fp:
        for key in keys:
            meta = header[key]
            start, end = meta["data_offsets"]
            fp.seek(data_start + start)
            raw = bytearray(fp.read(end - start))
            dtype = _safetensors_dtype(meta["dtype"])
            shape = tuple(meta["shape"])
            if len(raw) == 0:
                tensors[key] = torch.empty(shape, dtype=dtype)
            else:
                tensors[key] = torch.frombuffer(raw, dtype=dtype).reshape(shape)
    return tensors


def _delete_shard_and_blob(shard_path: Path) -> int:
    reclaimed = 0
    real = Path(os.path.realpath(str(shard_path)))
    if real.exists():
        reclaimed = real.stat().st_size
    if shard_path.exists() or shard_path.is_symlink():
        shard_path.unlink()
    if real != shard_path and real.exists():
        real.unlink()
    return reclaimed


def stream_split_model(
    repo_id: str,
    shard_dir: Path,
    compression: str | None,
    delete_original: bool,
    hf_token: str | None,
    progress_cb: Callable[[dict[str, Any]], None] | None = None,
) -> tuple[Path, Path]:
    """Download and split a Hugging Face model layer-by-layer with bounded RAM."""
    import huggingface_hub
    import torch
    from airllm.persist import ModelPersister
    from airllm.utils import clean_memory, compress_layer_state_dict, layer_owner

    patch_airllm_windows_cleanup()

    def _emit_progress(payload: dict[str, Any]) -> None:
        if progress_cb is not None:
            progress_cb(payload)

    splitted_dir_name = "splitted_model" + (f".{compression}" if compression else "")
    saving_path = Path(shard_dir) / splitted_dir_name
    saving_path.mkdir(parents=True, exist_ok=True)

    _emit_progress({
        "stage": "fetching_index",
        "repo_id": repo_id,
        "saving_path": str(saving_path),
        "percent": 0.0,
    })

    hf_cache_path = Path(
        huggingface_hub.snapshot_download(
            repo_id,
            token=hf_token,
            ignore_patterns=["*.safetensors", "*.bin"],
        )
    )

    index_file = hf_cache_path / "model.safetensors.index.json"
    if not index_file.exists():
        hf_cache_path = Path(
            huggingface_hub.snapshot_download(
                repo_id,
                token=hf_token,
                allow_patterns=["model.safetensors"],
            )
        )
        _, header = _read_safetensors_header(hf_cache_path / "model.safetensors")
        index = {k: "model.safetensors" for k in header.keys() if k != "__metadata__"}
    else:
        with open(index_file, "r", encoding="utf-8") as fp:
            index = json.load(fp)["weight_map"]

    layer_indices = {
        int(parts[2])
        for k in index.keys()
        if k.startswith("model.layers.")
        for parts in (k.split("."),)
        if len(parts) > 2 and parts[2].isdigit()
    }
    n_layers = len(layer_indices)
    layers = (
        ["model.embed_tokens."]
        + [f"model.layers.{i}." for i in range(n_layers)]
        + ["model.norm.", "lm_head."]
    )
    layers = [layer for layer in layers if any(k.startswith(layer) for k in index.keys())]
    owned = {layer_owner(k, layers) for k in index}
    layers = [layer for layer in layers if layer in owned]

    layer_shards: dict[str, dict[str, list[str]]] = {}
    shard_ref_count: dict[str, int] = defaultdict(int)
    persister = ModelPersister.get_model_persister()
    pending_layers: list[str] = []

    for layer in layers:
        by_shard: dict[str, list[str]] = defaultdict(list)
        for k, shard_name in index.items():
            if layer_owner(k, layers) == layer:
                by_shard[shard_name].append(k)
        layer_shards[layer] = by_shard
        if not persister.model_persist_exist(layer, saving_path):
            pending_layers.append(layer)
            for shard_name in by_shard:
                shard_ref_count[shard_name] += 1

    total_layers = len(layers)
    already_done = total_layers - len(pending_layers)

    if not pending_layers:
        size_gb = dir_size_gb(saving_path)
        free_gb = free_disk_gb(saving_path)
        _emit_progress({
            "stage": "done",
            "repo_id": repo_id,
            "completed_layers": total_layers,
            "total_layers": total_layers,
            "percent": 100.0,
            "saving_path": str(saving_path),
            "size_gb": size_gb,
            "free_gb": free_gb,
        })
        return hf_cache_path, saving_path

    def _max_shard_num(layer_name: str) -> int:
        nums = []
        for s in layer_shards[layer_name]:
            parts = s.split("-")
            if len(parts) > 1 and parts[1].isdigit():
                nums.append(int(parts[1]))
        return max(nums) if nums else 0

    pending_layers.sort(key=_max_shard_num)
    _emit_progress({
        "stage": "splitting_start",
        "repo_id": repo_id,
        "completed_layers": already_done,
        "total_layers": total_layers,
        "pending_layers": len(pending_layers),
        "percent": round((already_done / max(1, total_layers)) * 100.0, 1),
        "saving_path": str(saving_path),
    })

    completed = already_done
    for layer in pending_layers:
        by_shard = layer_shards[layer]
        layer_state_dict: dict[str, Any] = {}

        for shard_name, keys in sorted(by_shard.items()):
            local_shard = hf_cache_path / shard_name
            if not local_shard.exists():
                _emit_progress({
                    "stage": "downloading_shard",
                    "shard": shard_name,
                    "layer": layer,
                    "completed_layers": completed,
                    "total_layers": total_layers,
                    "percent": round((completed / max(1, total_layers)) * 100.0, 1),
                })
                huggingface_hub.snapshot_download(
                    repo_id,
                    allow_patterns=[shard_name],
                    token=hf_token,
                )
            layer_state_dict.update(_read_tensors_from_shard(local_shard, keys))

        if compression:
            layer_state_dict = compress_layer_state_dict(layer_state_dict, compression)

        persister.persist_model(layer_state_dict, layer, saving_path)
        del layer_state_dict
        clean_memory()
        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()

        completed += 1
        _emit_progress({
            "stage": "layer_split",
            "layer": layer,
            "completed_layers": completed,
            "total_layers": total_layers,
            "percent": round((completed / max(1, total_layers)) * 100.0, 1),
        })

        for shard_name in by_shard:
            shard_ref_count[shard_name] -= 1
            if delete_original and shard_ref_count[shard_name] == 0:
                local_shard = hf_cache_path / shard_name
                reclaimed = _delete_shard_and_blob(local_shard)
                if reclaimed:
                    _emit_progress({
                        "stage": "reclaimed_shard",
                        "shard": shard_name,
                        "reclaimed_gb": round(reclaimed / (1024 ** 3), 2),
                        "completed_layers": completed,
                        "total_layers": total_layers,
                        "percent": round((completed / max(1, total_layers)) * 100.0, 1),
                    })

    _emit_progress({
        "stage": "done",
        "repo_id": repo_id,
        "completed_layers": completed,
        "total_layers": total_layers,
        "percent": 100.0,
        "saving_path": str(saving_path),
        "size_gb": dir_size_gb(saving_path),
        "free_gb": free_disk_gb(saving_path),
    })
    return hf_cache_path, saving_path


def probe_env(layout: dict[str, Any]) -> dict[str, Any]:
    """Inspect available AirLLM Python packages, GPU/CUDA state, and installed shard presets."""
    pkgs = ["airllm", "torch", "transformers", "bitsandbytes", "huggingface_hub"]
    packages = {pkg: (importlib.util.find_spec(pkg) is not None) for pkg in pkgs}

    cuda_available = False
    device_name = "cpu"
    vram_total_gb = 0.0
    if packages["torch"]:
        try:
            import torch

            cuda_available = bool(torch.cuda.is_available())
            if cuda_available:
                device_name = str(torch.cuda.get_device_name(0))
                props = torch.cuda.get_device_properties(0)
                vram_total_gb = round(getattr(props, "total_memory", 0) / (1024 ** 3), 2)
        except Exception:
            pass

    models = scan_models(layout)
    shards_root = Path(layout["shards_root"])
    return {
        "ok": True,
        "python": sys.executable,
        "layout": layout["layout"],
        "base_dir": str(layout["base_dir"]),
        "shards_root": str(shards_root),
        "free_gb": free_disk_gb(shards_root),
        "packages": packages,
        "airllm_installed": bool(packages["airllm"] and packages["torch"] and packages["transformers"]),
        "cuda_available": cuda_available,
        "device_name": device_name,
        "vram_total_gb": vram_total_gb,
        "models": models,
    }


class AirLLMRuntime:
    """In-process AirLLM model holder supporting warm generation, streaming, and VRAM cleanup."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.model: Any = None
        self.model_id: str = ""
        self.repo_id: str = ""
        self.shard_dir: str = ""
        self.compression: str | None = None
        self.max_seq_len: int = 1024
        self.low_vram: bool = False
        self.profile: bool = False
        self.loaded_at: float | None = None

    def state_dict(self) -> dict[str, Any]:
        with self._lock:
            return {
                "loaded": self.model is not None,
                "model": self.model_id,
                "repo_id": self.repo_id,
                "shard_dir": self.shard_dir,
                "compression": self.compression or "none",
                "max_seq_len": self.max_seq_len,
                "low_vram": self.low_vram,
                "profile": self.profile,
                "loaded_at": self.loaded_at,
            }

    def load(
        self,
        model_name: str,
        layout: dict[str, Any],
        *,
        compression: str | None = "4bit",
        max_seq_len: int = 1024,
        low_vram: bool = False,
        profile: bool = False,
        delete_original: bool = True,
        hf_token: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            configure_environment(layout, hf_token=hf_token)
            repo_id, slug, shard_dir = resolve_model(model_name, Path(layout["shards_root"]), create=True)
            norm_comp = None if str(compression or "").lower() in ("", "none") else str(compression)

            if (
                self.model is not None
                and self.model_id == slug
                and self.repo_id == repo_id
                and self.compression == norm_comp
                and self.max_seq_len == int(max_seq_len)
                and self.low_vram == bool(low_vram)
            ):
                return {"ok": True, "already_loaded": True, **self.state_dict()}

            self.unload()

            from airllm import AutoModel

            patch_airllm_windows_cleanup()
            t0 = time.perf_counter()
            self.model = AutoModel.from_pretrained(
                repo_id,
                compression=norm_comp,
                layer_shards_saving_path=str(shard_dir),
                max_seq_len=int(max_seq_len),
                profiling_mode=bool(profile),
                delete_original=bool(delete_original),
                clean_memory_per_layer=bool(low_vram),
                hf_token=hf_token,
            )
            elapsed = round(time.perf_counter() - t0, 2)
            self.model_id = slug
            self.repo_id = repo_id
            self.shard_dir = str(shard_dir)
            self.compression = norm_comp
            self.max_seq_len = int(max_seq_len)
            self.low_vram = bool(low_vram)
            self.profile = bool(profile)
            self.loaded_at = time.time()
            return {"ok": True, "load_seconds": elapsed, **self.state_dict()}

    def unload(self) -> dict[str, Any]:
        with self._lock:
            was_loaded = self.model is not None
            self.model = None
            self.model_id = ""
            self.repo_id = ""
            self.shard_dir = ""
            self.compression = None
            self.loaded_at = None
            gc.collect()
            try:
                import torch

                if torch.cuda.is_available():
                    torch.cuda.empty_cache()
            except Exception:
                pass
            return {"ok": True, "unloaded": was_loaded}

    def generate(
        self,
        messages: list[dict[str, str]],
        *,
        max_new_tokens: int = 256,
        on_token: Callable[[str], None] | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            if self.model is None:
                raise RuntimeError("No AirLLM model is currently loaded.")

            import torch

            tokenizer = self.model.tokenizer
            has_chat_tmpl = hasattr(tokenizer, "apply_chat_template") and getattr(tokenizer, "chat_template", None)
            if has_chat_tmpl:
                inputs = tokenizer.apply_chat_template(
                    messages,
                    add_generation_prompt=True,
                    return_tensors="pt",
                    return_dict=True,
                )
            else:
                prompt = "\n".join(
                    f"{m.get('role', 'user').upper()}: {m.get('content', '')}"
                    for m in messages
                ) + "\nASSISTANT:"
                inputs = tokenizer(prompt, return_tensors="pt")

            device = getattr(self.model, "device", "cpu")
            input_ids = inputs["input_ids"].to(device)
            attention_mask = inputs.get("attention_mask")
            if attention_mask is not None:
                attention_mask = attention_mask.to(device)

            streamer = None
            if on_token is not None:
                try:
                    from transformers import TextStreamer

                    class _CallbackStreamer(TextStreamer):
                        def on_finalized_text(self, text: str, stream_end: bool = False) -> None:
                            if text:
                                on_token(text)

                    streamer = _CallbackStreamer(tokenizer, skip_prompt=True, skip_special_tokens=True)
                except Exception:
                    streamer = None

            if torch.cuda.is_available():
                torch.cuda.reset_peak_memory_stats()

            t0 = time.perf_counter()
            with torch.no_grad():
                output = self.model.generate(
                    input_ids=input_ids,
                    attention_mask=attention_mask,
                    max_new_tokens=int(max_new_tokens),
                    use_cache=True,
                    streamer=streamer,
                )
            elapsed = max(0.001, time.perf_counter() - t0)

            sequences = output.sequences if hasattr(output, "sequences") else output
            new_tokens = sequences[0][input_ids.shape[1]:]
            raw_reply = tokenizer.decode(new_tokens, skip_special_tokens=True)
            thinking, reply = split_thinking(raw_reply, streaming=False)
            n_tokens = int(len(new_tokens))
            peak_gb = (
                round(torch.cuda.max_memory_allocated() / (1024 ** 3), 2)
                if torch.cuda.is_available()
                else 0.0
            )
            return {
                "ok": True,
                "model": self.model_id or self.repo_id,
                "repo_id": self.repo_id,
                "raw_reply": raw_reply,
                "thinking": thinking,
                "reply": reply,
                "tokens": n_tokens,
                "elapsed": round(elapsed, 2),
                "sec_per_tok": round(elapsed / max(n_tokens, 1), 3),
                "peak_vram_gb": peak_gb,
            }


def _emit(proto_out: Any, payload: dict[str, Any]) -> None:
    proto_out.write(f"{AIRLLM_EVENT_PREFIX}{json.dumps(payload, ensure_ascii=False)}\n")
    proto_out.flush()


def _run_stdio_loop(runtime: AirLLMRuntime, layout: dict[str, Any], proto_out: Any) -> int:
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        req_id = ""
        op = ""
        try:
            req = json.loads(line)
            req_id = str(req.get("id", ""))
            op = str(req.get("op", "")).lower()

            if op == "ping":
                _emit(proto_out, {"id": req_id, "type": "response", "op": "ping", "ok": True, **runtime.state_dict()})
                continue

            if op == "probe":
                with redirect_stdout(sys.stderr):
                    info = probe_env(layout)
                _emit(proto_out, {"id": req_id, "type": "response", "op": "probe", "ok": True, "data": info})
                continue

            if op == "models":
                _emit(proto_out, {
                    "id": req_id,
                    "type": "response",
                    "op": "models",
                    "ok": True,
                    "models": scan_models(layout),
                })
                continue

            if op == "load":
                with redirect_stdout(sys.stderr):
                    res = runtime.load(
                        str(req.get("model", "deepseek-r1-32b")),
                        layout,
                        compression=req.get("compression", "4bit"),
                        max_seq_len=int(req.get("max_seq_len", 1024)),
                        low_vram=bool(req.get("low_vram", False)),
                        profile=bool(req.get("profile", False)),
                        delete_original=bool(req.get("delete_original", True)),
                        hf_token=req.get("hf_token") or os.environ.get("HF_TOKEN"),
                    )
                _emit(proto_out, {"id": req_id, "type": "response", "op": "load", **res})
                continue

            if op == "unload":
                with redirect_stdout(sys.stderr):
                    res = runtime.unload()
                _emit(proto_out, {"id": req_id, "type": "response", "op": "unload", **res})
                continue

            if op == "generate":
                def _on_token(chunk: str) -> None:
                    _emit(proto_out, {"id": req_id, "type": "token", "chunk": chunk})

                with redirect_stdout(sys.stderr):
                    res = runtime.generate(
                        list(req.get("messages") or []),
                        max_new_tokens=int(req.get("max_new_tokens", 256)),
                        on_token=_on_token,
                    )
                _emit(proto_out, {"id": req_id, "type": "response", "op": "generate", **res})
                continue

            if op == "shutdown":
                with redirect_stdout(sys.stderr):
                    runtime.unload()
                _emit(proto_out, {"id": req_id, "type": "response", "op": "shutdown", "ok": True})
                break

            _emit(proto_out, {"id": req_id, "type": "response", "op": op, "ok": False, "error": f"Unknown op: {op}"})
        except Exception as exc:
            _emit(proto_out, {
                "id": req_id,
                "type": "response",
                "op": op,
                "ok": False,
                "error": str(exc),
                "traceback": traceback.format_exc(limit=4),
            })
    return 0


def make_http_server(
    host: str,
    port: int,
    *,
    runtime: AirLLMRuntime,
    layout: dict[str, Any],
    api_key: str | None = None,
) -> ThreadingHTTPServer:
    """Create a stdlib HTTP server exposing AirLLM lifecycle, generation, and OpenAI-compat routes."""
    expected_key = (api_key if api_key is not None else os.environ.get("AIRLLM_API_KEY", "")).strip()

    class _Handler(BaseHTTPRequestHandler):
        def _authorized(self) -> bool:
            if not expected_key:
                return True
            auth = self.headers.get("Authorization", "")
            if auth.startswith("Bearer "):
                return auth[7:].strip() == expected_key
            return False

        def _send_json(self, payload: Any, status: int = 200) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0") or "0")
            if length <= 0:
                return {}
            return json.loads(self.rfile.read(length).decode("utf-8"))

        def do_GET(self) -> None:
            if not self._authorized():
                return self._send_json({"ok": False, "error": "Unauthorized"}, status=401)
            path = urllib.parse.urlparse(self.path).path
            if path == "/health":
                probe = probe_env(layout)
                return self._send_json({**probe, **runtime.state_dict()})
            if path == "/models":
                return self._send_json({"ok": True, "models": scan_models(layout), **runtime.state_dict()})
            return self._send_json({"ok": False, "error": f"Unknown endpoint: {path}"}, status=404)

        def do_POST(self) -> None:
            if not self._authorized():
                return self._send_json({"ok": False, "error": "Unauthorized"}, status=401)
            path = urllib.parse.urlparse(self.path).path
            try:
                body = self._read_json()
                if path == "/load":
                    res = runtime.load(
                        str(body.get("model", "deepseek-r1-32b")),
                        layout,
                        compression=body.get("compression", "4bit"),
                        max_seq_len=int(body.get("max_seq_len", 1024)),
                        low_vram=bool(body.get("low_vram", False)),
                        profile=bool(body.get("profile", False)),
                        delete_original=bool(body.get("delete_original", True)),
                        hf_token=body.get("hf_token") or os.environ.get("HF_TOKEN"),
                    )
                    return self._send_json(res)

                if path == "/unload":
                    return self._send_json(runtime.unload())

                if path == "/generate":
                    messages = list(body.get("messages") or [])
                    max_new_tokens = int(body.get("max_new_tokens", 256))
                    if body.get("stream"):
                        self.send_response(200)
                        self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
                        self.send_header("Cache-Control", "no-store")
                        self.end_headers()

                        def _stream_chunk(chunk: str) -> None:
                            line = json.dumps({"type": "token", "chunk": chunk}, ensure_ascii=False) + "\n"
                            self.wfile.write(line.encode("utf-8"))
                            self.wfile.flush()

                        res = runtime.generate(messages, max_new_tokens=max_new_tokens, on_token=_stream_chunk)
                        done_line = json.dumps({"type": "done", **res}, ensure_ascii=False) + "\n"
                        self.wfile.write(done_line.encode("utf-8"))
                        self.wfile.flush()
                        return
                    return self._send_json(runtime.generate(messages, max_new_tokens=max_new_tokens))

                if path == "/v1/chat/completions":
                    messages = list(body.get("messages") or [])
                    max_tokens = int(body.get("max_tokens", body.get("max_new_tokens", 256)))
                    res = runtime.generate(messages, max_new_tokens=max_tokens)
                    return self._send_json({
                        "id": f"airllm-{int(time.time())}",
                        "object": "chat.completion",
                        "model": res.get("model"),
                        "choices": [{
                            "index": 0,
                            "message": {"role": "assistant", "content": res.get("reply", "")},
                            "finish_reason": "stop",
                        }],
                        "usage": {"completion_tokens": res.get("tokens", 0)},
                        "airllm": res,
                    })

                return self._send_json({"ok": False, "error": f"Unknown endpoint: {path}"}, status=404)
            except Exception as exc:
                return self._send_json({"ok": False, "error": str(exc)}, status=500)

        def log_message(self, format: str, *args: Any) -> None:
            return

    return ThreadingHTTPServer((host, port), _Handler)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CAPRI AirLLM worker, 4-bit stream splitter, and HTTP server.")
    parser.add_argument("--repo-path", default="", help="Optional path to an existing `airllm-local` repo")
    parser.add_argument("--storage-dir", default="models/airllm", help="Standalone storage root when no repo path is set")
    parser.add_argument("--probe", action="store_true", help="Inspect AirLLM packages, GPU, and shards, then exit")
    parser.add_argument("--prepare", action="store_true", help="Stream-split a Hugging Face model into AirLLM shards")
    parser.add_argument("--stdio", action="store_true", help="Run persistent JSON-lines worker over stdin/stdout")
    parser.add_argument("--serve", action="store_true", help="Run lightweight HTTP server for remote CAPRI clients")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8099)
    parser.add_argument("--model", default="deepseek-r1-32b")
    parser.add_argument("--compression", choices=["4bit", "8bit", "none"], default="4bit")
    parser.add_argument("--keep-original", action="store_true")
    parser.add_argument("--hf-token", default=os.environ.get("HF_TOKEN", ""))
    args = parser.parse_args(argv)

    proto_out = sys.stdout
    layout = resolve_layout(repo_path=args.repo_path, storage_dir=args.storage_dir)

    if args.probe:
        with redirect_stdout(sys.stderr):
            info = probe_env(layout)
        _emit(proto_out, {"type": "probe", **info})
        return 0

    if args.prepare:
        configure_environment(layout, hf_token=args.hf_token or None)
        repo_id, _, shard_dir = resolve_model(args.model, Path(layout["shards_root"]), create=True)
        compression = None if args.compression == "none" else args.compression
        try:
            with redirect_stdout(sys.stderr):
                stream_split_model(
                    repo_id=repo_id,
                    shard_dir=shard_dir,
                    compression=compression,
                    delete_original=not args.keep_original,
                    hf_token=args.hf_token or None,
                    progress_cb=lambda ev: _emit(proto_out, {"type": "progress", **ev}),
                )
            return 0
        except Exception as exc:
            _emit(proto_out, {"type": "error", "ok": False, "error": str(exc)})
            return 1

    runtime = AirLLMRuntime()

    if args.stdio:
        return _run_stdio_loop(runtime, layout, proto_out)

    if args.serve:
        configure_environment(layout, hf_token=args.hf_token or None)
        server = make_http_server(args.host, args.port, runtime=runtime, layout=layout)
        print(f"[airllm-worker] HTTP server listening on http://{args.host}:{server.server_address[1]} (layout={layout['layout']})", file=sys.stderr, flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()
            runtime.unload()
        return 0

    parser.error("Specify one of --probe, --prepare, --stdio, or --serve")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
