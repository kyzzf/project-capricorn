"""End-to-end HTTP integration tests for CAPRI's 3D VRM ViewerServer and REST API."""
from __future__ import annotations

from pathlib import Path

import requests

from capri.companion import CapriCompanion
from capri.config import load_config
from capri.viewer import ViewerServer


def test_viewer_server_endpoints_and_lip_sync_queue(tmp_path: Path):
    cfg = load_config()
    cfg["language"] = "en"
    cfg["llm_provider"] = "deterministic"
    cfg["tts"] = "system"
    cfg["asr"] = "none"

    companion = CapriCompanion(cfg, db_path=str(tmp_path / "capri.sqlite"))
    viewer = ViewerServer(companion, cfg, host="127.0.0.1", port=0, native_audio=False)
    base = viewer.start()
    companion.set_speech_callback(lambda wav_path, mood, subtitle, anim=None: viewer.enqueue_clip(wav_path, mood=mood, subtitle=subtitle, animation=anim, wait_for_done=False))

    try:
        # 1. Avatar HTML page & VRM binary
        page = requests.get(f"{base}/", timeout=5)
        assert page.status_code == 200
        assert "capri_rig.js" in page.text
        assert "Capri" in page.text

        vrm = requests.get(f"{base}/avatar.vrm", timeout=5)
        assert vrm.status_code == 200
        assert len(vrm.content) > 1_000_000

        # 2. Register page presence via /next
        nxt0 = requests.get(f"{base}/next", timeout=5).json()
        assert nxt0["audio"] is None

        # 3. Chat turn -> generates real WAV and queues clip for avatar lip-sync
        chat = requests.post(f"{base}/api/chat", json={"text": "/capri status", "speak": True}, timeout=15).json()
        assert chat["ok"] is True
        assert "taskbar" in chat["reply"].lower() or "capri" in chat["reply"].lower()
        assert chat["audio"]["ok"] is True

        nxt1 = requests.get(f"{base}/next", timeout=5).json()
        assert nxt1["audio"] is not None
        assert nxt1["audio"].startswith("audio/capri.wav")

        # 4. Audio WAV file is actually served to the browser
        wav_resp = requests.get(f"{base}/{nxt1['audio']}", timeout=5)
        assert wav_resp.status_code == 200
        assert wav_resp.content[:4] == b"RIFF"

        # 5. Browser reports playback done
        done = requests.post(f"{base}/done", timeout=5).json()
        assert done["ok"] is True

        # 6. MIKOSHI memory, Engram toggle, BLACKWALL policy, and Task Queue APIs
        mem = requests.post(f"{base}/api/memories", json={"tier": "user", "key": "favorite-color", "content": "cyan"}, timeout=5).json()
        assert mem["ok"] is True

        task = requests.post(f"{base}/api/tasks", json={"objective": "Add unit tests for parser"}, timeout=5).json()
        assert task["ok"] is True
        assert task["task"]["status"] == "READY"

        pol = requests.post(f"{base}/api/policy", json={"global_paused": True}, timeout=5).json()
        assert pol["policy"]["global_paused"] is True

        state = requests.get(f"{base}/api/state", timeout=5).json()
        assert state["policy"]["global_paused"] is True
        assert len(state["tasks"]) >= 1
        assert any(m["key"] == "favorite-color" for m in state["memories"])

        # 7. External T3 Code status endpoint
        t3_st = requests.get(f"{base}/api/t3/status", timeout=10).json()
        assert "available" in t3_st
    finally:
        viewer.stop()
        companion.store.close()
