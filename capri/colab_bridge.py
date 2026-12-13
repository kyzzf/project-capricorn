"""Google Colab GPU Compute Bridge — offloads CAPRI heavy lifting via `google-colab-cli`.

Wraps the official `colab` CLI (`https://github.com/googlecolab/google-colab-cli`) so CAPRI can
use Google AI Pro / Colab Pro GPUs (L4, T4, A100, H100, G4, or TPU) for:
  1. Chatterbox Turbo TTS (+ Capri LoRA) on remote CUDA GPU
  2. Kev System One decision models (`jaredpalmer/kev-*`) on remote CUDA GPU
  3. Faster-Whisper (`large-v3-turbo`) speech-to-text on remote CUDA GPU
  4. Ad-hoc Python/ML heavy-lifting jobs via `/colab`, Console UI, and modular kit hooks

Because `colab exec` reattaches to the same persistent Jupyter kernel across calls, loaded GPU
models stay warm in VRAM until the session is stopped or restarted. When `colab` is not
installed, not authenticated, or unreachable, all offload calls fail fast with a cooldown so
CAPRI falls back seamlessly to local Kokoro/System TTS, local Whisper, and local/heuristic Kev.
"""
from __future__ import annotations

import atexit
import base64
import copy
import json
import os
import platform
import shutil
import subprocess
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any

from capri.config import resolve_path

JSON_SENTINEL = "__CAPRI_COLAB_JSON__:"

GPU_CHOICES = ("L4", "T4", "A100", "H100", "G4", "none")
TPU_CHOICES = ("", "v5e1", "v6e1")

COLAB_LLM_PRESETS: dict[str, dict[str, Any]] = {
    "qwen4-35b-a3b-abliterated": {
        "repo_id": "huihui-ai/Huihui-Qwen4-35B-A3B-abliterated-GGUF",
        "quant": "IQ4_XS",
        "recommended_gpu": "A100",
        "note": "Qwen4-35B-A3B abliterated (MoE ~3.8B active, ~31-32 GB; full VRAM on A100, hybrid VRAM+RAM offload on L4).",
    },
    "qwen4-35b-a3b-abliterated-q4km": {
        "repo_id": "huihui-ai/Huihui-Qwen4-35B-A3B-abliterated-GGUF",
        "quant": "Q4_K_M",
        "recommended_gpu": "A100",
        "note": "Qwen4-35B-A3B abliterated Q4_K_M (~33.1 GB; fits in A100 40 GB VRAM).",
    },
    "qwen3.5-9b-abliterated": {
        "repo_id": "Abiray/Qwen3.5-9B-abliterated-GGUF",
        "quant": "Q4_K_M",
        "recommended_gpu": "L4",
        "note": "Qwen3.5-9B abliterated Q4_K_M (~6 GB; 100% in VRAM on L4 or T4, fast cold start).",
    },
}


def resolve_colab_llm_spec(model: str | None, llm_cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """Resolve a preset id or Hugging Face `owner/repo[:QUANT]` into `{model, repo_id, quant}`."""
    lcfg = llm_cfg or {}
    raw = str(model or lcfg.get("model") or "qwen4-35b-a3b-abliterated").strip()
    if raw in COLAB_LLM_PRESETS:
        preset = COLAB_LLM_PRESETS[raw]
        return {
            "model": raw,
            "repo_id": str(preset["repo_id"]),
            "quant": str(lcfg.get("quant") or preset["quant"]) if raw == lcfg.get("model") else str(preset["quant"]),
            "recommended_gpu": str(preset["recommended_gpu"]),
        }
    if "/" in raw:
        repo_part, _, quant_part = raw.partition(":")
        return {
            "model": raw,
            "repo_id": repo_part.strip(),
            "quant": (quant_part or str(lcfg.get("quant") or "Q4_K_M")).strip(),
            "recommended_gpu": str(lcfg.get("recommended_gpu") or "L4"),
        }
    fallback = COLAB_LLM_PRESETS["qwen4-35b-a3b-abliterated"]
    return {
        "model": raw or "qwen4-35b-a3b-abliterated",
        "repo_id": str(lcfg.get("repo_id") or fallback["repo_id"]),
        "quant": str(lcfg.get("quant") or fallback["quant"]),
        "recommended_gpu": str(fallback["recommended_gpu"]),
    }


DEFAULT_COLAB_CONFIG: dict[str, Any] = {
    "enabled": True,
    "binary": "colab",
    "auth": "oauth2",  # oauth2 | adc
    "config_path": "",  # optional isolated sessions.json path
    "session_name": "capri-gpu",
    "gpu": "L4",  # L4 | T4 | A100 | H100 | G4 | none
    "tpu": "",  # "" | v5e1 | v6e1
    "high_mem": False,
    "auto_start": True,
    "stop_on_exit": True,
    "timeout": 180,
    "cooldown_seconds": 120,
    "offload": {
        "tts": True,
        "kev": True,
        "asr": True,
        "llm": True,
        "whisper_model": "large-v3-turbo",
    },
    "llm": {
        "model": "qwen4-35b-a3b-abliterated",
        "repo_id": "huihui-ai/Huihui-Qwen4-35B-A3B-abliterated-GGUF",
        "quant": "IQ4_XS",
        "n_ctx": 8192,
        "max_tokens": 512,
        "temperature": 0.7,
        "top_p": 0.9,
        "n_gpu_layers": -1,
        "strip_thinking": True,
        "timeout": 300,
    },
}

_bridge_lock = threading.Lock()
_bridge_instance: ColabBridge | None = None
_atexit_registered = False


def get_colab_cfg(cfg: dict[str, Any] | None) -> dict[str, Any]:
    raw = (cfg or {}).get("colab") or {}
    merged = copy.deepcopy(DEFAULT_COLAB_CONFIG)
    for k, v in raw.items():
        if k in ("offload", "llm") and isinstance(v, dict):
            merged[k].update(v)
        else:
            merged[k] = copy.deepcopy(v)
    if (cfg or {}).get("compute_backend") == "local":
        merged["enabled"] = False
    return merged


def _hidden_subprocess_kwargs() -> dict[str, Any]:
    if platform.system() == "Windows":
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        if flags:
            return {"creationflags": flags}
    return {}


def _parse_sentinel_json(stdout: str) -> dict[str, Any] | None:
    for line in reversed((stdout or "").splitlines()):
        stripped = line.strip()
        if stripped.startswith(JSON_SENTINEL):
            payload = stripped[len(JSON_SENTINEL):].strip()
            try:
                parsed = json.loads(payload)
                if isinstance(parsed, dict):
                    return parsed
            except json.JSONDecodeError:
                continue
    return None


class ColabBridge:
    """Adapter around `google-colab-cli` (`colab`) for GPU session management and heavy offload."""

    def __init__(self, cfg: dict[str, Any]):
        self.cfg = cfg
        self.ccfg = get_colab_cfg(cfg)
        self.enabled: bool = bool(self.ccfg.get("enabled", True))
        self.binary_name: str = str(self.ccfg.get("binary", "colab") or "colab")
        self.auth_mode: str = str(self.ccfg.get("auth", "oauth2") or "oauth2").lower()
        self.config_path: str = str(self.ccfg.get("config_path", "") or "").strip()
        self.session_name: str = str(self.ccfg.get("session_name", "capri-gpu") or "capri-gpu").strip()
        self.gpu: str = str(self.ccfg.get("gpu", "L4") or "L4").strip()
        self.tpu: str = str(self.ccfg.get("tpu", "") or "").strip()
        self.high_mem: bool = bool(self.ccfg.get("high_mem", False))
        self.auto_start: bool = bool(self.ccfg.get("auto_start", True))
        self.stop_on_exit: bool = bool(self.ccfg.get("stop_on_exit", True))
        self.timeout: int = int(self.ccfg.get("timeout", 180))
        self.cooldown_seconds: float = float(self.ccfg.get("cooldown_seconds", 120))
        self.offload: dict[str, Any] = dict(self.ccfg.get("offload") or {})
        self.llm_cfg: dict[str, Any] = dict(self.ccfg.get("llm") or {})

        self._lock = threading.RLock()
        self._resolved_binary: str | None = self._find_binary()
        self._session_active: bool = False
        self._started_by_capri: bool = False
        self._uploaded_assets: set[str] = set()
        self._cooldown_until: float = 0.0
        self._last_error: str | None = None
        self._last_gpu_info: str = ""
        self._recent_jobs: deque[dict[str, Any]] = deque(maxlen=12)

    def refresh_config(self, cfg: dict[str, Any]) -> None:
        with self._lock:
            self.cfg = cfg
            self.ccfg = get_colab_cfg(cfg)
            self.enabled = bool(self.ccfg.get("enabled", True))
            self.binary_name = str(self.ccfg.get("binary", "colab") or "colab")
            self.auth_mode = str(self.ccfg.get("auth", "oauth2") or "oauth2").lower()
            self.config_path = str(self.ccfg.get("config_path", "") or "").strip()
            self.session_name = str(self.ccfg.get("session_name", "capri-gpu") or "capri-gpu").strip()
            self.gpu = str(self.ccfg.get("gpu", "L4") or "L4").strip()
            self.tpu = str(self.ccfg.get("tpu", "") or "").strip()
            self.high_mem = bool(self.ccfg.get("high_mem", False))
            self.auto_start = bool(self.ccfg.get("auto_start", True))
            self.stop_on_exit = bool(self.ccfg.get("stop_on_exit", True))
            self.timeout = int(self.ccfg.get("timeout", 180))
            self.cooldown_seconds = float(self.ccfg.get("cooldown_seconds", 120))
            self.offload = dict(self.ccfg.get("offload") or {})
            self.llm_cfg = dict(self.ccfg.get("llm") or {})
            self._resolved_binary = self._find_binary()
            self._cooldown_until = 0.0

    def _find_binary(self) -> str | None:
        found = shutil.which(self.binary_name)
        if found:
            return found
        candidates = [
            Path.home() / ".local" / "bin" / self.binary_name,
            Path.home() / ".local" / "bin" / "colab",
            Path("/opt/homebrew/bin/colab"),
            Path("/usr/local/bin/colab"),
        ]
        if platform.system() == "Windows":
            candidates.extend([
                Path.home() / ".local" / "bin" / "colab.exe",
                Path.home() / ".local" / "bin" / "colab.cmd",
            ])
        for cand in candidates:
            if cand.exists() and (platform.system() == "Windows" or os.access(cand, os.X_OK)):
                return str(cand)
        return None

    def is_installed(self) -> bool:
        if not self._resolved_binary:
            self._resolved_binary = self._find_binary()
        return self._resolved_binary is not None

    def is_available(self) -> bool:
        return self.enabled and self.is_installed()

    def is_session_active(self) -> bool:
        return self.enabled and self._session_active

    def reset_cooldown(self) -> None:
        with self._lock:
            self._cooldown_until = 0.0
            self._last_error = None

    def _in_cooldown(self) -> bool:
        return time.monotonic() < self._cooldown_until

    def _mark_failure(self, err: str) -> None:
        with self._lock:
            self._last_error = err
            self._cooldown_until = time.monotonic() + max(5.0, self.cooldown_seconds)

    def _record_job(self, kind: str, ok: bool, latency_ms: float, detail: str = "") -> None:
        with self._lock:
            self._recent_jobs.appendleft({
                "kind": kind,
                "ok": ok,
                "latency_ms": round(latency_ms, 1),
                "detail": detail[:160],
                "ts": round(time.time(), 2),
            })

    def _global_flags(self) -> list[str]:
        flags: list[str] = []
        if self.auth_mode in ("oauth2", "adc"):
            flags.extend(["--auth", self.auth_mode])
        if self.config_path:
            flags.extend(["--config", str(resolve_path(self.config_path))])
        return flags

    def _run(
        self,
        args: list[str],
        *,
        input_text: str | None = None,
        timeout: int | None = None,
        allow_when_disabled: bool = False,
    ) -> dict[str, Any]:
        if not allow_when_disabled and not self.enabled:
            return {"ok": False, "error": "Google Colab offload is disabled in config (`compute_backend: local`)."}
        if not self.is_installed():
            return {
                "ok": False,
                "error": "Colab CLI (`colab`) not found. Install with `uv tool install google-colab-cli`.",
            }
        cmd = [self._resolved_binary, *self._global_flags(), *args]
        t0 = time.perf_counter()
        try:
            proc = subprocess.run(
                cmd,
                input=input_text,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout or self.timeout,
                check=False,
                **_hidden_subprocess_kwargs(),
            )
        except subprocess.TimeoutExpired:
            err = f"`colab {' '.join(args[:2])}` timed out after {timeout or self.timeout}s."
            return {"ok": False, "error": err, "latency_ms": round((time.perf_counter() - t0) * 1000, 1)}
        except OSError as exc:
            return {"ok": False, "error": f"Failed to execute `colab`: {exc}"}

        stdout = (proc.stdout or "").strip()
        stderr = (proc.stderr or "").strip()
        latency_ms = round((time.perf_counter() - t0) * 1000, 1)
        if proc.returncode != 0:
            err = stderr or stdout or f"`colab` exited with code {proc.returncode}"
            if "authorization code" in err.lower() or "eof" in err.lower() or "401" in err or "403" in err:
                err = (
                    f"Colab authentication required ({err[:120]}). "
                    "Run `colab sessions` once in a terminal to sign in with your Google AI Pro account."
                )
            return {
                "ok": False,
                "returncode": proc.returncode,
                "error": err,
                "stdout": stdout,
                "stderr": stderr,
                "latency_ms": latency_ms,
            }
        return {"ok": True, "stdout": stdout, "stderr": stderr, "latency_ms": latency_ms}

    # ── Session & Account Operations ─────────────────────────────

    def summary(self) -> dict[str, Any]:
        """Non-blocking status snapshot for `/api/state` and UI badges."""
        return {
            "enabled": self.enabled,
            "installed": self.is_installed(),
            "binary": self._resolved_binary,
            "auth": self.auth_mode,
            "session_name": self.session_name,
            "gpu": self.gpu,
            "tpu": self.tpu,
            "high_mem": self.high_mem,
            "auto_start": self.auto_start,
            "stop_on_exit": self.stop_on_exit,
            "offload": dict(self.offload),
            "session_active": self._session_active,
            "cooldown_active": self._in_cooldown(),
            "last_error": self._last_error,
            "gpu_info": self._last_gpu_info,
            "recent_jobs": list(self._recent_jobs),
        }

    def status(self, *, check_remote: bool = False) -> dict[str, Any]:
        if not self.enabled:
            return {
                "ok": True,
                "enabled": False,
                "installed": self.is_installed(),
                "binary": self._resolved_binary,
                "detail": "Disabled (using local compute)",
            }
        if not self.is_installed():
            return {
                "ok": False,
                "enabled": True,
                "installed": False,
                "binary": None,
                "detail": "Colab CLI (`colab`) not found. Run `uv tool install google-colab-cli`.",
            }
        accel = self.tpu or (self.gpu if self.gpu.lower() != "none" else "CPU")
        if not check_remote:
            state_txt = "active" if self._session_active else ("cooldown" if self._in_cooldown() else "standby")
            return {
                "ok": True,
                "enabled": True,
                "installed": True,
                "binary": self._resolved_binary,
                "session_name": self.session_name,
                "accelerator": accel,
                "session_active": self._session_active,
                "detail": f"Colab CLI ready ({accel}, session `{self.session_name}`: {state_txt}; offload tts/kev/asr)",
            }
        res = self._run(["status", "-s", self.session_name], timeout=20)
        if res["ok"]:
            self._session_active = True
            self._last_error = None
            return {
                "ok": True,
                "enabled": True,
                "installed": True,
                "binary": self._resolved_binary,
                "session_name": self.session_name,
                "session_active": True,
                "raw": res["stdout"],
                "detail": res["stdout"] or f"Session `{self.session_name}` active ({accel})",
            }
        self._session_active = False
        return {
            "ok": False,
            "enabled": True,
            "installed": True,
            "binary": self._resolved_binary,
            "session_name": self.session_name,
            "session_active": False,
            "error": res.get("error"),
            "detail": res.get("error", f"Session `{self.session_name}` not running."),
        }

    def sessions(self) -> dict[str, Any]:
        res = self._run(["sessions"], timeout=25, allow_when_disabled=True)
        if not res["ok"]:
            return res
        lines = [ln.strip() for ln in res["stdout"].splitlines() if ln.strip()]
        if any(self.session_name in ln for ln in lines):
            self._session_active = True
        return {"ok": True, "lines": lines, "raw": res["stdout"]}

    def usage(self) -> dict[str, Any]:
        res = self._run(["usage"], timeout=25, allow_when_disabled=True)
        if not res["ok"]:
            return res
        return {"ok": True, "raw": res["stdout"]}

    def start_session(
        self,
        *,
        gpu: str | None = None,
        tpu: str | None = None,
        high_mem: bool | None = None,
        session_name: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            name = (session_name or self.session_name).strip() or "capri-gpu"
            use_gpu = (gpu if gpu is not None else self.gpu).strip()
            use_tpu = (tpu if tpu is not None else self.tpu).strip()
            use_hm = self.high_mem if high_mem is None else bool(high_mem)

            args = ["new", "-s", name]
            if use_tpu:
                args.extend(["--tpu", use_tpu])
            elif use_gpu and use_gpu.lower() != "none":
                args.extend(["--gpu", use_gpu])
            if use_hm:
                args.append("--high-mem")

            res = self._run(args, timeout=max(90, self.timeout), allow_when_disabled=True)
            if not res["ok"]:
                self._mark_failure(res.get("error", "Failed to start Colab session"))
                self._record_job("start_session", False, res.get("latency_ms", 0.0), res.get("error", ""))
                return res
            self._session_active = True
            self._started_by_capri = True
            self._uploaded_assets.clear()
            self._cooldown_until = 0.0
            self._last_error = None
            accel = use_tpu or (use_gpu if use_gpu.lower() != "none" else "CPU")
            self._last_gpu_info = f"{accel}{' (high-mem)' if use_hm else ''}"
            self._record_job("start_session", True, res.get("latency_ms", 0.0), f"{name} · {self._last_gpu_info}")
            return {
                "ok": True,
                "session_name": name,
                "accelerator": accel,
                "high_mem": use_hm,
                "raw": res["stdout"],
            }

    def stop_session(self, *, session_name: str | None = None, all_sessions: bool = False) -> dict[str, Any]:
        with self._lock:
            args = ["stop", "--all"] if all_sessions else ["stop", "-s", (session_name or self.session_name)]
            res = self._run(args, timeout=45, allow_when_disabled=True)
            if res["ok"] or "not found" in str(res.get("error", "")).lower():
                self._session_active = False
                self._started_by_capri = False
                self._uploaded_assets.clear()
                self._record_job("stop_session", True, res.get("latency_ms", 0.0), "released")
                return {"ok": True, "raw": res.get("stdout", "")}
            self._record_job("stop_session", False, res.get("latency_ms", 0.0), res.get("error", ""))
            return res

    def restart_kernel(self, *, session_name: str | None = None) -> dict[str, Any]:
        with self._lock:
            name = session_name or self.session_name
            res = self._run(["restart-kernel", "-s", name], timeout=45, allow_when_disabled=True)
            self._record_job("restart_kernel", res["ok"], res.get("latency_ms", 0.0), res.get("error", "restarted"))
            return res

    def session_url(self, *, session_name: str | None = None) -> dict[str, Any]:
        name = session_name or self.session_name
        res = self._run(["url", "-s", name], timeout=20, allow_when_disabled=True)
        if not res["ok"]:
            return res
        url = ""
        for line in res["stdout"].splitlines():
            if line.strip().startswith("http"):
                url = line.strip()
                break
        return {"ok": True, "url": url or res["stdout"], "raw": res["stdout"]}

    def install_packages(self, packages: list[str], *, session_name: str | None = None) -> dict[str, Any]:
        pkgs = [p.strip() for p in packages if p and p.strip()]
        if not pkgs:
            return {"ok": False, "error": "No packages specified."}
        name = session_name or self.session_name
        res = self._run(["install", "-s", name, *pkgs], timeout=max(180, self.timeout), allow_when_disabled=True)
        self._record_job("install", res["ok"], res.get("latency_ms", 0.0), ", ".join(pkgs))
        return res

    def upload(self, local_path: str | Path, remote_path: str, *, session_name: str | None = None) -> dict[str, Any]:
        name = session_name or self.session_name
        return self._run(["upload", "-s", name, str(local_path), remote_path], timeout=120, allow_when_disabled=True)

    def download(self, remote_path: str, local_path: str | Path, *, session_name: str | None = None) -> dict[str, Any]:
        name = session_name or self.session_name
        return self._run(["download", "-s", name, remote_path, str(local_path)], timeout=120, allow_when_disabled=True)

    def ensure_session(self, *, allow_auto_start: bool | None = None) -> dict[str, Any]:
        """Ensure the configured Colab session is live, respecting failure cooldown."""
        if not self.is_available():
            return {"ok": False, "error": "Colab bridge unavailable or disabled."}
        if self._session_active:
            return {"ok": True, "session_name": self.session_name}
        if self._in_cooldown():
            return {"ok": False, "error": self._last_error or "Colab in failure cooldown."}
        with self._lock:
            if self._session_active:
                return {"ok": True, "session_name": self.session_name}
            if self._in_cooldown():
                return {"ok": False, "error": self._last_error or "Colab in failure cooldown."}
            # Check if an existing session with this name is already running on the backend
            st = self.status(check_remote=True)
            if st.get("ok"):
                return st
            # If auth itself failed, fail fast and enter cooldown
            err_txt = str(st.get("error", ""))
            if "authentication required" in err_txt.lower() or "401" in err_txt or "403" in err_txt:
                self._mark_failure(err_txt)
                return {"ok": False, "error": err_txt}
            should_start = self.auto_start if allow_auto_start is None else allow_auto_start
            if not should_start:
                return {"ok": False, "error": f"Colab session `{self.session_name}` is not running (auto_start is off)."}
            return self.start_session()

    def exec_code(
        self,
        code: str,
        *,
        session_name: str | None = None,
        timeout: int | None = None,
        env: dict[str, str] | None = None,
        ensure: bool = True,
    ) -> dict[str, Any]:
        if not (code or "").strip():
            return {"ok": False, "error": "Code cannot be empty."}
        if ensure:
            ready = self.ensure_session()
            if not ready.get("ok"):
                return ready
        name = session_name or self.session_name
        exec_timeout = timeout or self.timeout
        args = ["exec", "-s", name, "--timeout", str(exec_timeout)]
        for k, v in (env or {}).items():
            args.extend(["--env", f"{k}={v}"])
        res = self._run(args, input_text=code, timeout=exec_timeout + 15, allow_when_disabled=not ensure)
        if not res["ok"]:
            err = str(res.get("error", ""))
            if "not found" in err.lower() or "404" in err or "401" in err:
                self._session_active = False
            self._record_job("exec", False, res.get("latency_ms", 0.0), err)
            return res
        parsed = _parse_sentinel_json(res.get("stdout", ""))
        self._record_job("exec", True, res.get("latency_ms", 0.0), code.strip().splitlines()[0][:80])
        return {
            "ok": True,
            "stdout": res["stdout"],
            "stderr": res["stderr"],
            "json": parsed,
            "latency_ms": res.get("latency_ms", 0.0),
        }

    def run_script(
        self,
        script_path: str | Path,
        args: list[str] | None = None,
        *,
        gpu: str | None = None,
        tpu: str | None = None,
        high_mem: bool | None = None,
        keep: bool = False,
        timeout: int | None = None,
    ) -> dict[str, Any]:
        path = resolve_path(script_path)
        if not path.exists():
            return {"ok": False, "error": f"Script not found: {path}"}
        use_gpu = (gpu if gpu is not None else self.gpu).strip()
        use_tpu = (tpu if tpu is not None else self.tpu).strip()
        use_hm = self.high_mem if high_mem is None else bool(high_mem)
        cli_args = ["run"]
        if use_tpu:
            cli_args.extend(["--tpu", use_tpu])
        elif use_gpu and use_gpu.lower() != "none":
            cli_args.extend(["--gpu", use_gpu])
        if use_hm:
            cli_args.append("--high-mem")
        if keep:
            cli_args.append("--keep")
        cli_args.append(str(path))
        if args:
            cli_args.extend(args)
        res = self._run(cli_args, timeout=timeout or max(240, self.timeout), allow_when_disabled=True)
        self._record_job("run_script", res["ok"], res.get("latency_ms", 0.0), path.name)
        return res

    # ── Heavy-Lifting Remote GPU RPCs (Persistent Kernel State) ──

    def _sync_local_asset_once(self, local_path: Path, remote_path: str) -> bool:
        if not local_path.exists():
            return False
        key = f"{self.session_name}:{remote_path}"
        if key in self._uploaded_assets:
            return True
        up = self.upload(local_path, remote_path)
        if up.get("ok"):
            self._uploaded_assets.add(key)
            return True
        return False

    def synthesize_tts(self, text: str, cfg: dict[str, Any]) -> dict[str, Any]:
        """Run Chatterbox Turbo (+ optional Capri LoRA) on the remote Colab GPU kernel."""
        if not self.offload.get("tts", True):
            return {"ok": False, "error": "Colab TTS offload disabled."}
        ready = self.ensure_session()
        if not ready.get("ok"):
            return ready

        ccfg = cfg.get("chatterbox", {})
        ref_local = resolve_path(ccfg.get("ref_audio_path", "models/chatterbox/capri-en-v1/references/neutral.wav"))
        adapter_local = resolve_path(ccfg.get("adapter_path", "models/chatterbox/capri-en-v1/adapter.safetensors"))
        adapter_cfg_local = resolve_path(ccfg.get("adapter_config_path", "models/chatterbox/capri-en-v1/adapter.json"))

        remote_ref = "/content/capri_neutral.wav" if self._sync_local_asset_once(ref_local, "/content/capri_neutral.wav") else ""
        remote_adapter = "/content/capri_adapter.safetensors" if self._sync_local_asset_once(adapter_local, "/content/capri_adapter.safetensors") else ""
        remote_adapter_cfg = "/content/capri_adapter.json" if self._sync_local_asset_once(adapter_cfg_local, "/content/capri_adapter.json") else ""

        payload = {
            "text": text,
            "ref_path": remote_ref,
            "adapter_path": remote_adapter,
            "adapter_cfg_path": remote_adapter_cfg,
            "temperature": float(ccfg.get("temperature", 0.8)),
            "top_p": float(ccfg.get("top_p", 0.95)),
            "top_k": int(ccfg.get("top_k", 1000)),
            "repetition_penalty": float(ccfg.get("repetition_penalty", 1.2)),
        }
        code = f"""
import base64, io, json, os, subprocess, sys
_payload = json.loads({json.dumps(json.dumps(payload))})
try:
    import chatterbox.tts_turbo
except ImportError:
    subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", "chatterbox-tts", "soundfile", "safetensors"])
import numpy as np, soundfile as sf, torch
from chatterbox.tts_turbo import ChatterboxTurboTTS

if "_capri_tts_model" not in globals():
    _dev = "cuda" if torch.cuda.is_available() else "cpu"
    _m = ChatterboxTurboTTS.from_pretrained(device=_dev)
    _ap = _payload.get("adapter_path") or ""
    if _ap and os.path.exists(_ap):
        from safetensors.torch import load_file
        _rank, _alpha = 8.0, 16.0
        _acp = _payload.get("adapter_cfg_path") or ""
        if _acp and os.path.exists(_acp):
            _meta = json.loads(open(_acp, encoding="utf-8").read()).get("adapter") or {{}}
            _rank = float(_meta.get("rank", _rank))
            _alpha = float(_meta.get("alpha", _alpha))
        _scale = _alpha / max(1.0, _rank)
        _tensors = load_file(_ap, device="cpu")
        _pairs = {{}}
        for _k, _t in _tensors.items():
            if _k.endswith(".lora_A"): _pairs.setdefault(_k[:-7], {{}})["A"] = _t
            elif _k.endswith(".lora_B"): _pairs.setdefault(_k[:-7], {{}})["B"] = _t
        with torch.no_grad():
            for _pref, _ab in _pairs.items():
                if "A" not in _ab or "B" not in _ab: continue
                _tgt = _m.t3
                _ok = True
                for _p in _pref.split("."):
                    if hasattr(_tgt, _p): _tgt = getattr(_tgt, _p)
                    elif _p.isdigit(): _tgt = _tgt[int(_p)]
                    else: _ok = False; break
                if not _ok or not hasattr(_tgt, "weight") or _tgt.weight is None: continue
                _d = (_ab["B"].float() @ _ab["A"].float()) * _scale
                if tuple(_d.shape) == tuple(_tgt.weight.shape): _tgt.weight.add_(_d.to(device=_tgt.weight.device, dtype=_tgt.weight.dtype))
                elif tuple(_d.T.shape) == tuple(_tgt.weight.shape): _tgt.weight.add_(_d.T.to(device=_tgt.weight.device, dtype=_tgt.weight.dtype))
    _rp = _payload.get("ref_path") or ""
    if _rp and os.path.exists(_rp):
        _m.prepare_conditionals(_rp, norm_loudness=True)
    _capri_tts_model = _m
    _capri_tts_dev = _dev

_wav = _capri_tts_model.generate(
    _payload["text"],
    temperature=_payload["temperature"],
    top_p=_payload["top_p"],
    top_k=_payload["top_k"],
    repetition_penalty=_payload["repetition_penalty"],
)
_samples = _wav.squeeze(0).detach().cpu().numpy().astype(np.float32)
_sr = int(getattr(_capri_tts_model, "sr", 24000))
_buf = io.BytesIO()
sf.write(_buf, _samples, _sr, format="WAV")
print("{JSON_SENTINEL}" + json.dumps({{
    "ok": True,
    "device": _capri_tts_dev,
    "sr": _sr,
    "duration": round(len(_samples) / float(_sr), 2),
    "wav_b64": base64.b64encode(_buf.getvalue()).decode("ascii"),
}}))
"""
        res = self.exec_code(code, timeout=max(180, self.timeout))
        if not res.get("ok"):
            return res
        parsed = res.get("json")
        if not parsed or not parsed.get("ok") or not parsed.get("wav_b64"):
            return {"ok": False, "error": "Colab TTS returned no audio payload."}
        wav_bytes = base64.b64decode(parsed["wav_b64"])
        return {
            "ok": True,
            "wav_bytes": wav_bytes,
            "sr": int(parsed.get("sr", 24000)),
            "duration": float(parsed.get("duration", 0.0)),
            "device": str(parsed.get("device", "cuda")),
        }

    def decide_kev(self, state: Any, questions: dict[str, Any], kcfg: dict[str, Any]) -> dict[str, Any]:
        """Run jaredpalmer/kev System One decision model on the remote Colab GPU kernel."""
        if not self.offload.get("kev", True):
            return {"ok": False, "error": "Colab Kev offload disabled."}
        ready = self.ensure_session()
        if not ready.get("ok"):
            return ready

        model_id = str(kcfg.get("model", "jaredpalmer/kev-0.8b"))
        payload = {"state": state, "questions": questions, "model": model_id}
        code = f"""
import json, subprocess, sys, time
_payload = json.loads({json.dumps(json.dumps(payload))})
try:
    import kev, peft
except ImportError:
    subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", "git+https://github.com/jaredpalmer/kev.git", "peft", "accelerate"])
    import kev
import torch
from kev import decide as _kev_decide, load as _kev_load

_mid = _payload["model"]
if globals().get("_capri_kev_key") != _mid:
    _dev = "cuda" if torch.cuda.is_available() else "cpu"
    _dtype = torch.bfloat16 if _dev == "cuda" else torch.float32
    _capri_kev_tok, _capri_kev_model, _capri_kev_meta = _kev_load(_mid, device=_dev, dtype=_dtype)
    _capri_kev_key = _mid
    _capri_kev_dev = _dev

_t0 = time.perf_counter()
_answers = _kev_decide(_capri_kev_model, _capri_kev_tok, _payload["state"], _payload["questions"])
_ms = round((time.perf_counter() - _t0) * 1000.0, 2)
print("{JSON_SENTINEL}" + json.dumps({{
    "ok": True,
    "model": _mid,
    "device": _capri_kev_dev,
    "answers": _answers,
    "latency_ms": _ms,
}}))
"""
        res = self.exec_code(code, timeout=max(120, self.timeout))
        if not res.get("ok"):
            return res
        parsed = res.get("json")
        if not parsed or not parsed.get("ok"):
            return {"ok": False, "error": "Colab Kev returned no decision payload."}
        return parsed

    def transcribe_asr(self, wav_bytes: bytes, cfg: dict[str, Any]) -> dict[str, Any]:
        """Run Faster-Whisper on the remote Colab CUDA GPU kernel."""
        if not self.offload.get("asr", True):
            return {"ok": False, "error": "Colab ASR offload disabled."}
        ready = self.ensure_session()
        if not ready.get("ok"):
            return ready

        whisper_model = str(self.offload.get("whisper_model", "large-v3-turbo"))
        payload = {
            "model": whisper_model,
            "wav_b64": base64.b64encode(wav_bytes).decode("ascii"),
        }
        code = f"""
import base64, io, json, subprocess, sys
_payload = json.loads({json.dumps(json.dumps(payload))})
try:
    from faster_whisper import WhisperModel
except ImportError:
    subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", "faster-whisper"])
    from faster_whisper import WhisperModel
import torch

_mname = _payload["model"]
if globals().get("_capri_asr_key") != _mname:
    _dev = "cuda" if torch.cuda.is_available() else "cpu"
    _ctype = "float16" if _dev == "cuda" else "int8"
    _capri_asr_model = WhisperModel(_mname, device=_dev, compute_type=_ctype)
    _capri_asr_key = _mname
    _capri_asr_dev = _dev

_wav = base64.b64decode(_payload["wav_b64"])
_segs, _ = _capri_asr_model.transcribe(io.BytesIO(_wav), vad_filter=True)
_text = "".join(s.text for s in _segs).strip()
print("{JSON_SENTINEL}" + json.dumps({{"ok": True, "text": _text, "model": _mname, "device": _capri_asr_dev}}))
"""
        res = self.exec_code(code, timeout=max(120, self.timeout))
        if not res.get("ok"):
            return res
        parsed = res.get("json")
        if not parsed or not parsed.get("ok"):
            return {"ok": False, "error": "Colab ASR returned no transcript."}
        return parsed

    def generate_llm(
        self,
        messages: list[dict[str, str]],
        *,
        model: str | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
        top_p: float | None = None,
        strip_thinking: bool | None = None,
    ) -> dict[str, Any]:
        """Run a Hugging Face GGUF LLM (e.g. uncensored Qwen4-35B-A3B abliterated) on the persistent Colab GPU kernel."""
        if not self.offload.get("llm", True):
            return {"ok": False, "error": "Colab LLM offload disabled."}
        ready = self.ensure_session()
        if not ready.get("ok"):
            return ready

        lcfg = dict(self.llm_cfg or {})
        spec = resolve_colab_llm_spec(model, lcfg)
        payload = {
            "model": spec["model"],
            "repo_id": spec["repo_id"],
            "quant": spec["quant"],
            "messages": messages,
            "n_ctx": int(lcfg.get("n_ctx", 8192)),
            "max_tokens": int(max_tokens if max_tokens is not None else lcfg.get("max_tokens", 512)),
            "temperature": float(temperature if temperature is not None else lcfg.get("temperature", 0.7)),
            "top_p": float(top_p if top_p is not None else lcfg.get("top_p", 0.9)),
            "n_gpu_layers": int(lcfg.get("n_gpu_layers", -1)),
            "strip_thinking": bool(strip_thinking if strip_thinking is not None else lcfg.get("strip_thinking", True)),
        }
        code = f"""
import glob, json, os, re, subprocess, sys, time
_payload = json.loads({json.dumps(json.dumps(payload))})
try:
    import huggingface_hub
except ImportError:
    subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", "huggingface_hub"])
    import huggingface_hub
try:
    from llama_cpp import Llama
except ImportError:
    _wheel_cmd = [
        sys.executable, "-m", "pip", "install", "-q", "llama-cpp-python",
        "--extra-index-url", "https://abetlen.github.io/llama-cpp-python/whl/cu124",
    ]
    if subprocess.call(_wheel_cmd) != 0:
        _env = dict(os.environ, CMAKE_ARGS="-DGGML_CUDA=on")
        subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", "llama-cpp-python"], env=_env)
    from llama_cpp import Llama
import torch

_repo_id = _payload["repo_id"]
_quant = _payload["quant"]
_key = (_repo_id, _quant, int(_payload["n_ctx"]))
if globals().get("_capri_llm_key") != _key:
    _slug = re.sub(r"[^a-zA-Z0-9._-]+", "_", f"{{_repo_id}}__{{_quant}}")
    _mdir = os.path.join("/content/models", _slug)
    os.makedirs(_mdir, exist_ok=True)
    _files = sorted(glob.glob(os.path.join(_mdir, "**", "*.gguf"), recursive=True))
    if not _files:
        huggingface_hub.snapshot_download(
            repo_id=_repo_id,
            local_dir=_mdir,
            allow_patterns=[f"*{{_quant}}*.gguf", f"*{{_quant.lower()}}*.gguf"],
        )
        _files = sorted(glob.glob(os.path.join(_mdir, "**", "*.gguf"), recursive=True))
    if not _files:
        raise FileNotFoundError(f"No GGUF matching *{{_quant}}* in {{_repo_id}}")
    _gguf = _files[0]
    _file_gb = sum(os.path.getsize(f) for f in _files) / (1024 ** 3)
    _has_cuda = torch.cuda.is_available()
    _vram_gb = (torch.cuda.get_device_properties(0).total_memory / (1024 ** 3)) if _has_cuda else 0.0
    _ngl = int(_payload["n_gpu_layers"])
    if _ngl < 0:
        if not _has_cuda:
            _ngl = 0
        elif _file_gb + 2.5 <= _vram_gb:
            _ngl = -1
        else:
            # Hybrid VRAM + host RAM offload for MoE/PLE models larger than L4 24 GB VRAM
            _ngl = max(8, int(40 * ((_vram_gb - 2.5) / max(_file_gb, 1.0))))
    _capri_llm_model = Llama(
        model_path=_gguf,
        n_ctx=int(_payload["n_ctx"]),
        n_gpu_layers=_ngl,
        verbose=False,
    )
    _capri_llm_key = _key
    _capri_llm_dev = torch.cuda.get_device_name(0) if _has_cuda else "cpu"
    _capri_llm_vram = round(_vram_gb, 1)

_t0 = time.perf_counter()
_resp = _capri_llm_model.create_chat_completion(
    messages=_payload["messages"],
    max_tokens=int(_payload["max_tokens"]),
    temperature=float(_payload["temperature"]),
    top_p=float(_payload["top_p"]),
)
_elapsed = max(0.001, time.perf_counter() - _t0)
_raw = ((_resp.get("choices") or [{{}}])[0].get("message") or {{}}).get("content") or ""
_thinking = ""
_reply = _raw
if _payload.get("strip_thinking", True):
    _m = re.search(r"<think>(.*?)</think>", _raw, flags=re.S | re.I)
    if _m:
        _thinking = _m.group(1).strip()
        _reply = re.sub(r"<think>.*?</think>", "", _raw, flags=re.S | re.I).strip()
_usage = _resp.get("usage") or {{}}
_toks = int(_usage.get("completion_tokens") or 0)
print("{JSON_SENTINEL}" + json.dumps({{
    "ok": True,
    "reply": _reply,
    "thinking": _thinking,
    "model": _payload["model"],
    "repo_id": _repo_id,
    "quant": _quant,
    "device": _capri_llm_dev,
    "vram_gb": _capri_llm_vram,
    "tokens": _toks,
    "elapsed": round(_elapsed, 2),
    "tok_per_sec": round(_toks / _elapsed, 1) if _toks else 0.0,
}}))
"""
        timeout = max(int(lcfg.get("timeout", 300)), self.timeout)
        res = self.exec_code(code, timeout=timeout)
        if not res.get("ok"):
            return res
        parsed = res.get("json")
        if not parsed or not parsed.get("ok"):
            return {"ok": False, "error": "Colab LLM returned no completion payload."}
        return parsed

    def shutdown(self) -> None:
        """Stop the session on exit if CAPRI started it and `stop_on_exit` is enabled."""
        if self.stop_on_exit and self._started_by_capri and self._session_active:
            try:
                self.stop_session()
            except Exception:
                pass


def get_colab_bridge(cfg: dict[str, Any]) -> ColabBridge:
    global _bridge_instance, _atexit_registered
    with _bridge_lock:
        if _bridge_instance is None:
            _bridge_instance = ColabBridge(cfg)
            if not _atexit_registered:
                atexit.register(lambda: _bridge_instance.shutdown() if _bridge_instance is not None else None)
                _atexit_registered = True
        else:
            _bridge_instance.refresh_config(cfg)
        return _bridge_instance


def reset_colab_bridge() -> None:
    global _bridge_instance
    with _bridge_lock:
        _bridge_instance = None
