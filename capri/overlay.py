"""Optional native floating transparent always-on-top desktop overlay window via pywebview."""
from __future__ import annotations

import webbrowser
from typing import Any


def launch_overlay(url: str, cfg: dict[str, Any]) -> None:
    """Open CAPRI in a frameless transparent always-on-top desktop window (or fall back to browser)."""
    ocfg = cfg.get("overlay", {})
    overlay_url = f"{url}/?overlay=1"
    try:
        import webview
    except ImportError:
        print("[overlay] pywebview is not installed. Run `uv sync --extra overlay` for a native floating window.")
        print(f"[overlay] Opening CAPRI in your browser instead: {url}")
        webbrowser.open(url)
        return

    window = webview.create_window(
        title=str(cfg.get("name", "CAPRI")),
        url=overlay_url,
        width=int(ocfg.get("width", 440)),
        height=int(ocfg.get("height", 620)),
        frameless=bool(ocfg.get("frameless", True)),
        easy_drag=True,
        on_top=bool(ocfg.get("always_on_top", True)),
        transparent=bool(ocfg.get("transparent", True)),
        background_color="#000000",
    )
    _ = window
    webview.start(debug=False)
