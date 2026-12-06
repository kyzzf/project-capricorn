"""Tests for data-driven config, i18n language packs, modular .engram/.module packs, Kit Dev API, and click-through hit-testing."""
from __future__ import annotations

from pathlib import Path

import requests

from capri.companion import CapriCompanion
from capri.config import load_config
from capri.i18n import LanguagePack
from capri.kits import KitManager
from capri.overlay import _OverlayBridge, physical_to_local_logical, point_in_hit_rects, sanitize_hit_rects
from capri.viewer import ViewerServer


def test_i18n_en_and_sv_packs():
    pack_en = LanguagePack("lang", locale="en")
    assert pack_en.t("ui.tabs.kits") == "Kit Dev"
    assert "Maxi" in pack_en.t("replies.greeting_walk_in", user_name="Maxi")

    pack_sv = LanguagePack("lang", locale="sv")
    assert pack_sv.t("ui.tabs.kits") == "Kit Dev"
    assert pack_sv.t("ui.tabs.chat") == "Chatt"
    assert any(loc["locale"] == "sv" for loc in pack_sv.available_locales())


def test_modular_engram_pack_unpack_and_unrestricted_scripts(tmp_path: Path):
    cfg = load_config()
    cfg["app"]["paths"]["engrams_dir"] = str(tmp_path / "engrams")
    cfg["app"]["paths"]["engrams_runtime_dir"] = str(tmp_path / "engrams" / ".runtime")
    cfg["app"]["paths"]["modules_dir"] = str(tmp_path / "modules")
    cfg["app"]["paths"]["modules_runtime_dir"] = str(tmp_path / "modules" / ".runtime")

    km = KitManager(cfg)
    created = km.create_kit(
        kit_id="netrunner-ping",
        name="Netrunner Ping",
        kind="engram",
        cognitive_function="Custom arbitrary script kit",
        commands=["/netping"],
        script_code=(
            "def on_command(cmd, arg, ctx):\n"
            "    return {'reply': f'PONG:{arg.upper()}', 'mood': 'happy', 'animation': 'happy_hop'}\n"
        ),
        scripts_enabled=False,
    )
    assert Path(created["archive"]).exists()
    assert Path(created["archive"]).suffix == ".engram"

    # Locked by default (per-kit BLACKWALL toggle)
    locked = km.dispatch_command("/netping hello", {"config": cfg})
    assert locked is not None and locked.get("locked") is True

    # Enable unrestricted scripts on this kit -> runs cleanly!
    km.set_kit_flags("engram", "netrunner-ping", scripts_enabled=True)
    ran = km.dispatch_command("/netping hello", {"config": cfg})
    assert ran is not None and ran["ok"] is True
    assert ran["reply"] == "PONG:HELLO"
    assert ran["animation"] == "happy_hop"

    # Force clean unpack from .engram archive -> still works!
    km.unpack_all(force=True)
    km.reload()
    ran2 = km.dispatch_command("/netping cyber", {"config": cfg})
    assert ran2["reply"] == "PONG:CYBER"


def test_builtin_11_engram_archives_unpack_cleanly():
    cfg = load_config()
    km = KitManager(cfg)
    engrams = km.list_engrams()
    assert len(engrams) >= 11
    names = {e["id"] for e in engrams}
    assert {"architect", "engineer", "guardian", "skeptic", "visionary"}.issubset(names)


def test_clickthrough_hit_rect_geometry():
    rects = [{"x": 100, "y": 200, "w": 150, "h": 300}]
    assert point_in_hit_rects(150, 350, rects) is True
    assert point_in_hit_rects(50, 50, rects) is False
    assert point_in_hit_rects(260, 350, rects) is False

    # Bogus fullscreen hit rect must be rejected so desktop clicks are never swallowed
    safe = sanitize_hit_rects([{"x": 0, "y": 0, "w": 2560, "h": 1317}, {"x": 1900, "y": 900, "w": 240, "h": 380}], 2560, 1317)
    assert len(safe) == 1
    assert safe[0]["x"] == 1900

    # Drag force-capture auto-releases if mouse button is not physically pressed
    bridge = _OverlayBridge(0, 25, 2560, 1317, 1440)
    bridge.set_hit_rects(safe, force_capture=True)
    assert bridge.should_capture_mouse(10, 10, mouse_pressed=True) is True
    assert bridge.should_capture_mouse(10, 10, mouse_pressed=False) is False
    assert bridge.should_capture_mouse(2000, 1000, mouse_pressed=False) is True

    # Windows DPI scaling conversion: 150% scaling maps physical (3000, 1500) -> logical (2000, 1000)
    lx, ly = physical_to_local_logical(3000, 1500, 0, 0, dpi_scale=1.5)
    assert lx == 2000.0 and ly == 1000.0
    assert bridge.should_capture_mouse(lx, ly, mouse_pressed=False) is True


def test_kit_dev_http_endpoints_and_interactions(tmp_path: Path):
    cfg = load_config()
    cfg["llm_provider"] = "deterministic"
    cfg["tts"] = "system"
    cfg["asr"] = "none"
    cfg["app"]["paths"]["engrams_dir"] = str(tmp_path / "engrams")
    cfg["app"]["paths"]["engrams_runtime_dir"] = str(tmp_path / "engrams" / ".runtime")
    cfg["app"]["paths"]["modules_dir"] = str(tmp_path / "modules")
    cfg["app"]["paths"]["modules_runtime_dir"] = str(tmp_path / "modules" / ".runtime")

    comp = CapriCompanion(cfg, db_path=str(tmp_path / "capri.sqlite"))
    viewer = ViewerServer(comp, cfg, host="127.0.0.1", port=0, native_audio=False)
    base = viewer.start()
    try:
        # Create a modular kit through the HTTP Kit Dev API
        c = requests.post(
            f"{base}/api/kits/create",
            json={
                "id": "echo-kit",
                "name": "Echo Kit",
                "kind": "module",
                "commands": ["/echo"],
                "script_code": "def on_command(cmd, arg, ctx): return {'reply': f'Echoed {arg}', 'mood': 'happy'}",
                "scripts_enabled": True,
            },
            timeout=5,
        ).json()
        assert c["ok"] is True

        # Invoke custom kit slash command via /api/chat!
        chat = requests.post(f"{base}/api/chat", json={"text": "/echo nova", "speak": False}, timeout=5).json()
        assert chat["ok"] is True
        assert chat["reply"] == "Echoed nova"

        # Trigger body interaction endpoint (head_click / grabbed / thrown / dropped)
        inter = requests.post(f"{base}/api/interact", json={"part": "grabbed", "speak": False}, timeout=5).json()
        assert inter["ok"] is True
        assert inter["animation"] == "grabbed_hand"

        thrown = requests.post(f"{base}/api/interact", json={"part": "thrown", "speak": False}, timeout=5).json()
        assert thrown["ok"] is True
        assert thrown["animation"] == "thrown"
        assert thrown["mood"] == "surprised"
        assert thrown["reply"]

        pat = requests.post(f"{base}/api/interact", json={"part": "headpat", "speak": False}, timeout=5).json()
        assert pat["ok"] is True
        assert pat["animation"] == "headpat"
        assert pat["reply"]

        tp = requests.post(f"{base}/api/interact", json={"part": "teleport", "speak": False}, timeout=5).json()
        assert tp["ok"] is True
        assert tp["reply"]

        # Verify state exposes communication_style, roaming, mute, and process RAM telemetry
        st = requests.get(f"{base}/api/state", timeout=5).json()
        assert st["config_summary"]["communication_style"] in ("neutral", "romantic", "business", "wild")
        assert "roaming_enabled" in st["config_summary"]
        assert "tts_muted" in st["config_summary"]
        assert st["resources"]["rss_mb"] >= 0.0

        # Muted voice skips TTS cleanly while keeping subtitle/state intact
        comp.cfg["tts_muted"] = True
        muted_res = comp.speak_line("Quiet check", mood="relaxed")
        assert muted_res["ok"] is True and muted_res.get("muted") is True
    finally:
        viewer.stop()
        comp.store.close()
