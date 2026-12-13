"""CAPRI's Body Server — local HTTP server for the full-body 3D Capri rig, lip-sync, native mic/speakers, Kit Dev API, and T3 Bridge."""
from __future__ import annotations

import io
import json
import platform
import queue
import shutil
import subprocess
import threading
import time
import urllib.parse
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf

from capri import kev_engine
from capri.companion import CapriCompanion
from capri.config import ROOT, resolve_path


def compute_lip_envelope(wav_path: Path, fps: int = 30) -> tuple[list[float], float]:
    """Extract normalized 30 fps RMS loudness envelope from a WAV file for frame-accurate lip-sync."""
    data, sr = sf.read(wav_path, dtype="float32")
    if data.ndim > 1:
        data = np.mean(data, axis=1)
    duration = len(data) / float(sr) if sr else 0.0
    step = max(1, int(sr / fps))
    raw: list[float] = []
    for i in range(0, len(data), step):
        seg = data[i : i + step]
        rms = float(np.sqrt(np.mean(np.square(seg)))) if len(seg) else 0.0
        raw.append(rms)
    peak = max(raw) if raw else 1.0
    scale = max(peak, 0.03)
    norm = [round(min(1.0, val / scale), 3) for val in raw]
    return norm, round(duration, 3)


class _NativeMicRecorder:
    """Thread-safe native Python microphone recorder (works reliably inside pywebview on macOS/Windows/Linux)."""

    def __init__(self, sample_rate: int = 16000):
        self.sample_rate = sample_rate
        self._lock = threading.Lock()
        self._stream: Any = None
        self._chunks: list[np.ndarray] = []
        self._active = False

    def start(self) -> dict[str, Any]:
        with self._lock:
            if self._active:
                return {"ok": True, "recording": True}
            try:
                import sounddevice as sd
                self._chunks = []
                self._stream = sd.InputStream(
                    samplerate=self.sample_rate,
                    channels=1,
                    dtype="float32",
                    callback=lambda data, *_: self._chunks.append(data.copy()),
                )
                self._stream.start()
                self._active = True
                return {"ok": True, "recording": True}
            except Exception as exc:
                self._active = False
                return {"ok": False, "error": f"Native mic error: {exc}"}

    def stop_wav(self) -> bytes | None:
        with self._lock:
            if not self._active:
                return None
            self._active = False
            try:
                if self._stream is not None:
                    self._stream.stop()
                    self._stream.close()
            finally:
                self._stream = None
            if not self._chunks:
                return None
            audio = np.concatenate(self._chunks)
            self._chunks = []
            buf = io.BytesIO()
            sf.write(buf, audio, self.sample_rate, format="WAV")
            return buf.getvalue()


class ViewerServer:
    """Thread-safe local HTTP server serving the 3D Capri stage, Kit Dev API, Config/i18n API, and T3 Bridge."""

    def __init__(
        self,
        companion: CapriCompanion,
        cfg: dict[str, Any],
        *,
        host: str | None = None,
        port: int | None = None,
        native_audio: bool | None = None,
    ):
        self.companion = companion
        self.cfg = cfg
        vcfg = cfg.get("viewer", {})
        self.host = host or str(vcfg.get("host", "127.0.0.1"))
        self.port = int(port if port is not None else vcfg.get("port", 8080))
        self.native_audio = (
            bool(cfg.get("overlay", {}).get("native_audio", True)) if native_audio is None else bool(native_audio)
        )
        self.avatar_path = resolve_path(cfg.get("vrm_model", "character_files/sample_avatar.vrm"))
        self.reference_path = resolve_path(cfg.get("reference_image", "character_files/capri_reference.jpg"))
        self._clips: queue.Queue[dict[str, Any]] = queue.Queue()
        self._speaker_queue: queue.Queue[Path] = queue.Queue()
        self._speaker_lock = threading.Lock()
        self._speaker_thread = threading.Thread(target=self._speaker_worker_loop, daemon=True, name="capri-speaker-queue")
        self._speaker_thread.start()
        self._finished = threading.Event()
        self._page_last_seen = float("-inf")
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.mic = _NativeMicRecorder(sample_rate=int(cfg.get("app", {}).get("asr", {}).get("sample_rate", 16000)))

    @property
    def url(self) -> str:
        return f"http://{self.host}:{self.port}"

    def start(self) -> str:
        handler_cls = _make_handler(self)
        self._httpd = ThreadingHTTPServer((self.host, self.port), partial(handler_cls, directory=str(ROOT / "client")))
        self.port = int(self._httpd.server_address[1])
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()
        return self.url

    def stop(self) -> None:
        if self._httpd:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
        self.companion.airllm.shutdown()

    def enqueue_clip(
        self,
        wav_path: Path,
        mood: str = "neutral",
        subtitle: str = "",
        animation: str | None = None,
        *,
        wait_for_done: bool = False,
    ) -> None:
        fps = int(self.companion.cfg.get("animations", {}).get("lipsync", {}).get("fps", 30))
        envelope, duration = compute_lip_envelope(wav_path, fps=fps)
        page_alive = (time.monotonic() - self._page_last_seen) < 4.0

        if self.native_audio:
            if page_alive:
                self._clips.put({
                    "audio": None,
                    "native_playback": True,
                    "envelope": envelope,
                    "fps": fps,
                    "duration": duration,
                    "mood": mood,
                    "subtitle": subtitle,
                    "animation": animation,
                })
            if wait_for_done:
                with self._speaker_lock:
                    self._play_on_speakers(wav_path)
            else:
                self._speaker_queue.put(wav_path)
            return

        if page_alive:
            self._finished.clear()
            self._clips.put({
                "audio": f"audio/{wav_path.name}?v={time.time():.6f}",
                "native_playback": False,
                "envelope": envelope,
                "fps": fps,
                "duration": duration,
                "mood": mood,
                "subtitle": subtitle,
                "animation": animation,
            })
            if wait_for_done and not self._finished.wait(timeout=duration + 12.0):
                print("[viewer] avatar page did not report playback end in time; continuing.")
        elif wait_for_done:
            with self._speaker_lock:
                self._play_on_speakers(wav_path)

    def _speaker_worker_loop(self) -> None:
        while True:
            wav_path = self._speaker_queue.get()
            try:
                with self._speaker_lock:
                    self._play_on_speakers(wav_path)
            except Exception as exc:
                print(f"[viewer] speaker queue error ({exc})")
            finally:
                self._speaker_queue.task_done()

    @staticmethod
    def _play_on_speakers(wav_path: Path) -> None:
        try:
            sys_name = platform.system()
            if sys_name == "Darwin" and shutil.which("afplay"):
                subprocess.run(["afplay", str(wav_path)], check=False, capture_output=True)
                return
            if sys_name == "Windows":
                try:
                    import winsound
                    winsound.PlaySound(str(wav_path), winsound.SND_FILENAME)
                    return
                except Exception:
                    pass
            try:
                import sounddevice as sd
                data, sr = sf.read(wav_path)
                sd.play(data, sr)
                sd.wait()
                return
            except Exception:
                if sys_name == "Linux":
                    for player in ("pw-play", "paplay", "aplay"):
                        bin_path = shutil.which(player)
                        if bin_path:
                            subprocess.run([bin_path, str(wav_path)], check=False, capture_output=True)
                            return
                raise
        except Exception as exc:
            print(f"[viewer] speaker playback skipped ({exc})")


def _make_handler(viewer: ViewerServer):
    class _Handler(SimpleHTTPRequestHandler):
        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0") or "0")
            if length <= 0:
                return {}
            return json.loads(self.rfile.read(length).decode("utf-8"))

        def _read_bytes(self) -> bytes:
            length = int(self.headers.get("Content-Length", "0") or "0")
            return self.rfile.read(length) if length > 0 else b""

        def _send_json(self, payload: Any, status: int = 200, extra_headers: dict[str, str] | None = None) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (extra_headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _send_bytes(self, body: bytes, content_type: str, status: int = 200) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)

            if path == "/avatar.vrm":
                if not viewer.avatar_path.exists():
                    return self._send_json({"error": "No VRM file found"}, status=404)
                return self._send_bytes(viewer.avatar_path.read_bytes(), "application/octet-stream")

            if path == "/reference.jpg":
                if not viewer.reference_path.exists():
                    return self._send_json({"error": "No reference image"}, status=404)
                return self._send_bytes(viewer.reference_path.read_bytes(), "image/jpeg")

            if path == "/next":
                viewer._page_last_seen = time.monotonic()
                try:
                    clip = viewer._clips.get_nowait()
                except queue.Empty:
                    clip = {"audio": None}
                clip["avatar"] = viewer.companion.snapshot()["avatar"]
                return self._send_json(clip)

            if path == "/api/state":
                return self._send_json(viewer.companion.snapshot())

            if path == "/api/diagnostics":
                return self._send_json(viewer.companion.diagnostics(eager_asr=False))

            if path == "/api/kev/status":
                return self._send_json({
                    "ok": True,
                    **kev_engine.status_summary(viewer.companion.cfg),
                    "check": kev_engine.check(viewer.companion.cfg),
                })

            if path == "/v1/models":
                return self._send_json(kev_engine.models_payload(viewer.companion.cfg))

            if path == "/api/kits":
                return self._send_json({"ok": True, "kits": viewer.companion.kits.list_kits()})

            if path == "/api/kits/script":
                kind = (qs.get("kind") or ["engram"])[0]
                kid = (qs.get("id") or [""])[0]
                return self._send_json({"ok": True, "kind": kind, "id": kid, "script": viewer.companion.kits.get_kit_script(kind, kid)})

            if path == "/api/t3/status":
                return self._send_json(viewer.companion.t3.status())

            if path == "/api/t3/threads":
                project = (qs.get("project") or [None])[0]
                return self._send_json(viewer.companion.t3.list_threads(project=project))

            if path == "/api/t3/thread":
                tid = (qs.get("id") or [""])[0]
                return self._send_json(viewer.companion.t3.show_thread(tid, messages=12))

            if path == "/api/t3/workflows":
                return self._send_json(viewer.companion.t3.list_workflows())

            if path == "/api/colab/status":
                remote = (qs.get("remote") or ["0"])[0] in ("1", "true", "yes")
                return self._send_json({
                    **viewer.companion.colab.status(check_remote=remote),
                    "summary": viewer.companion.colab.summary(),
                })

            if path == "/api/colab/sessions":
                return self._send_json(viewer.companion.colab.sessions())

            if path == "/api/colab/usage":
                return self._send_json(viewer.companion.colab.usage())

            if path == "/api/airllm/status":
                probe = (qs.get("probe") or ["0"])[0] in ("1", "true", "yes")
                return self._send_json({
                    **viewer.companion.airllm.status(check_remote=probe),
                    "summary": viewer.companion.airllm.summary(),
                })

            if path == "/api/airllm/models":
                snap = viewer.companion.airllm.summary()
                return self._send_json({
                    "ok": True,
                    "models": snap["models"],
                    "presets": snap["presets"],
                    "layout": snap["layout"],
                    "shards_root": snap["shards_root"],
                    "free_gb": snap["free_gb"],
                })

            if path == "/api/memories/export":
                return self._send_json({"memories": viewer.companion.store.list_memories(limit=500)})

            return super().do_GET()

        def do_POST(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            try:
                if path == "/done":
                    viewer._finished.set()
                    return self._send_json({"ok": True})

                if path == "/api/mic/start":
                    viewer.companion.set_avatar_state(
                        "listening", mood="surprised", subtitle=viewer.companion.i18n.t("ui.listening"), animation="listening"
                    )
                    return self._send_json(viewer.mic.start())

                if path == "/api/mic/stop":
                    wav_bytes = viewer.mic.stop_wav()
                    if not wav_bytes:
                        viewer.companion.set_avatar_state("dormant", mood="relaxed", subtitle="", animation="idle_sit")
                        return self._send_json({"ok": False, "error": viewer.companion.i18n.t("replies.heard_nothing")})
                    return self._send_json(viewer.companion.handle_voice_wav(wav_bytes, speak_reply=True))

                if path == "/api/voice":
                    wav_bytes = self._read_bytes()
                    if not wav_bytes:
                        return self._send_json({"ok": False, "error": "Empty audio"}, status=400)
                    return self._send_json(viewer.companion.handle_voice_wav(wav_bytes, speak_reply=True))

                body = self._read_json()

                if path == "/api/chat":
                    return self._send_json(
                        viewer.companion.handle_input(
                            str(body.get("text", "")),
                            speak_reply=bool(body.get("speak", True)),
                            source="desktop",
                            force_vision=bool(body.get("vision", False)),
                            async_tts=bool(body.get("async_tts", False)),
                        )
                    )

                if path == "/api/chat/clear":
                    viewer.companion.store.clear_messages()
                    return self._send_json({"ok": True})

                if path == "/api/interact":
                    return self._send_json(
                        viewer.companion.trigger_interaction(
                            str(body.get("part", "poked")),
                            speak=bool(body.get("speak", False)),
                        )
                    )

                if path == "/api/animate":
                    viewer.companion.trigger_animation(
                        str(body.get("animation", "idle_sit")),
                        mood=body.get("mood"),
                        subtitle=body.get("subtitle"),
                    )
                    return self._send_json({"ok": True})

                if path == "/api/config":
                    viewer.companion.reload_config(body)
                    kev_engine.prewarm_async(viewer.companion.cfg)
                    return self._send_json({"ok": True, "state": viewer.companion.snapshot()})

                if path in ("/v1/systemone", "/api/kev/decide"):
                    state_in = body.get("state")
                    questions = body.get("questions")
                    if state_in is None or not isinstance(questions, dict) or not questions:
                        return self._send_json(
                            {"ok": False, "error": "Both `state` and a non-empty `questions` dict are required."},
                            status=422,
                        )
                    res = kev_engine.decide(
                        state_in,
                        questions,
                        viewer.companion.cfg,
                        purpose="api_systemone" if path == "/v1/systemone" else "console_decide",
                        allow_lazy_load=True,
                    )
                    if not res.get("ok"):
                        return self._send_json(res, status=503)
                    if path == "/v1/systemone":
                        payload = {
                            "model": res.get("model"),
                            "answers": res.get("answers"),
                            "usage": res.get("usage", {}),
                            "latency_ms": res.get("latency_ms"),
                        }
                        hdrs = {"x-typesafe-request-id": str(res.get("request_id", ""))} if res.get("request_id") else None
                        return self._send_json(payload, extra_headers=hdrs)
                    return self._send_json(res)

                # ── Kit Creation & Modular Pack Dev Menu API ────
                if path == "/api/kits/create":
                    created = viewer.companion.kits.create_kit(
                        kit_id=str(body.get("id", "")),
                        name=str(body.get("name", "")),
                        kind=str(body.get("kind", "engram")),
                        cognitive_function=str(body.get("cognitive_function", "")),
                        reasoning_perspective=str(body.get("reasoning_perspective", "")),
                        activation_conditions=list(body.get("activation_conditions") or []),
                        commands=list(body.get("commands") or []),
                        script_code=str(body.get("script_code", "")),
                        scripts_enabled=bool(body.get("scripts_enabled", False)),
                    )
                    viewer.companion.store.record_audit("kit.created", "ok", f"Created {created['kit']['kind']}:{created['kit']['id']}")
                    return self._send_json({"ok": True, **created})

                if path == "/api/kits/script":
                    saved = viewer.companion.kits.save_kit_script(
                        str(body.get("kind", "engram")),
                        str(body.get("id", "")),
                        str(body.get("script_code", "")),
                    )
                    return self._send_json({"ok": True, **saved})

                if path == "/api/kits/flags":
                    updated = viewer.companion.kits.set_kit_flags(
                        str(body.get("kind", "engram")),
                        str(body.get("id", "")),
                        enabled=body.get("enabled"),
                        scripts_enabled=body.get("scripts_enabled"),
                    )
                    if updated:
                        viewer.companion.store.record_audit(
                            "kit.flags",
                            "updated",
                            f"{updated['kind']}:{updated['id']} enabled={updated['enabled']} scripts={updated['scripts_enabled']}",
                        )
                    return self._send_json({"ok": updated is not None, "kit": updated})

                if path == "/api/kits/pack":
                    arc = viewer.companion.kits.pack_kit(str(body.get("kind", "engram")), str(body.get("id", "")))
                    return self._send_json({"ok": True, "archive": str(arc)})

                if path == "/api/kits/unpack":
                    unpacked = viewer.companion.kits.unpack_all(force=bool(body.get("force", False)))
                    viewer.companion.kits.reload()
                    return self._send_json({"ok": True, "unpacked": unpacked})

                if path == "/api/kits/reload":
                    kits = viewer.companion.kits.reload()
                    return self._send_json({"ok": True, "kits": kits})

                if path == "/api/kits/test":
                    res = viewer.companion.kits.test_kit(
                        str(body.get("kind", "engram")),
                        str(body.get("id", "")),
                        str(body.get("arg", "test")),
                        viewer.companion._hook_context(),
                    )
                    if res.get("ok") and res.get("reply"):
                        viewer.companion.speak_line(
                            str(res["reply"]),
                            mood=str(res.get("mood", "happy")),
                            animation=res.get("animation"),
                        )
                    return self._send_json(res)

                # ── Tasks, Decisions, Mikoshi, Policy, T3 ───────
                if path == "/api/tasks":
                    objective = str(body.get("objective", "")).strip()
                    if not objective:
                        return self._send_json({"ok": False, "error": "objective is required"}, status=400)
                    created = viewer.companion.orchestrator.create_task(
                        objective,
                        project_path=body.get("project_path"),
                        ask_before_architecture=bool(body.get("ask_before_architecture", False)),
                    )
                    return self._send_json({"ok": True, **created})

                if path == "/api/tasks/dispatch":
                    res = viewer.companion.orchestrator.dispatch_task(str(body.get("task_id", "")), explicit_user_dispatch=True)
                    return self._send_json({"ok": True, **res})

                if path == "/api/decisions/answer":
                    res = viewer.companion.orchestrator.answer_decision(
                        str(body.get("decision_id", "")),
                        option_id=body.get("option_id"),
                        custom_answer=body.get("custom_answer"),
                    )
                    return self._send_json({"ok": True, **res})

                if path == "/api/memories":
                    mem = viewer.companion.store.upsert_memory(
                        tier=str(body.get("tier", "user")),
                        key=str(body.get("key", "note")),
                        content=str(body.get("content", "")),
                        tags=list(body.get("tags") or []),
                        scope_id=body.get("scope_id"),
                    )
                    return self._send_json({"ok": True, "memory": mem})

                if path == "/api/memories/delete":
                    return self._send_json({"ok": viewer.companion.store.delete_memory(str(body.get("id", "")))})

                if path == "/api/engrams/toggle":
                    updated = viewer.companion.kits.set_kit_flags("engram", str(body.get("id", "")), enabled=bool(body.get("enabled", True)))
                    return self._send_json({"ok": updated is not None, "engram": updated})

                if path == "/api/policy":
                    policy = viewer.companion.store.update_policy(body)
                    viewer.companion.store.record_audit("blackwall.policy", "updated", f"Policy: {policy['autonomy_level']}")
                    return self._send_json({"ok": True, "policy": policy})

                if path == "/api/t3/start":
                    viewer.companion.trigger_animation("t3_hack", mood="mischievous")
                    return self._send_json(
                        viewer.companion.t3.start_thread(
                            project=body.get("project") or None,
                            message=str(body.get("message", "")),
                            title=body.get("title") or None,
                            provider=body.get("provider") or None,
                            model=body.get("model") or None,
                        )
                    )

                if path == "/api/t3/send":
                    viewer.companion.trigger_animation("t3_hack", mood="mischievous")
                    return self._send_json(
                        viewer.companion.t3.send_message(str(body.get("thread_id", "")), str(body.get("message", "")))
                    )

                if path == "/api/colab/start":
                    viewer.companion.trigger_animation("t3_hack", mood="mischievous")
                    res = viewer.companion.colab.start_session(
                        gpu=body.get("gpu"),
                        tpu=body.get("tpu"),
                        high_mem=body.get("high_mem"),
                        session_name=body.get("session_name"),
                    )
                    if res.get("ok"):
                        viewer.companion.store.record_audit("colab.start", "ok", f"Started Colab {res.get('accelerator')} ({res.get('session_name')})")
                    return self._send_json(res)

                if path == "/api/colab/stop":
                    res = viewer.companion.colab.stop_session(
                        session_name=body.get("session_name"),
                        all_sessions=bool(body.get("all", False)),
                    )
                    if res.get("ok"):
                        viewer.companion.store.record_audit("colab.stop", "ok", "Stopped Colab session(s)")
                    return self._send_json(res)

                if path == "/api/colab/restart":
                    return self._send_json(viewer.companion.colab.restart_kernel(session_name=body.get("session_name")))

                if path == "/api/colab/url":
                    return self._send_json(viewer.companion.colab.session_url(session_name=body.get("session_name")))

                if path == "/api/colab/exec":
                    viewer.companion.trigger_animation("t3_hack", mood="mischievous")
                    return self._send_json(
                        viewer.companion.colab.exec_code(
                            str(body.get("code", "")),
                            session_name=body.get("session_name"),
                            timeout=body.get("timeout"),
                        )
                    )

                if path == "/api/colab/install":
                    raw_pkgs = body.get("packages") or []
                    if isinstance(raw_pkgs, str):
                        raw_pkgs = raw_pkgs.split()
                    return self._send_json(
                        viewer.companion.colab.install_packages(list(raw_pkgs), session_name=body.get("session_name"))
                    )

                if path == "/api/airllm/config":
                    patch = body.get("airllm") if isinstance(body.get("airllm"), dict) else body
                    viewer.companion.reload_config({"app": {"airllm": patch}})
                    return self._send_json({
                        "ok": True,
                        "airllm": viewer.companion.airllm.summary(),
                        "state": viewer.companion.snapshot(),
                    })

                if path == "/api/airllm/connect":
                    viewer.companion.trigger_animation("t3_hack", mood="mischievous")
                    res = viewer.companion.airllm.connect(
                        model=body.get("model"),
                        compression=body.get("compression"),
                        low_vram=body.get("low_vram"),
                        max_seq_len=body.get("max_seq_len"),
                        profile=body.get("profile"),
                        async_load=bool(body.get("async", False)),
                    )
                    if res.get("ok") and not res.get("loading"):
                        viewer.companion.store.record_audit(
                            "airllm.connect",
                            "ok",
                            f"Loaded AirLLM {res.get('model') or viewer.companion.airllm.model}",
                        )
                    return self._send_json({"summary": viewer.companion.airllm.summary(), **res})

                if path == "/api/airllm/disconnect":
                    res = viewer.companion.airllm.disconnect()
                    if res.get("ok"):
                        viewer.companion.store.record_audit("airllm.disconnect", "ok", "Unloaded AirLLM model")
                    return self._send_json({"summary": viewer.companion.airllm.summary(), **res})

                if path == "/api/airllm/prepare":
                    viewer.companion.trigger_animation("t3_hack", mood="mischievous")
                    res = viewer.companion.airllm.start_prepare(
                        model=body.get("model"),
                        compression=body.get("compression"),
                        delete_original=body.get("delete_original"),
                    )
                    if res.get("ok"):
                        pj = res.get("prepare_job") or {}
                        viewer.companion.store.record_audit(
                            "airllm.prepare",
                            "started",
                            f"Preparing {pj.get('model')} ({pj.get('compression')})",
                        )
                    return self._send_json({"summary": viewer.companion.airllm.summary(), **res})

                if path == "/api/airllm/prepare/cancel":
                    res = viewer.companion.airllm.cancel_prepare()
                    viewer.companion.store.record_audit("airllm.prepare", "cancelled", "Cancelled AirLLM split job")
                    return self._send_json({"summary": viewer.companion.airllm.summary(), **res})

                if path == "/api/airllm/ask":
                    prompt_txt = str(body.get("prompt", "")).strip()
                    if not prompt_txt:
                        return self._send_json({"ok": False, "error": "prompt is required"}, status=400)
                    res = viewer.companion.airllm.ask(
                        prompt_txt,
                        system_prompt=body.get("system"),
                        max_new_tokens=body.get("max_new_tokens"),
                    )
                    if res.get("ok") and body.get("speak") and res.get("reply"):
                        viewer.companion.speak_line(str(res["reply"]), mood="happy", animation="happy_hop")
                    return self._send_json({"summary": viewer.companion.airllm.summary(), **res})

                if path == "/api/airllm/use_brain":
                    enabled = bool(body.get("enabled", True))
                    if enabled:
                        model_name = str(body.get("model") or viewer.companion.airllm.model or "deepseek-r1-32b").strip()
                        viewer.companion.reload_config({
                            "app": {
                                "brain": {"provider": "airllm", "model": model_name},
                                "airllm": {"model": model_name},
                            }
                        })
                        viewer.companion.store.record_audit("airllm.use_brain", "ok", f"Switched brain to airllm/{model_name}")
                    else:
                        fb_prov = str(body.get("fallback_provider") or "agy_cli")
                        fb_model = str(body.get("fallback_model") or "gemini-4-hydrogen-low")
                        viewer.companion.reload_config({
                            "app": {"brain": {"provider": fb_prov, "model": fb_model}}
                        })
                        viewer.companion.store.record_audit("airllm.use_brain", "disabled", f"Restored brain to {fb_prov}/{fb_model}")
                    return self._send_json({"ok": True, "enabled": enabled, "state": viewer.companion.snapshot()})

                return self._send_json({"ok": False, "error": f"Unknown endpoint: {path}"}, status=404)
            except Exception as exc:
                return self._send_json({"ok": False, "error": str(exc)}, status=500)

        def log_message(self, format: str, *args: Any) -> None:
            return

    return _Handler
