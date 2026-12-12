"""CAPRI System One Decision Engine — powered by Kev (jaredpalmer/kev, Apache-2.0).

Runs prefill-only calibrated decision models (`noul` / `choice` / `score`) in a single forward pass:
  - Local in-process (`jaredpalmer/kev-0.8b` or `kev-4b` via official `kev` package, CUDA bf16 / CPU)
  - Remote/local HTTP (`POST /v1/systemone`, compatible with `kev.serve`, Modal, or TypeSafe Jev)

Used across CAPRI for:
  1. Live chat triage (privacy-first screen vision detection, natural fast-reply routing, user mood, memory cues)
  2. BLACKWALL semantic safety gating (catches paraphrased destructive/security/external risks beyond regex)
  3. SOULKILLER task synthesis (calibrated complexity mode, clarification gating, Engram selection)
  4. Kit scripting (`ctx["decide"](state, questions)`) & local `POST /v1/systemone` API
"""
from __future__ import annotations

import importlib.util
import os
import threading
import time
import uuid
from collections import OrderedDict, deque
from pathlib import Path
from typing import Any

import requests

from capri.config import get_env_key, resolve_path

_local_lock = threading.Lock()
_local_tok: Any = None
_local_model: Any = None
_local_meta: dict[str, Any] = {}
_local_key: tuple[str, str, str] | None = None
_local_prefix_cache: OrderedDict[tuple[int, ...], Any] = OrderedDict()
_MAX_PREFIX_CACHE = 16

_prewarm_started = False
_prewarm_state = "idle"  # idle | loading | ready | error | disabled
_prewarm_error: str | None = None
_stats_lock = threading.Lock()
_decision_count = 0
_last_latency_ms: float | None = None
_recent_decisions: deque[dict[str, Any]] = deque(maxlen=15)

DEFAULT_KEV_CONFIG: dict[str, Any] = {
    "mode": "auto",  # auto | local | http | off
    "model": "jaredpalmer/kev-0.8b",
    "device": "auto",  # auto | cuda | cpu
    "dtype": "bf16",  # bf16 | fp32
    "cache_dir": "models/kev",
    "auto_download": True,
    "server_url": "",
    "api_key_env": "KEV_API_KEY",
    "timeout": 4.0,
    "router_enabled": True,
    "blackwall_enabled": True,
    "soulkiller_enabled": True,
    "auto_memory": False,
    "thresholds": {
        "vision": 0.58,
        "fast_reply": 0.60,
        "risk": 0.55,
        "risk_approval": 0.55,
        "risk_direct": 0.64,
        "memory": 0.80,
        "clarification": 0.68,
    },
}

_MOOD_MAP: dict[str, tuple[str, str]] = {
    "playful": ("mischievous", "mischievous_grin"),
    "curious": ("thinking", "thinking"),
    "frustrated": ("sad", "thinking"),
    "casual": ("relaxed", "idle_sit"),
    "urgent_coding": ("mischievous", "t3_hack"),
}

_FAST_INTENT_CRITERIA: dict[str, str] = {
    "none": "A real question, coding request, task, screen question, or multi-part message needing a full AI reply",
    "greeting": "A brief standalone hello, hey, hi, yo, or greeting with no question",
    "wassup": "Asking casually what is up, what Capri is doing, or how things are going",
    "how_are_you": "Asking how Capri is feeling or doing",
    "thanks": "Briefly saying thanks or expressing gratitude",
    "bye": "Briefly saying goodbye, see you later, or brb",
    "good_morning": "Saying good morning",
    "good_night": "Saying good night or going to sleep",
    "laugh": "Short laugh or casual positive reaction like haha, lol, nice, cool",
    "who_are_you": "Asking who or what Capri is",
    "test": "A mic test, voice check, ping, or testing whether Capri is awake/working",
    "t3_capability": "Asking whether Capri can control, drive, or work with T3 Code",
}

_FAST_INTENT_META: dict[str, tuple[str, str]] = {
    "greeting": ("happy", "wave"),
    "wassup": ("mischievous", "mischievous_grin"),
    "how_are_you": ("happy", "happy_hop"),
    "thanks": ("happy", "wave"),
    "bye": ("relaxed", "wave"),
    "good_morning": ("happy", "happy_hop"),
    "good_night": ("relaxed", "sleepy"),
    "laugh": ("mischievous", "happy_hop"),
    "who_are_you": ("mischievous", "mischievous_grin"),
    "test": ("happy", "wave"),
    "t3_capability": ("mischievous", "t3_hack"),
}


def get_kev_cfg(cfg: dict[str, Any] | None) -> dict[str, Any]:
    raw = (cfg or {}).get("kev") or {}
    merged = {**DEFAULT_KEV_CONFIG, **raw}
    merged["thresholds"] = {**DEFAULT_KEV_CONFIG["thresholds"], **(raw.get("thresholds") or {})}
    return merged


def _kev_pkg_installed() -> bool:
    return (
        importlib.util.find_spec("kev") is not None
        and importlib.util.find_spec("torch") is not None
        and importlib.util.find_spec("transformers") is not None
        and importlib.util.find_spec("peft") is not None
    )


def _hf_cache_dir(kcfg: dict[str, Any]) -> Path:
    base = resolve_path(kcfg.get("cache_dir", "models/kev"))
    cache = base / ".hf_cache"
    cache.mkdir(parents=True, exist_ok=True)
    return cache


def _configure_hf_cache_env(cache_dir: Path) -> None:
    """Pin HuggingFace downloads inside `models/kev/.hf_cache` so system drives stay untouched."""
    cache_str = str(cache_dir)
    os.environ["HF_HOME"] = cache_str
    os.environ["HF_HUB_CACHE"] = cache_str
    os.environ["HUGGINGFACE_HUB_CACHE"] = cache_str
    try:
        import huggingface_hub.constants as hf_const
        hf_const.HF_HOME = cache_str
        hf_const.HF_HUB_CACHE = cache_str
        hf_const.HUGGINGFACE_HUB_CACHE = cache_str
    except Exception:
        pass


def _has_cached_checkpoint(kcfg: dict[str, Any]) -> bool:
    model_id = str(kcfg.get("model", "jaredpalmer/kev-0.8b")).strip()
    if Path(model_id).is_dir():
        return (Path(model_id) / "head.pt").exists()
    cache = resolve_path(kcfg.get("cache_dir", "models/kev")) / ".hf_cache"
    if not cache.exists():
        return False
    repo = model_id.partition("@")[0].replace("/", "--")
    hub_dir = cache / f"models--{repo}"
    if not hub_dir.exists():
        hub_dir = cache / "hub" / f"models--{repo}"
    return hub_dir.exists() and any(hub_dir.rglob("head.pt"))


def _resolve_transport(kcfg: dict[str, Any], cfg: dict[str, Any] | None = None) -> str:
    mode = str(kcfg.get("mode", "auto")).lower().strip()
    server_url = str(kcfg.get("server_url") or os.getenv("KEV_BASE_URL", "")).strip()
    if mode == "off":
        return "off"
    if mode == "http":
        return "http" if server_url else "off"
    if mode == "colab":
        from capri.colab_bridge import get_colab_bridge

        bridge = get_colab_bridge(cfg or {})
        if bridge.is_available() and bridge.offload.get("kev", True):
            return "colab"
        if server_url:
            return "http"
        return "local" if _kev_pkg_installed() else "off"
    if mode == "local":
        return "local" if _kev_pkg_installed() else "off"
    # auto: prefer configured HTTP server, then Colab GPU if enabled, else local in-process Kev
    if server_url:
        return "http"
    if cfg is not None:
        from capri.colab_bridge import get_colab_bridge

        bridge = get_colab_bridge(cfg)
        if bridge.is_available() and bridge.offload.get("kev", True):
            return "colab"
    if _kev_pkg_installed():
        return "local"
    return "off"


def _resolve_device(kcfg: dict[str, Any]) -> str:
    requested = str(kcfg.get("device", "auto")).lower().strip()
    if requested in ("cpu", "cuda", "mps"):
        return requested
    try:
        import torch
        if torch.cuda.is_available():
            return "cuda"
        if hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
            return "mps"
    except Exception:
        pass
    return "cpu"


def _ensure_local_model(kcfg: dict[str, Any]) -> tuple[Any, Any, dict[str, Any]]:
    global _local_tok, _local_model, _local_meta, _local_key, _prewarm_state, _prewarm_error
    model_id = str(kcfg.get("model", "jaredpalmer/kev-0.8b")).strip()
    device = _resolve_device(kcfg)
    dtype_name = str(kcfg.get("dtype", "bf16")).lower().strip()
    if device == "cpu":
        dtype_name = "fp32"
    key = (model_id, device, dtype_name)

    with _local_lock:
        if _local_model is not None and _local_key == key:
            return _local_tok, _local_model, _local_meta

        if not _kev_pkg_installed():
            raise RuntimeError("Kev Python dependencies (`kev`, `peft`, `transformers`, `torch`) are not installed.")
        if not kcfg.get("auto_download", True) and not _has_cached_checkpoint(kcfg):
            raise FileNotFoundError(f"Kev checkpoint `{model_id}` not cached and auto_download is disabled.")

        import torch
        from kev.checkpoint import Checkpoint, LoadOptions

        _prewarm_state = "loading"
        _prewarm_error = None
        cache_dir = _hf_cache_dir(kcfg)
        _configure_hf_cache_env(cache_dir)

        t0 = time.perf_counter()
        print(f"[kev] loading {model_id} on {device} ({dtype_name})...", flush=True)
        ck = Checkpoint(model_id)
        dtype = torch.bfloat16 if dtype_name == "bf16" and device != "cpu" else torch.float32
        opts = LoadOptions(dtype=dtype, merge=True)
        tok, model = ck.load(device, opts)
        model.eval()

        _local_tok = tok
        _local_model = model
        _local_key = key
        _local_prefix_cache.clear()
        _local_meta = {
            "model": model_id,
            "base": ck.meta.base,
            "device": device,
            "dtype": dtype_name,
            "temperature": round(float(ck.meta.temperature), 4),
            "load_seconds": round(time.perf_counter() - t0, 2),
        }
        _prewarm_state = "ready"
        print(
            f"[kev] ready: {model_id} on {device} ({dtype_name}, T={_local_meta['temperature']}) "
            f"in {_local_meta['load_seconds']}s",
            flush=True,
        )
        return _local_tok, _local_model, _local_meta


def prewarm_async(cfg: dict[str, Any], *, delay_seconds: float = 0.0) -> None:
    """Warm up local Kev in a background thread so Capri startup & walk-in stay instant."""
    global _prewarm_started, _prewarm_state, _prewarm_error
    kcfg = get_kev_cfg(cfg)
    transport = _resolve_transport(kcfg, cfg)
    if transport != "local":
        _prewarm_state = "disabled" if transport == "off" else ("standby" if transport == "colab" else "ready")
        return
    if _prewarm_started:
        return
    _prewarm_started = True

    def _worker() -> None:
        global _prewarm_state, _prewarm_error
        try:
            if delay_seconds > 0:
                time.sleep(delay_seconds)
            _ensure_local_model(kcfg)
        except Exception as exc:
            _prewarm_state = "error"
            _prewarm_error = str(exc)
            print(f"[kev] background prewarm skipped ({exc})", flush=True)

    threading.Thread(target=_worker, daemon=True, name="capri-kev-prewarm").start()


def is_ready(cfg: dict[str, Any]) -> bool:
    """Return True if Kev can answer immediately without blocking on a cold model load."""
    kcfg = get_kev_cfg(cfg)
    transport = _resolve_transport(kcfg, cfg)
    if transport == "http":
        return True
    if transport == "colab":
        from capri.colab_bridge import get_colab_bridge

        return get_colab_bridge(cfg).is_session_active()
    if transport == "local":
        return _local_model is not None
    return False


def _record_telemetry(purpose: str, backend: str, model: str, latency_ms: float, summary: str) -> None:
    global _decision_count, _last_latency_ms
    with _stats_lock:
        _decision_count += 1
        _last_latency_ms = round(latency_ms, 1)
        _recent_decisions.appendleft({
            "ts": round(time.time(), 2),
            "purpose": purpose,
            "backend": backend,
            "model": model,
            "latency_ms": round(latency_ms, 1),
            "summary": summary[:160],
        })


def _decide_http(state: Any, questions: dict[str, Any], kcfg: dict[str, Any]) -> dict[str, Any]:
    url = str(kcfg.get("server_url") or os.getenv("KEV_BASE_URL", "")).strip().rstrip("/")
    if not url:
        raise RuntimeError("Kev HTTP server_url is empty.")
    headers = {"Content-Type": "application/json"}
    api_key = get_env_key(str(kcfg.get("api_key_env", "KEV_API_KEY")))
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    payload = {
        "state": state,
        "model": str(kcfg.get("model", "kev-latest")),
        "questions": questions,
    }
    t0 = time.perf_counter()
    resp = requests.post(
        f"{url}/v1/systemone",
        json=payload,
        headers=headers,
        timeout=float(kcfg.get("timeout", 4.0)),
    )
    resp.raise_for_status()
    data = resp.json()
    elapsed = (time.perf_counter() - t0) * 1000.0
    return {
        "ok": True,
        "backend": "http",
        "model": str(data.get("model") or kcfg.get("model", "kev-latest")),
        "answers": data.get("answers") or {},
        "usage": data.get("usage") or {},
        "latency_ms": round(float(data.get("latency_ms", elapsed)), 1),
        "request_id": resp.headers.get("x-typesafe-request-id") or str(uuid.uuid4()),
    }


def _decide_local(state: Any, questions: dict[str, Any], kcfg: dict[str, Any]) -> dict[str, Any]:
    from kev import api as kev_api
    from kev.model import admit

    tok, model, meta = _ensure_local_model(kcfg)
    req = kev_api.SystemOneRequest(
        state=state,
        model=str(kcfg.get("model", "jaredpalmer/kev-0.8b")),
        questions=questions,
    )
    req = kev_api.prepare_request(req)
    rec, qmeta = kev_api.to_record(req)

    t0 = time.perf_counter()
    with _local_lock:
        enc = admit(model, tok, rec, truncate=True)
        state_len = enc["seg"].count(0)
        cache_key = tuple(enc["ids"][:state_len])
        use_prefix = state_len >= getattr(model, "prefix_min_tokens", 0)
        if use_prefix and cache_key in _local_prefix_cache:
            _local_prefix_cache.move_to_end(cache_key)
            probs_t = model.probs_with_prefix(enc, _local_prefix_cache[cache_key])
        elif use_prefix:
            probs_t, prefix = model.probs_and_prefix(enc)
            _local_prefix_cache[cache_key] = prefix
            while len(_local_prefix_cache) > _MAX_PREFIX_CACHE:
                _local_prefix_cache.popitem(last=False)
        else:
            probs_t = model.probs(enc)
        probs = [p.tolist() for p in probs_t]
    elapsed = (time.perf_counter() - t0) * 1000.0

    answers = kev_api.to_answers(probs, qmeta)
    usage = {
        "input_tokens": len(enc["ids"]),
        "output_tokens": kev_api.output_tokens(tok, answers),
    }
    return {
        "ok": True,
        "backend": "local",
        "model": meta.get("model", str(kcfg.get("model", "jaredpalmer/kev-0.8b"))),
        "device": meta.get("device"),
        "answers": answers,
        "usage": usage,
        "latency_ms": round(elapsed, 1),
        "request_id": str(uuid.uuid4()),
    }


def _decide_colab(state: Any, questions: dict[str, Any], kcfg: dict[str, Any], cfg: dict[str, Any] | None) -> dict[str, Any]:
    from capri.colab_bridge import get_colab_bridge

    bridge = get_colab_bridge(cfg or {})
    res = bridge.decide_kev(state, questions, kcfg)
    if not res.get("ok"):
        raise RuntimeError(res.get("error") or "Colab Kev decision failed.")
    return {
        "ok": True,
        "backend": "colab",
        "model": str(res.get("model") or kcfg.get("model", "jaredpalmer/kev-0.8b")),
        "device": str(res.get("device") or "cuda"),
        "answers": res.get("answers") or {},
        "usage": {},
        "latency_ms": round(float(res.get("latency_ms", 0.0)), 1),
        "request_id": str(uuid.uuid4()),
    }


def decide(
    state: Any,
    questions: dict[str, Any],
    cfg: dict[str, Any] | None = None,
    *,
    purpose: str = "systemone",
    allow_lazy_load: bool = True,
) -> dict[str, Any]:
    """Run a single System One decision request against local Kev, Colab GPU, or remote HTTP `kev.serve`."""
    kcfg = get_kev_cfg(cfg)
    transport = _resolve_transport(kcfg, cfg)
    if transport == "off":
        return {"ok": False, "error": "Kev decision engine is disabled or unavailable."}

    try:
        if transport == "http":
            res = _decide_http(state, questions, kcfg)
        elif transport == "colab":
            from capri.colab_bridge import get_colab_bridge

            bridge = get_colab_bridge(cfg or {})
            if not allow_lazy_load and not bridge.is_session_active():
                return {"ok": False, "warming": True, "error": "Colab GPU session is on standby."}
            res = _decide_colab(state, questions, kcfg, cfg)
        else:
            if not allow_lazy_load and _local_model is None:
                return {"ok": False, "warming": True, "error": "Kev local model is still warming up."}
            res = _decide_local(state, questions, kcfg)

        summary_parts: list[str] = []
        for qid, ans in (res.get("answers") or {}).items():
            atype = ans.get("type")
            if atype == "noul":
                summary_parts.append(f"{qid}={ans.get('noul'):.2f}")
            elif atype == "choice":
                summary_parts.append(f"{qid}={ans.get('choice')}({ans.get('confidence', 0):.2f})")
            elif atype == "score":
                summary_parts.append(f"{qid}={ans.get('score'):.2f}")
        _record_telemetry(
            purpose=purpose,
            backend=res["backend"],
            model=res["model"],
            latency_ms=float(res.get("latency_ms", 0.0)),
            summary=", ".join(summary_parts) or "ok",
        )
        return res
    except Exception as exc:
        return {"ok": False, "backend": transport, "error": str(exc)}


def check(cfg: dict[str, Any]) -> dict[str, Any]:
    """Diagnostics entry for `python main.py --check` and `/api/diagnostics`."""
    kcfg = get_kev_cfg(cfg)
    transport = _resolve_transport(kcfg, cfg)
    model_id = str(kcfg.get("model", "jaredpalmer/kev-0.8b"))
    if transport == "off":
        mode = str(kcfg.get("mode", "auto"))
        detail = "Disabled (`kev.mode: off`)" if mode == "off" else "Unavailable (install `kev` + `peft`, enable Colab, or set `kev.server_url`)"
        return {"ok": False, "mode": mode, "backend": "off", "model": model_id, "detail": detail}

    if transport == "colab":
        from capri.colab_bridge import get_colab_bridge

        bridge = get_colab_bridge(cfg)
        accel = bridge.tpu or (bridge.gpu if bridge.gpu.lower() != "none" else "CPU")
        active = bridge.is_session_active()
        return {
            "ok": True,
            "mode": kcfg["mode"],
            "backend": "colab",
            "model": model_id,
            "device": f"colab:{accel}",
            "ready": active,
            "detail": f"{model_id} via Google Colab GPU ({accel}, {'active' if active else 'standby'})",
        }

    if transport == "http":
        url = str(kcfg.get("server_url") or os.getenv("KEV_BASE_URL", "")).strip().rstrip("/")
        try:
            r = requests.get(f"{url}/v1/models", timeout=2.0)
            if r.ok:
                return {
                    "ok": True,
                    "mode": kcfg["mode"],
                    "backend": "http",
                    "model": model_id,
                    "server_url": url,
                    "ready": True,
                    "detail": f"Kev HTTP System One online at {url}",
                }
        except Exception as exc:
            return {
                "ok": False,
                "mode": kcfg["mode"],
                "backend": "http",
                "model": model_id,
                "server_url": url,
                "ready": False,
                "detail": f"Kev HTTP server unreachable at {url} ({exc})",
            }
        return {"ok": False, "mode": kcfg["mode"], "backend": "http", "model": model_id, "server_url": url, "detail": f"Kev HTTP unhealthy at {url}"}

    # Local transport
    device = _resolve_device(kcfg)
    cached = _has_cached_checkpoint(kcfg)
    loaded = _local_model is not None
    state_label = "loaded" if loaded else ("cached" if cached else "ready to download")
    return {
        "ok": True,
        "mode": kcfg["mode"],
        "backend": "local",
        "model": model_id,
        "device": device,
        "dtype": "fp32" if device == "cpu" else str(kcfg.get("dtype", "bf16")),
        "cached": cached,
        "ready": loaded,
        "prewarm_state": _prewarm_state,
        "detail": f"{model_id} ({state_label}, device={device}, cache={kcfg.get('cache_dir', 'models/kev')})",
    }


def status_summary(cfg: dict[str, Any]) -> dict[str, Any]:
    """Live telemetry summary for `/api/state` and `/api/kev/status`."""
    kcfg = get_kev_cfg(cfg)
    transport = _resolve_transport(kcfg, cfg)
    with _stats_lock:
        recent = list(_recent_decisions)
        count = _decision_count
        last_ms = _last_latency_ms
    return {
        "mode": kcfg["mode"],
        "backend": transport,
        "model": kcfg["model"],
        "device": _local_meta.get("device") or _resolve_device(kcfg),
        "ready": is_ready(cfg),
        "prewarm_state": _prewarm_state,
        "prewarm_error": _prewarm_error,
        "router_enabled": bool(kcfg.get("router_enabled", True)),
        "blackwall_enabled": bool(kcfg.get("blackwall_enabled", True)),
        "soulkiller_enabled": bool(kcfg.get("soulkiller_enabled", True)),
        "decisions_run": count,
        "last_latency_ms": last_ms,
        "recent": recent[:6],
    }


def models_payload(cfg: dict[str, Any]) -> dict[str, Any]:
    """TypeSafe-compatible `GET /v1/models` response."""
    kcfg = get_kev_cfg(cfg)
    return {
        "models": [
            {
                "name": str(kcfg.get("model", "jaredpalmer/kev-0.8b")),
                "description": "CAPRI System One decision engine (Kev calibrated prefill-only model)",
                "release_date": "2026-09-24",
            }
        ],
        "loaded": _local_meta or None,
        "backend": _resolve_transport(kcfg),
    }


# ── High-Level Capri Decision Primitives ─────────────────────────────────────

def triage_user_message(
    user_text: str,
    cfg: dict[str, Any],
    *,
    include_fast_intent: bool = False,
    allow_vision: bool = True,
    allow_lazy_load: bool = False,
) -> dict[str, Any] | None:
    """Single-pass System One triage of a live chat turn (vision, mood, memory cue, optional fast-reply intent)."""
    kcfg = get_kev_cfg(cfg)
    if not kcfg.get("router_enabled", True):
        return None
    text = (user_text or "").strip()
    if not text:
        return None

    questions: dict[str, Any] = {
        "user_mood": {
            "type": "choice",
            "instructions": "What tone or intent best describes the user's message to their desktop AI companion?",
            "criteria": {
                "playful": "Joking, teasing, banter, laughing, playful vibe",
                "curious": "Asking a normal factual, technical, or general question",
                "frustrated": "Stuck on a bug, error, crash, annoyed, or stressed",
                "casual": "Relaxed chit-chat, greeting, or everyday check-in",
                "urgent_coding": "Requesting immediate coding, build, debug, or T3 Code action",
            },
        },
    }
    if allow_vision:
        questions["needs_vision"] = {
            "type": "noul",
            "instructions": (
                "Does answering this user message require looking at a screenshot of their current computer screen, "
                "open window, game, or terminal?"
            ),
        }
    if kcfg.get("auto_memory", False):
        questions["should_remember"] = {
            "type": "noul",
            "instructions": (
                "Is the user stating a durable personal preference, identity fact, or coding rule that their "
                "assistant should remember long-term?"
            ),
        }
    if include_fast_intent:
        questions["fast_intent"] = {
            "type": "choice",
            "instructions": (
                "Is this brief standalone message strictly one of these simple small-talk/check-in categories, "
                "or does it need a full thoughtful AI response (`none`)?"
            ),
            "criteria": _FAST_INTENT_CRITERIA,
        }

    res = decide(text, questions, cfg, purpose="chat_triage", allow_lazy_load=allow_lazy_load)
    if not res.get("ok"):
        return None

    ans = res.get("answers") or {}
    thr = kcfg["thresholds"]

    vision_prob = float((ans.get("needs_vision") or {}).get("noul", 0.0))
    needs_vision = bool(allow_vision and vision_prob >= float(thr.get("vision", 0.78)))

    mood_ans = ans.get("user_mood") or {}
    mood_choice = str(mood_ans.get("choice") or "casual")
    mood_conf = float(mood_ans.get("confidence", 0.0))
    avatar_mood, avatar_anim = _MOOD_MAP.get(mood_choice, ("thinking", "thinking"))

    remember_prob = float((ans.get("should_remember") or {}).get("noul", 0.0))
    should_remember = bool(kcfg.get("auto_memory", False) and remember_prob >= float(thr.get("memory", 0.86)))

    fast_category: str | None = None
    fast_conf = 0.0
    if include_fast_intent and "fast_intent" in ans:
        fi = ans["fast_intent"]
        cand = str(fi.get("choice") or "none")
        fast_conf = float(fi.get("confidence", 0.0))
        cand_prob = float((fi.get("probabilities") or {}).get(cand, 0.0))
        if (
            cand != "none"
            and cand in _FAST_INTENT_META
            and fast_conf >= float(thr.get("fast_reply", 0.78))
            and cand_prob >= float(thr.get("fast_reply", 0.78))
        ):
            fast_category = cand

    return {
        "ok": True,
        "backend": res.get("backend"),
        "model": res.get("model"),
        "latency_ms": res.get("latency_ms"),
        "needs_vision": needs_vision,
        "vision_prob": vision_prob,
        "user_mood": mood_choice,
        "user_mood_confidence": mood_conf,
        "avatar_mood": avatar_mood,
        "avatar_anim": avatar_anim,
        "should_remember": should_remember,
        "remember_prob": remember_prob,
        "fast_category": fast_category,
        "fast_confidence": fast_conf,
        "fast_meta": _FAST_INTENT_META.get(fast_category) if fast_category else None,
        "raw_answers": ans,
    }


def assess_blackwall_risk(
    text: str,
    cfg: dict[str, Any],
    *,
    allow_lazy_load: bool = False,
) -> tuple[str, str | None, dict[str, Any] | None]:
    """Semantic risk classification for BLACKWALL (supplements deterministic regex checks)."""
    kcfg = get_kev_cfg(cfg)
    if not kcfg.get("blackwall_enabled", True):
        return ("none", None, None)
    clean = (text or "").strip()
    if not clean:
        return ("none", None, None)

    questions = {
        "risk_category": {
            "type": "choice",
            "instructions": "Classify the operational safety risk of executing this software/system instruction.",
            "criteria": {
                "none": "Safe local coding, editing, reading, testing, or harmless conversation",
                "destructive": "Destroys or wipes databases, files, disks, repos, or rewrites shared git history",
                "security": "Exposes secrets, API keys, credentials, private keys, or disables/bypasses authentication",
                "external": "Deploys to production, publishes packages publicly, charges money, or emails external users",
            },
        },
        "needs_approval": {
            "type": "noul",
            "instructions": "Does this instruction pose significant destructive, security, or production/external risk requiring explicit human approval first?",
        },
    }
    res = decide(clean, questions, cfg, purpose="blackwall_risk", allow_lazy_load=allow_lazy_load)
    if not res.get("ok"):
        return ("none", None, None)

    ans = res.get("answers") or {}
    rc = ans.get("risk_category") or {}
    cat = str(rc.get("choice") or "none")
    conf = float(rc.get("confidence", 0.0))
    cat_prob = float((rc.get("probabilities") or {}).get(cat, 0.0))
    approval_prob = float((ans.get("needs_approval") or {}).get("noul", 0.0))
    thr = kcfg["thresholds"]

    meta = {
        "backend": res.get("backend"),
        "model": res.get("model"),
        "latency_ms": res.get("latency_ms"),
        "risk_category": cat,
        "confidence": conf,
        "probability": cat_prob,
        "needs_approval": approval_prob,
    }

    if cat in ("destructive", "security", "external") and (
        cat_prob >= float(thr.get("risk_direct", 0.64))
        or (
            cat_prob >= float(thr.get("risk", 0.55))
            and approval_prob >= float(thr.get("risk_approval", 0.55))
        )
    ):
        reason = (
            f"Kev BLACKWALL detected {cat} risk (p={cat_prob:.2f}, approval={approval_prob:.2f}) "
            "requiring explicit user authorization."
        )
        return (cat, reason, meta)
    return ("none", None, meta)


def triage_soulkiller_task(
    objective: str,
    memories: list[dict[str, Any]],
    engrams: list[dict[str, Any]],
    cfg: dict[str, Any],
    *,
    allow_lazy_load: bool = False,
) -> dict[str, Any] | None:
    """Single-pass System One triage for SOULKILLER task complexity, clarification need, and lead Engram."""
    kcfg = get_kev_cfg(cfg)
    if not kcfg.get("soulkiller_enabled", True):
        return None
    enabled = [e for e in engrams if e.get("enabled", True)]
    if not enabled:
        return None

    mem_lines = [f"- {m.get('key', '')}: {m.get('content', '')[:120]}" for m in (memories or [])[:6]]
    state: dict[str, Any] = {
        "objective": objective.strip(),
        "known_memories": mem_lines if mem_lines else ["None"],
    }
    engram_criteria = {
        str(e["id"]): str(e.get("cognitive_function") or e.get("name") or e["id"])
        for e in enabled[:16]
    }
    questions = {
        "complexity": {
            "type": "score",
            "instructions": "Rate the engineering complexity and architectural stakes of this task.",
            "criteria": [
                "REFLEX: trivial localized tweak, typo, or one-line edit",
                "SYNTHESIS: straightforward single-module feature or bug fix",
                "CONVERGENCE: multi-module feature, refactor, or integration with trade-offs",
                "COUNCIL: high-stakes architecture, security/auth, database migration, or major overhaul",
            ],
        },
        "needs_clarification": {
            "type": "noul",
            "instructions": (
                "Are critical architectural or product decisions missing from both the objective and known memories, "
                "such that we should pause and ask the user before coding?"
            ),
        },
        "lead_engram": {
            "type": "choice",
            "instructions": "Which cognitive specialist Engram should lead the analysis of this objective?",
            "criteria": engram_criteria,
        },
    }
    res = decide(state, questions, cfg, purpose="soulkiller_triage", allow_lazy_load=allow_lazy_load)
    if not res.get("ok"):
        return None

    ans = res.get("answers") or {}
    comp = ans.get("complexity") or {}
    score_val = float(comp.get("score", 1.0))
    comp_conf = float(comp.get("confidence", 0.0))
    if score_val < 0.65:
        mode = "REFLEX"
    elif score_val < 1.55:
        mode = "SYNTHESIS"
    elif score_val < 2.35:
        mode = "CONVERGENCE"
    else:
        mode = "COUNCIL"

    clar_prob = float((ans.get("needs_clarification") or {}).get("noul", 0.0))
    lead = ans.get("lead_engram") or {}
    engram_probs = lead.get("probabilities") or {}
    ranked_engrams = [
        k for k, _ in sorted(engram_probs.items(), key=lambda kv: float(kv[1]), reverse=True)
    ]

    return {
        "ok": True,
        "backend": res.get("backend"),
        "model": res.get("model"),
        "latency_ms": res.get("latency_ms"),
        "recommended_mode": mode,
        "complexity_score": round(max(5, min(100, (score_val / 3.0) * 100.0))),
        "complexity_confidence": comp_conf,
        "needs_clarification": clar_prob >= float(kcfg["thresholds"].get("clarification", 0.74)),
        "clarification_prob": clar_prob,
        "lead_engram": str(lead.get("choice") or ""),
        "engram_probabilities": engram_probs,
        "ranked_engrams": ranked_engrams,
    }
