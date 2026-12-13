"""CAPRI AirLLM Bridge — manages local worker processes, 4-bit stream splitting, and remote AirLLM servers.

Integrates `kyzzf/airllm-local` directly into Project Capricorn (CAPRI) with:
  1. Zero heavy-ML bloat in CAPRI's core `.venv` by running `capri/airllm_worker.py` in either
     an existing `airllm-local/.venv` Python or CAPRI's own optional `[airllm]` environment.
  2. Persistent `--stdio` worker subprocess for warm model state, token streaming, and clean
     VRAM release on Disconnect / exit.
  3. Asynchronous low-RAM 4-bit safetensors layer stream-splitting (`--prepare`).
  4. Optional remote HTTP client (`mode: "remote"`) to connect CAPRI on one machine (e.g. macOS)
     to `airllm-worker --serve` running on a GPU host (e.g. Windows RTX 3080).
"""
from __future__ import annotations

import atexit
from collections import deque
import copy
import importlib.util
import json
import os
from pathlib import Path
import platform
import queue
import subprocess
import sys
import threading
import time
from typing import Any, Callable
import uuid

import requests

from capri.airllm_worker import (
    AIRLLM_EVENT_PREFIX,
    MODEL_PRESETS,
    resolve_layout,
    scan_models,
    split_thinking,
)
from capri.config import ROOT, get_env_key, resolve_path

WORKER_SCRIPT = Path(__file__).resolve().parent / "airllm_worker.py"

DEFAULT_AIRLLM_CONFIG: dict[str, Any] = {
    "mode": "local",  # local | remote
    "repo_path": "",
    "storage_dir": "models/airllm",
    "python_path": "",
    "remote_url": "",
    "api_key_env": "AIRLLM_API_KEY",
    "hf_token_env": "HF_TOKEN",
    "model": "deepseek-r1-32b",
    "compression": "4bit",  # 4bit | 8bit | none
    "max_new_tokens": 256,
    "max_seq_len": 1024,
    "low_vram": False,
    "profile": False,
    "delete_original": True,
    "strip_thinking": True,
    "auto_connect": False,
    "timeout": 300,
}

_bridge_lock = threading.Lock()
_bridge_instance: AirLLMBridge | None = None
_atexit_registered = False


def get_airllm_cfg(cfg: dict[str, Any] | None) -> dict[str, Any]:
    raw = (cfg or {}).get("airllm") or {}
    merged = copy.deepcopy(DEFAULT_AIRLLM_CONFIG)
    for k, v in raw.items():
        merged[k] = copy.deepcopy(v)
    return merged


def _hidden_subprocess_kwargs() -> dict[str, Any]:
    if platform.system() == "Windows":
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        if flags:
            return {"creationflags": flags}
    return {}


def _looks_like_airllm_repo(path: Path) -> bool:
    return (
        (path / "run_airllm.py").is_file()
        or (path / "setup_model.py").is_file()
        or (path / "models" / "shards").is_dir()
    )


def _auto_detect_repo_path() -> str:
    env_dir = os.getenv("AIRLLM_LOCAL_DIR", "").strip()
    if env_dir:
        return str(Path(env_dir).expanduser())
    candidates = [
        ROOT.parent / "airllm-local",
        Path.home() / "airllm-local",
    ]
    if platform.system() == "Windows":
        candidates.append(Path("M:/airllm-local"))
    for cand in candidates:
        try:
            if cand.is_dir() and _looks_like_airllm_repo(cand):
                return str(cand)
        except OSError:
            continue
    return ""


def _resolve_python_path(explicit_python: str, repo_path: str) -> str:
    if explicit_python:
        p = Path(explicit_python).expanduser()
        return str(p if p.is_absolute() else (ROOT / p))
    if repo_path:
        rp = Path(repo_path).expanduser()
        if not rp.is_absolute():
            rp = ROOT / rp
        for venv_py in (
            rp / ".venv" / "Scripts" / "python.exe",
            rp / ".venv" / "bin" / "python",
            rp / ".venv" / "bin" / "python3",
        ):
            if venv_py.is_file():
                return str(venv_py)
    return sys.executable


class AirLLMBridge:
    """Lifecycle, shard management, and inference bridge for `airllm-local`."""

    def __init__(self, cfg: dict[str, Any]):
        self._lock = threading.RLock()
        self._write_lock = threading.Lock()
        self._gen_lock = threading.Lock()

        self._proc: subprocess.Popen[str] | None = None
        self._stdout_thread: threading.Thread | None = None
        self._stderr_thread: threading.Thread | None = None
        self._pending: dict[str, queue.Queue[dict[str, Any]]] = {}

        self._prepare_proc: subprocess.Popen[str] | None = None
        self._prepare_thread: threading.Thread | None = None
        self._prepare_job: dict[str, Any] = {
            "running": False,
            "model": "",
            "compression": "4bit",
            "stage": "idle",
            "percent": 0.0,
            "completed_layers": 0,
            "total_layers": 0,
            "shard": "",
            "error": None,
            "saving_path": "",
            "size_gb": 0.0,
            "started_at": None,
            "finished_at": None,
        }

        self._connected: bool = False
        self._loading: bool = False
        self._loading_model: str = ""
        self._active_model: str = ""
        self._active_repo_id: str = ""
        self._active_compression: str = ""

        self._probed_info: dict[str, Any] | None = None
        self._models: list[dict[str, Any]] = []
        self._last_error: str | None = None
        self._recent_jobs: deque[dict[str, Any]] = deque(maxlen=12)
        self._worker_logs: deque[str] = deque(maxlen=40)

        self.refresh_config(cfg)

    def refresh_config(self, cfg: dict[str, Any]) -> None:
        with self._lock:
            self.cfg = cfg
            self.acfg = get_airllm_cfg(cfg)
            self.mode: str = str(self.acfg.get("mode", "local") or "local").strip().lower()
            if self.mode not in ("local", "remote"):
                self.mode = "local"
            configured_repo = str(self.acfg.get("repo_path", "") or "").strip()
            self.repo_path: str = (
                str(resolve_path(configured_repo))
                if configured_repo
                else _auto_detect_repo_path()
            )
            self.storage_dir: str = str(self.acfg.get("storage_dir", "models/airllm") or "models/airllm").strip()
            self.explicit_python_path: str = str(self.acfg.get("python_path", "") or "").strip()
            self.python_path: str = _resolve_python_path(self.explicit_python_path, self.repo_path)
            self.remote_url: str = str(self.acfg.get("remote_url", "") or "").strip().rstrip("/")
            self.api_key_env: str = str(self.acfg.get("api_key_env", "AIRLLM_API_KEY") or "AIRLLM_API_KEY").strip()
            self.hf_token_env: str = str(self.acfg.get("hf_token_env", "HF_TOKEN") or "HF_TOKEN").strip()
            self.model: str = str(self.acfg.get("model", "deepseek-r1-32b") or "deepseek-r1-32b").strip()
            self.compression: str = str(self.acfg.get("compression", "4bit") or "4bit").strip().lower()
            if self.compression not in ("4bit", "8bit", "none"):
                self.compression = "4bit"
            self.max_new_tokens: int = int(self.acfg.get("max_new_tokens", 256))
            self.max_seq_len: int = int(self.acfg.get("max_seq_len", 1024))
            self.low_vram: bool = bool(self.acfg.get("low_vram", False))
            self.profile: bool = bool(self.acfg.get("profile", False))
            self.delete_original: bool = bool(self.acfg.get("delete_original", True))
            self.strip_thinking: bool = bool(self.acfg.get("strip_thinking", True))
            self.auto_connect: bool = bool(self.acfg.get("auto_connect", False))
            self.timeout: int = int(self.acfg.get("timeout", 300))

            self.layout: dict[str, Any] = resolve_layout(
                repo_path=self.repo_path,
                storage_dir=self.storage_dir,
                base_root=ROOT,
            )
            if self.mode == "local" or not self._models:
                self._models = scan_models(self.layout)

    def _hf_token(self) -> str | None:
        return get_env_key(self.hf_token_env) or get_env_key("HF_TOKEN")

    def _remote_headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        token = get_env_key(self.api_key_env)
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return headers

    def _record_job(self, kind: str, ok: bool, latency_ms: float, detail: str = "") -> None:
        with self._lock:
            self._recent_jobs.appendleft({
                "kind": kind,
                "ok": ok,
                "latency_ms": round(latency_ms, 1),
                "detail": str(detail)[:160],
                "ts": round(time.time(), 2),
            })

    def _log_worker(self, line: str) -> None:
        clean = (line or "").rstrip()
        if clean:
            with self._lock:
                self._worker_logs.append(clean[:300])

    def _worker_cmd(self, extra_args: list[str]) -> list[str]:
        cmd = [self.python_path, str(WORKER_SCRIPT)]
        if self.repo_path:
            cmd.extend(["--repo-path", self.repo_path])
        if self.storage_dir:
            cmd.extend(["--storage-dir", self.storage_dir])
        cmd.extend(extra_args)
        return cmd

    def _worker_env(self) -> dict[str, str]:
        env = dict(os.environ)
        hf_token = self._hf_token()
        if hf_token:
            env["HF_TOKEN"] = hf_token
        return env

    def _serve_command(self) -> str:
        py_name = Path(self.python_path).name if self.python_path else "python"
        cmd = f"{py_name} -m capri.airllm_worker --serve --host 0.0.0.0 --port 8099"
        if self.repo_path:
            cmd += f' --repo-path "{self.repo_path}"'
        return cmd

    def _is_airllm_installed_fast(self) -> bool:
        if self._probed_info is not None:
            return bool(self._probed_info.get("airllm_installed"))
        if Path(self.python_path).resolve() == Path(sys.executable).resolve():
            return (
                importlib.util.find_spec("airllm") is not None
                and importlib.util.find_spec("torch") is not None
                and importlib.util.find_spec("transformers") is not None
            )
        if self.repo_path and _looks_like_airllm_repo(Path(self.repo_path)):
            return True
        return False

    def summary(self) -> dict[str, Any]:
        """Non-blocking snapshot for `/api/state` and the Console AirLLM tab."""
        with self._lock:
            if self.mode == "local":
                self._models = scan_models(self.layout)
            probe = self._probed_info or {}
            airllm_installed = self._is_airllm_installed_fast()
            free_gb = probe.get("free_gb")
            if free_gb is None:
                from capri.airllm_worker import free_disk_gb

                free_gb = free_disk_gb(Path(self.layout["shards_root"]))

            return {
                "mode": self.mode,
                "repo_path": self.repo_path,
                "storage_dir": self.storage_dir,
                "python_path": self.python_path,
                "remote_url": self.remote_url,
                "api_key_env": self.api_key_env,
                "hf_token_env": self.hf_token_env,
                "model": self.model,
                "compression": self.compression,
                "max_new_tokens": self.max_new_tokens,
                "max_seq_len": self.max_seq_len,
                "low_vram": self.low_vram,
                "profile": self.profile,
                "delete_original": self.delete_original,
                "strip_thinking": self.strip_thinking,
                "auto_connect": self.auto_connect,
                "timeout": self.timeout,
                "layout": self.layout["layout"],
                "base_dir": str(self.layout["base_dir"]),
                "shards_root": str(self.layout["shards_root"]),
                "free_gb": free_gb,
                "connected": self._connected,
                "loading": self._loading,
                "loading_model": self._loading_model,
                "active_model": self._active_model,
                "active_repo_id": self._active_repo_id,
                "active_compression": self._active_compression,
                "airllm_installed": airllm_installed,
                "cuda_available": bool(probe.get("cuda_available", False)),
                "device_name": str(probe.get("device_name", "unknown" if not probe else "cpu")),
                "vram_total_gb": float(probe.get("vram_total_gb", 0.0)),
                "packages": dict(probe.get("packages") or {}),
                "presets": copy.deepcopy(MODEL_PRESETS),
                "models": copy.deepcopy(self._models),
                "prepare_job": copy.deepcopy(self._prepare_job),
                "recent_jobs": list(self._recent_jobs),
                "worker_logs": list(self._worker_logs),
                "last_error": self._last_error,
                "serve_command": self._serve_command(),
            }

    def status(self, *, check_remote: bool = False) -> dict[str, Any]:
        if check_remote:
            probed = self.probe()
            return {**probed, "summary": self.summary()}

        snap = self.summary()
        installed_count = sum(1 for m in snap["models"] if m.get("installed"))
        if self.mode == "remote":
            if not self.remote_url:
                return {
                    "ok": False,
                    "mode": "remote",
                    "connected": False,
                    "detail": "Remote AirLLM URL is empty. Set `remote_url` in the AirLLM tab.",
                }
            state_txt = f"connected ({self._active_model})" if self._connected else "standby"
            return {
                "ok": True,
                "mode": "remote",
                "connected": self._connected,
                "model": self._active_model or self.model,
                "detail": f"AirLLM remote {self.remote_url} [{state_txt}]",
            }

        if self._connected:
            return {
                "ok": True,
                "mode": "local",
                "connected": True,
                "model": self._active_model or self.model,
                "detail": f"AirLLM connected ({self._active_model or self.model}, {self._active_compression or self.compression})",
            }

        if snap["airllm_installed"] or installed_count > 0 or self.repo_path:
            repo_note = f" via {Path(self.repo_path).name}" if self.repo_path else ""
            return {
                "ok": True,
                "mode": "local",
                "connected": False,
                "model": self.model,
                "detail": f"AirLLM ready{repo_note} ({installed_count} installed shard pack(s), standby)",
            }

        return {
            "ok": False,
            "mode": "local",
            "connected": False,
            "model": self.model,
            "detail": "AirLLM standby (install `uv sync --extra airllm`, link `airllm-local`, or use Remote URL).",
        }

    def probe(self) -> dict[str, Any]:
        t0 = time.perf_counter()
        if self.mode == "remote":
            if not self.remote_url:
                err = "Remote AirLLM URL is not configured."
                self._last_error = err
                return {"ok": False, "mode": "remote", "error": err, "detail": err}
            try:
                resp = requests.get(
                    f"{self.remote_url}/health",
                    headers=self._remote_headers(),
                    timeout=8,
                )
                resp.raise_for_status()
                data = resp.json()
                with self._lock:
                    self._probed_info = data
                    if isinstance(data.get("models"), list):
                        self._models = data["models"]
                    self._connected = bool(data.get("loaded", False))
                    self._active_model = str(data.get("model", "") or "")
                    self._active_repo_id = str(data.get("repo_id", "") or "")
                    self._active_compression = str(data.get("compression", "") or "")
                    self._last_error = None
                ms = (time.perf_counter() - t0) * 1000.0
                self._record_job("probe", True, ms, f"remote {self.remote_url}")
                return {
                    "ok": True,
                    "mode": "remote",
                    "detail": f"Remote AirLLM reachable at {self.remote_url} ({data.get('device_name', 'cpu')})",
                    **data,
                }
            except Exception as exc:
                err = f"Remote AirLLM unreachable at {self.remote_url}: {exc}"
                with self._lock:
                    self._last_error = err
                    self._connected = False
                self._record_job("probe", False, (time.perf_counter() - t0) * 1000.0, err)
                return {"ok": False, "mode": "remote", "error": err, "detail": err}

        cmd = self._worker_cmd(["--probe"])
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=15,
                env=self._worker_env(),
                check=False,
                **_hidden_subprocess_kwargs(),
            )
            ms = (time.perf_counter() - t0) * 1000.0
            parsed = self._parse_sentinel_from_text(proc.stdout or "")
            if proc.returncode != 0 or not parsed:
                err = (proc.stderr or proc.stdout or f"probe failed (exit {proc.returncode})").strip()[:220]
                with self._lock:
                    self._last_error = err
                self._record_job("probe", False, ms, err)
                return {"ok": False, "mode": "local", "error": err, "detail": err}
            with self._lock:
                self._probed_info = parsed
                if isinstance(parsed.get("models"), list):
                    self._models = parsed["models"]
                self._last_error = None
            installed_count = sum(1 for m in (parsed.get("models") or []) if m.get("installed"))
            detail = (
                f"AirLLM probe OK (installed={parsed.get('airllm_installed')}, "
                f"device={parsed.get('device_name', 'cpu')}, shards={installed_count})"
            )
            self._record_job("probe", True, ms, detail)
            return {**parsed, "ok": True, "mode": "local", "detail": detail}
        except Exception as exc:
            err = f"AirLLM probe failed: {exc}"
            with self._lock:
                self._last_error = err
            self._record_job("probe", False, (time.perf_counter() - t0) * 1000.0, err)
            return {"ok": False, "mode": "local", "error": err, "detail": err}

    @staticmethod
    def _parse_sentinel_from_text(text: str) -> dict[str, Any] | None:
        for line in reversed((text or "").splitlines()):
            stripped = line.strip()
            if stripped.startswith(AIRLLM_EVENT_PREFIX):
                try:
                    obj = json.loads(stripped[len(AIRLLM_EVENT_PREFIX):].strip())
                    if isinstance(obj, dict):
                        return obj
                except json.JSONDecodeError:
                    continue
        return None

    # ── Persistent Stdio Worker Management ────────────────────────

    def _worker_alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def _ensure_worker(self) -> subprocess.Popen[str]:
        with self._lock:
            if self._worker_alive():
                assert self._proc is not None
                return self._proc
            self._terminate_worker_locked()
            cmd = self._worker_cmd(["--stdio"])
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                env=self._worker_env(),
                **_hidden_subprocess_kwargs(),
            )
            self._proc = proc
            self._stdout_thread = threading.Thread(
                target=self._stdout_reader_loop,
                args=(proc,),
                daemon=True,
                name="capri-airllm-stdout",
            )
            self._stderr_thread = threading.Thread(
                target=self._stderr_reader_loop,
                args=(proc,),
                daemon=True,
                name="capri-airllm-stderr",
            )
            self._stdout_thread.start()
            self._stderr_thread.start()
            return proc

    def _stdout_reader_loop(self, proc: subprocess.Popen[str]) -> None:
        assert proc.stdout is not None
        try:
            for raw_line in proc.stdout:
                line = raw_line.strip()
                if not line:
                    continue
                if line.startswith(AIRLLM_EVENT_PREFIX):
                    payload_txt = line[len(AIRLLM_EVENT_PREFIX):].strip()
                    try:
                        evt = json.loads(payload_txt)
                    except json.JSONDecodeError:
                        self._log_worker(line)
                        continue
                    req_id = str(evt.get("id", ""))
                    with self._lock:
                        q = self._pending.get(req_id)
                    if q is not None:
                        q.put(evt)
                    else:
                        self._log_worker(payload_txt)
                else:
                    self._log_worker(line)
        except Exception as exc:
            self._log_worker(f"stdout reader stopped: {exc}")
        finally:
            with self._lock:
                if self._proc is proc:
                    self._proc = None
                    self._connected = False
                    self._loading = False
                    self._loading_model = ""
                pending_queues = list(self._pending.values())
            for q in pending_queues:
                q.put({"type": "response", "ok": False, "error": "AirLLM worker exited unexpectedly."})

    def _stderr_reader_loop(self, proc: subprocess.Popen[str]) -> None:
        if proc.stderr is None:
            return
        try:
            for raw_line in proc.stderr:
                self._log_worker(raw_line)
        except Exception:
            pass

    def _terminate_worker_locked(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

    def _rpc(
        self,
        op: str,
        payload: dict[str, Any] | None = None,
        *,
        timeout: int | None = None,
        on_token: Callable[[str], None] | None = None,
    ) -> dict[str, Any]:
        proc = self._ensure_worker()
        req_id = uuid.uuid4().hex[:12]
        q: queue.Queue[dict[str, Any]] = queue.Queue()
        with self._lock:
            self._pending[req_id] = q

        msg = {"id": req_id, "op": op, **(payload or {})}
        try:
            with self._write_lock:
                if proc.stdin is None:
                    return {"ok": False, "error": "AirLLM worker stdin unavailable."}
                proc.stdin.write(json.dumps(msg, ensure_ascii=False) + "\n")
                proc.stdin.flush()

            deadline = time.monotonic() + float(timeout or self.timeout)
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return {"ok": False, "error": f"AirLLM `{op}` timed out after {timeout or self.timeout}s."}
                try:
                    evt = q.get(timeout=min(1.0, remaining))
                except queue.Empty:
                    if proc.poll() is not None:
                        return {"ok": False, "error": "AirLLM worker exited while waiting for response."}
                    continue
                etype = evt.get("type")
                if etype == "token":
                    if on_token is not None and evt.get("chunk"):
                        try:
                            on_token(str(evt["chunk"]))
                        except Exception:
                            pass
                    continue
                if etype == "response":
                    return evt
        except Exception as exc:
            return {"ok": False, "error": f"AirLLM worker RPC failed: {exc}"}
        finally:
            with self._lock:
                self._pending.pop(req_id, None)

    # ── Connect / Disconnect / Prepare / Generate ────────────────

    def connect(
        self,
        *,
        model: str | None = None,
        compression: str | None = None,
        low_vram: bool | None = None,
        max_seq_len: int | None = None,
        profile: bool | None = None,
        async_load: bool = False,
    ) -> dict[str, Any]:
        target_model = (model or self.model or "deepseek-r1-32b").strip()
        target_comp = str(compression if compression is not None else self.compression).strip().lower()
        if target_comp not in ("4bit", "8bit", "none"):
            target_comp = "4bit"
        target_low_vram = self.low_vram if low_vram is None else bool(low_vram)
        target_seq_len = int(max_seq_len if max_seq_len is not None else self.max_seq_len)
        target_profile = self.profile if profile is None else bool(profile)

        if async_load:
            with self._lock:
                if self._loading:
                    return {"ok": True, "loading": True, "model": self._loading_model or target_model}
                self._loading = True
                self._loading_model = target_model
                self._last_error = None

            def _bg_load() -> None:
                self._connect_sync(
                    model=target_model,
                    compression=target_comp,
                    low_vram=target_low_vram,
                    max_seq_len=target_seq_len,
                    profile=target_profile,
                )

            threading.Thread(target=_bg_load, daemon=True, name="capri-airllm-connect").start()
            return {"ok": True, "loading": True, "model": target_model}

        return self._connect_sync(
            model=target_model,
            compression=target_comp,
            low_vram=target_low_vram,
            max_seq_len=target_seq_len,
            profile=target_profile,
        )

    def _connect_sync(
        self,
        *,
        model: str,
        compression: str,
        low_vram: bool,
        max_seq_len: int,
        profile: bool,
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        with self._lock:
            self._loading = True
            self._loading_model = model
        try:
            if self.mode == "remote":
                if not self.remote_url:
                    err = "Remote AirLLM URL is empty."
                    with self._lock:
                        self._last_error = err
                        self._connected = False
                    self._record_job("connect", False, (time.perf_counter() - t0) * 1000.0, err)
                    return {"ok": False, "error": err}
                resp = requests.post(
                    f"{self.remote_url}/load",
                    headers=self._remote_headers(),
                    json={
                        "model": model,
                        "compression": compression,
                        "max_seq_len": max_seq_len,
                        "low_vram": low_vram,
                        "profile": profile,
                        "delete_original": self.delete_original,
                        "hf_token": self._hf_token(),
                    },
                    timeout=max(self.timeout, 600),
                )
                data = resp.json()
                if resp.status_code >= 400 or not data.get("ok"):
                    err = str(data.get("error") or f"HTTP {resp.status_code}")
                    with self._lock:
                        self._last_error = err
                        self._connected = False
                    self._record_job("connect", False, (time.perf_counter() - t0) * 1000.0, err)
                    return {"ok": False, "error": err}
                with self._lock:
                    self._connected = True
                    self._active_model = str(data.get("model") or model)
                    self._active_repo_id = str(data.get("repo_id") or "")
                    self._active_compression = str(data.get("compression") or compression)
                    self._last_error = None
                self._record_job("connect", True, (time.perf_counter() - t0) * 1000.0, f"remote {self._active_model}")
                return data

            res = self._rpc(
                "load",
                {
                    "model": model,
                    "compression": compression,
                    "max_seq_len": max_seq_len,
                    "low_vram": low_vram,
                    "profile": profile,
                    "delete_original": self.delete_original,
                    "hf_token": self._hf_token(),
                },
                timeout=max(self.timeout, 600),
            )
            ms = (time.perf_counter() - t0) * 1000.0
            if not res.get("ok"):
                err = str(res.get("error") or "Failed to load AirLLM model.")
                with self._lock:
                    self._last_error = err
                    self._connected = False
                self._record_job("connect", False, ms, err)
                return {"ok": False, "error": err}

            with self._lock:
                self._connected = True
                self._active_model = str(res.get("model") or model)
                self._active_repo_id = str(res.get("repo_id") or "")
                self._active_compression = str(res.get("compression") or compression)
                self._last_error = None
                self._models = scan_models(self.layout)
            self._record_job("connect", True, ms, f"{self._active_model} ({self._active_compression})")
            return res
        except Exception as exc:
            err = f"AirLLM connect failed: {exc}"
            with self._lock:
                self._last_error = err
                self._connected = False
            self._record_job("connect", False, (time.perf_counter() - t0) * 1000.0, err)
            return {"ok": False, "error": err}
        finally:
            with self._lock:
                self._loading = False
                self._loading_model = ""

    def disconnect(self) -> dict[str, Any]:
        t0 = time.perf_counter()
        with self._lock:
            self._loading = False
            self._loading_model = ""

        if self.mode == "remote":
            res: dict[str, Any] = {"ok": True, "unloaded": False}
            if self.remote_url:
                try:
                    resp = requests.post(
                        f"{self.remote_url}/unload",
                        headers=self._remote_headers(),
                        json={},
                        timeout=15,
                    )
                    if resp.ok:
                        res = resp.json()
                except Exception as exc:
                    res = {"ok": True, "note": f"Remote disconnect: {exc}"}
            with self._lock:
                self._connected = False
                self._active_model = ""
                self._active_repo_id = ""
                self._active_compression = ""
            self._record_job("disconnect", True, (time.perf_counter() - t0) * 1000.0, "remote disconnected")
            return res

        with self._lock:
            alive = self._worker_alive()
        if alive:
            try:
                self._rpc("unload", {}, timeout=15)
            except Exception:
                pass
            try:
                self._rpc("shutdown", {}, timeout=5)
            except Exception:
                pass
        with self._lock:
            self._terminate_worker_locked()
            self._connected = False
            self._active_model = ""
            self._active_repo_id = ""
            self._active_compression = ""
        self._record_job("disconnect", True, (time.perf_counter() - t0) * 1000.0, "VRAM released")
        return {"ok": True, "unloaded": True}

    def start_prepare(
        self,
        *,
        model: str | None = None,
        compression: str | None = None,
        delete_original: bool | None = None,
    ) -> dict[str, Any]:
        if self.mode == "remote":
            return {
                "ok": False,
                "error": "4-bit shard splitting runs locally on the GPU host; switch to Local mode or run setup on the host.",
            }
        with self._lock:
            if self._prepare_job.get("running"):
                return {"ok": False, "error": "A model prepare job is already running."}
            target_model = (model or self.model or "deepseek-r1-32b").strip()
            target_comp = str(compression if compression is not None else self.compression).strip().lower()
            if target_comp not in ("4bit", "8bit", "none"):
                target_comp = "4bit"
            del_orig = self.delete_original if delete_original is None else bool(delete_original)

            args = ["--prepare", "--model", target_model, "--compression", target_comp]
            if not del_orig:
                args.append("--keep-original")
            cmd = self._worker_cmd(args)

            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                env=self._worker_env(),
                **_hidden_subprocess_kwargs(),
            )
            self._prepare_proc = proc
            self._prepare_job = {
                "running": True,
                "model": target_model,
                "compression": target_comp,
                "stage": "starting",
                "percent": 0.0,
                "completed_layers": 0,
                "total_layers": 0,
                "shard": "",
                "error": None,
                "saving_path": "",
                "size_gb": 0.0,
                "started_at": time.time(),
                "finished_at": None,
            }
            self._prepare_thread = threading.Thread(
                target=self._prepare_reader_loop,
                args=(proc, target_model, target_comp),
                daemon=True,
                name="capri-airllm-prepare",
            )
            self._prepare_thread.start()
            return {"ok": True, "prepare_job": copy.deepcopy(self._prepare_job)}

    def _prepare_reader_loop(self, proc: subprocess.Popen[str], target_model: str, target_comp: str) -> None:
        t0 = time.perf_counter()
        last_err: str | None = None
        assert proc.stdout is not None
        try:
            for raw_line in proc.stdout:
                line = raw_line.strip()
                if not line:
                    continue
                if line.startswith(AIRLLM_EVENT_PREFIX):
                    payload_txt = line[len(AIRLLM_EVENT_PREFIX):].strip()
                    try:
                        evt = json.loads(payload_txt)
                    except json.JSONDecodeError:
                        self._log_worker(line)
                        continue
                    etype = evt.get("type")
                    if etype == "error":
                        last_err = str(evt.get("error") or "Prepare failed")
                    elif etype == "progress":
                        with self._lock:
                            for k in ("stage", "percent", "completed_layers", "total_layers", "shard", "saving_path", "size_gb"):
                                if k in evt and evt[k] is not None:
                                    self._prepare_job[k] = evt[k]
                            if evt.get("layer"):
                                self._prepare_job["shard"] = str(evt["layer"])
                else:
                    self._log_worker(line)
        except Exception as exc:
            last_err = str(exc)
        finally:
            rc = proc.wait()
            ms = (time.perf_counter() - t0) * 1000.0
            with self._lock:
                cancelled = self._prepare_job.get("stage") == "cancelled"
                if cancelled:
                    ok = False
                elif rc == 0 and not last_err:
                    ok = True
                    self._prepare_job["stage"] = "done"
                    self._prepare_job["percent"] = 100.0
                    self._prepare_job["error"] = None
                else:
                    ok = False
                    self._prepare_job["stage"] = "error"
                    self._prepare_job["error"] = last_err or f"Prepare exited with code {rc}"
                self._prepare_job["running"] = False
                self._prepare_job["finished_at"] = time.time()
                self._prepare_proc = None
                self._models = scan_models(self.layout)
            self._record_job("prepare", ok, ms, f"{target_model} ({target_comp})")

    def cancel_prepare(self) -> dict[str, Any]:
        with self._lock:
            proc = self._prepare_proc
            if proc is None or proc.poll() is not None:
                self._prepare_job["running"] = False
                return {"ok": True, "cancelled": False, "prepare_job": copy.deepcopy(self._prepare_job)}
            self._prepare_job["stage"] = "cancelled"
            self._prepare_job["error"] = "Cancelled by user."
            self._prepare_job["running"] = False
            self._prepare_job["finished_at"] = time.time()
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
            return {"ok": True, "cancelled": True, "prepare_job": copy.deepcopy(self._prepare_job)}

    def generate(
        self,
        messages: list[dict[str, str]],
        *,
        max_new_tokens: int | None = None,
        on_partial: Callable[[str], None] | None = None,
        auto_connect: bool | None = None,
        strip_thinking: bool | None = None,
    ) -> dict[str, Any]:
        use_max_tokens = int(max_new_tokens if max_new_tokens is not None else self.max_new_tokens)
        should_auto_connect = self.auto_connect if auto_connect is None else bool(auto_connect)
        should_strip = self.strip_thinking if strip_thinking is None else bool(strip_thinking)

        with self._gen_lock:
            if not self._connected:
                if not should_auto_connect:
                    return {
                        "ok": False,
                        "error": "AirLLM is disconnected. Click Connect / Load in the AirLLM menu or enable auto_connect.",
                    }
                conn = self._connect_sync(
                    model=self.model,
                    compression=self.compression,
                    low_vram=self.low_vram,
                    max_seq_len=self.max_seq_len,
                    profile=self.profile,
                )
                if not conn.get("ok"):
                    return conn

            t0 = time.perf_counter()
            chunks: list[str] = []

            def _handle_chunk(chunk: str) -> None:
                chunks.append(chunk)
                if on_partial is not None:
                    raw_so_far = "".join(chunks)
                    if should_strip:
                        _, visible = split_thinking(raw_so_far, streaming=True)
                    else:
                        visible = raw_so_far
                    if visible:
                        on_partial(visible)

            if self.mode == "remote":
                if not self.remote_url:
                    return {"ok": False, "error": "Remote AirLLM URL is empty."}
                try:
                    if on_partial is not None:
                        resp = requests.post(
                            f"{self.remote_url}/generate",
                            headers=self._remote_headers(),
                            json={"messages": messages, "max_new_tokens": use_max_tokens, "stream": True},
                            stream=True,
                            timeout=max(self.timeout, 300),
                        )
                        resp.raise_for_status()
                        done_res: dict[str, Any] = {}
                        for raw_line in resp.iter_lines(decode_unicode=True):
                            if not raw_line:
                                continue
                            evt = json.loads(raw_line)
                            if evt.get("type") == "token" and evt.get("chunk"):
                                _handle_chunk(str(evt["chunk"]))
                            elif evt.get("type") == "done":
                                done_res = evt
                        if not done_res:
                            return {"ok": False, "error": "Remote AirLLM stream ended without a completion frame."}
                        res = done_res
                    else:
                        resp = requests.post(
                            f"{self.remote_url}/generate",
                            headers=self._remote_headers(),
                            json={"messages": messages, "max_new_tokens": use_max_tokens, "stream": False},
                            timeout=max(self.timeout, 300),
                        )
                        resp.raise_for_status()
                        res = resp.json()
                except Exception as exc:
                    err = f"Remote AirLLM generate failed: {exc}"
                    with self._lock:
                        self._last_error = err
                    self._record_job("generate", False, (time.perf_counter() - t0) * 1000.0, err)
                    return {"ok": False, "error": err}
            else:
                res = self._rpc(
                    "generate",
                    {"messages": messages, "max_new_tokens": use_max_tokens},
                    timeout=max(self.timeout, 300),
                    on_token=_handle_chunk if on_partial is not None else None,
                )

            ms = (time.perf_counter() - t0) * 1000.0
            if not res.get("ok"):
                err = str(res.get("error") or "AirLLM generation failed.")
                with self._lock:
                    self._last_error = err
                self._record_job("generate", False, ms, err)
                return {"ok": False, "error": err}

            raw_reply = str(res.get("raw_reply") or res.get("reply") or "")
            thinking = str(res.get("thinking") or "")
            clean_reply = str(res.get("reply") or "")
            if not clean_reply and raw_reply:
                thinking, clean_reply = split_thinking(raw_reply, streaming=False)

            final_reply = clean_reply if should_strip else (raw_reply or clean_reply)
            used_model = str(res.get("model") or self._active_model or self.model)
            self._record_job(
                "generate",
                True,
                ms,
                f"{used_model} · {res.get('tokens', 0)} tok",
            )
            return {
                "ok": True,
                "model": used_model,
                "repo_id": str(res.get("repo_id") or self._active_repo_id or ""),
                "reply": final_reply,
                "raw_reply": raw_reply,
                "thinking": thinking,
                "tokens": int(res.get("tokens", 0)),
                "elapsed": float(res.get("elapsed", round(ms / 1000.0, 2))),
                "sec_per_tok": float(res.get("sec_per_tok", 0.0)),
                "peak_vram_gb": float(res.get("peak_vram_gb", 0.0)),
            }

    def ask(
        self,
        prompt: str,
        *,
        system_prompt: str | None = None,
        max_new_tokens: int | None = None,
        on_partial: Callable[[str], None] | None = None,
    ) -> dict[str, Any]:
        messages: list[dict[str, str]] = []
        sys_txt = (system_prompt or "").strip()
        if sys_txt:
            messages.append({"role": "system", "content": sys_txt})
        messages.append({"role": "user", "content": (prompt or "").strip()})
        return self.generate(
            messages,
            max_new_tokens=max_new_tokens,
            on_partial=on_partial,
        )

    def shutdown(self) -> None:
        with self._lock:
            prep = self._prepare_proc
            self._prepare_proc = None
        if prep is not None and prep.poll() is None:
            try:
                prep.terminate()
                prep.wait(timeout=2)
            except Exception:
                try:
                    prep.kill()
                except Exception:
                    pass
        if self._worker_alive():
            try:
                self.disconnect()
            except Exception:
                with self._lock:
                    self._terminate_worker_locked()


def get_airllm_bridge(cfg: dict[str, Any]) -> AirLLMBridge:
    global _bridge_instance, _atexit_registered
    with _bridge_lock:
        if _bridge_instance is None:
            _bridge_instance = AirLLMBridge(cfg)
            if not _atexit_registered:
                atexit.register(lambda: _bridge_instance.shutdown() if _bridge_instance is not None else None)
                _atexit_registered = True
        else:
            _bridge_instance.refresh_config(cfg)
        return _bridge_instance


def reset_airllm_bridge() -> None:
    global _bridge_instance
    with _bridge_lock:
        if _bridge_instance is not None:
            try:
                _bridge_instance.shutdown()
            except Exception:
                pass
        _bridge_instance = None
