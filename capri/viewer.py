"""CAPRI's Body Server — local HTTP server for the 3D VRM avatar, lip-sync audio queue, and full CAPRI + T3 REST API."""
from __future__ import annotations

import json
import queue
import threading
import time
import urllib.parse
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import soundfile as sf

from capri.companion import CapriCompanion
from capri.config import ROOT, resolve_path


class ViewerServer:
    """Thread-safe local HTTP server serving the 3D VRM stage and CAPRI API."""

    def __init__(self, companion: CapriCompanion, cfg: dict[str, Any], *, host: str | None = None, port: int | None = None):
        self.companion = companion
        self.cfg = cfg
        vcfg = cfg.get("viewer", {})
        self.host = host or str(vcfg.get("host", "127.0.0.1"))
        self.port = int(port if port is not None else vcfg.get("port", 8080))
        self.avatar_path = resolve_path(cfg.get("vrm_model", "character_files/sample_avatar.vrm"))
        self._clips: queue.Queue[dict[str, Any]] = queue.Queue()
        self._finished = threading.Event()
        self._page_last_seen = float("-inf")
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def url(self) -> str:
        return f"http://{self.host}:{self.port}"

    def start(self) -> str:
        if not self.avatar_path.exists():
            raise FileNotFoundError(
                f"Avatar not found: {self.avatar_path}. Check `vrm_model` in character_config.yaml."
            )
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

    def enqueue_clip(self, wav_path: Path, mood: str = "neutral", subtitle: str = "", *, wait_for_done: bool = False) -> None:
        """Send a generated WAV clip to the 3D avatar page for lip-synced playback, or speakers if no page is open."""
        duration = float(sf.info(wav_path).duration)
        if time.monotonic() - self._page_last_seen < 3.0:
            self._finished.clear()
            self._clips.put({
                "audio": f"audio/{wav_path.name}?v={time.time():.6f}",
                "mood": mood,
                "subtitle": subtitle,
            })
            if wait_for_done and not self._finished.wait(timeout=duration + 12.0):
                print("[viewer] avatar page did not report playback end in time; continuing.")
        elif wait_for_done:
            self._play_on_speakers(wav_path)

    @staticmethod
    def _play_on_speakers(wav_path: Path) -> None:
        try:
            import sounddevice as sd
            print("[viewer] no avatar page open; playing on speakers")
            data, sr = sf.read(wav_path)
            sd.play(data, sr)
            sd.wait()
        except Exception as exc:
            print(f"[viewer] speaker fallback skipped ({exc})")


def _make_handler(viewer: ViewerServer):
    class _Handler(SimpleHTTPRequestHandler):
        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0") or "0")
            if length <= 0:
                return {}
            raw = self.rfile.read(length)
            return json.loads(raw.decode("utf-8"))

        def _read_bytes(self) -> bytes:
            length = int(self.headers.get("Content-Length", "0") or "0")
            return self.rfile.read(length) if length > 0 else b""

        def _send_json(self, payload: Any, status: int = 200) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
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
                return self._send_bytes(viewer.avatar_path.read_bytes(), "application/octet-stream")

            if path == "/next":
                viewer._page_last_seen = time.monotonic()
                try:
                    clip = viewer._clips.get_nowait()
                except queue.Empty:
                    clip = {"audio": None}
                snap = viewer.companion.snapshot()["avatar"]
                clip["avatar"] = snap
                return self._send_json(clip)

            if path == "/api/state":
                return self._send_json(viewer.companion.snapshot())

            if path == "/api/diagnostics":
                return self._send_json(viewer.companion.diagnostics(eager_asr=False))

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

                if path == "/api/voice":
                    wav_bytes = self._read_bytes()
                    if not wav_bytes:
                        return self._send_json({"ok": False, "error": "Empty audio payload"}, status=400)
                    result = viewer.companion.handle_voice_wav(wav_bytes, speak_reply=True)
                    return self._send_json(result)

                body = self._read_json()

                if path == "/api/chat":
                    text = str(body.get("text", "")).strip()
                    speak_flag = bool(body.get("speak", True))
                    result = viewer.companion.handle_input(text, speak_reply=speak_flag, source="web")
                    return self._send_json(result)

                if path == "/api/chat/clear":
                    viewer.companion.store.clear_messages()
                    return self._send_json({"ok": True})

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
                    task_id = str(body.get("task_id", "")).strip()
                    res = viewer.companion.orchestrator.dispatch_task(task_id, explicit_user_dispatch=True)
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
                    deleted = viewer.companion.store.delete_memory(str(body.get("id", "")))
                    return self._send_json({"ok": deleted})

                if path == "/api/engrams/toggle":
                    updated = viewer.companion.store.set_engram_enabled(
                        str(body.get("id", "")),
                        bool(body.get("enabled", True)),
                    )
                    return self._send_json({"ok": updated is not None, "engram": updated})

                if path == "/api/policy":
                    policy = viewer.companion.store.update_policy(body)
                    viewer.companion.store.record_audit("blackwall.policy", "updated", f"Policy updated: {policy['autonomy_level']}")
                    return self._send_json({"ok": True, "policy": policy})

                if path == "/api/t3/start":
                    res = viewer.companion.t3.start_thread(
                        project=body.get("project") or None,
                        message=str(body.get("message", "")),
                        title=body.get("title") or None,
                        provider=body.get("provider") or None,
                        model=body.get("model") or None,
                    )
                    return self._send_json(res)

                if path == "/api/t3/send":
                    res = viewer.companion.t3.send_message(
                        str(body.get("thread_id", "")),
                        str(body.get("message", "")),
                    )
                    return self._send_json(res)

                if path == "/api/avatar/mood":
                    mood = str(body.get("mood", "neutral"))
                    state = str(body.get("state", "completed"))
                    viewer.companion.set_avatar_state(state, mood=mood)
                    return self._send_json({"ok": True})

                return self._send_json({"ok": False, "error": f"Unknown endpoint: {path}"}, status=404)
            except Exception as exc:
                return self._send_json({"ok": False, "error": str(exc)}, status=500)

        def log_message(self, format: str, *args: Any) -> None:
            return

    return _Handler
