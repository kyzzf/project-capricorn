"""Native floating transparent always-on-top taskbar-perched desktop app for CAPRI (via pywebview)."""
from __future__ import annotations

import platform
import webbrowser
from typing import Any


def compute_taskbar_position(width: int, height: int, cfg: dict[str, Any]) -> tuple[int, int]:
    """Compute top-left (x, y) so CAPRI sits directly above the macOS Dock or Windows/Linux taskbar."""
    ocfg = cfg.get("overlay", {})
    dock = str(ocfg.get("dock", "bottom-right")).lower()
    margin_x = int(ocfg.get("margin_x", 18))
    margin_y = int(ocfg.get("margin_y", 0))

    screen_w, screen_h = 1440, 900
    vis_x, vis_y_top, vis_w, vis_bottom = 0, 0, screen_w, screen_h - 80

    if platform.system() == "Darwin":
        try:
            import AppKit
            screen = AppKit.NSScreen.mainScreen()
            frame = screen.frame()
            vf = screen.visibleFrame()
            screen_w = int(frame.size.width)
            screen_h = int(frame.size.height)
            vis_x = int(vf.origin.x)
            vis_w = int(vf.size.width)
            # Cocoa origin is bottom-left; pywebview uses top-left coordinates.
            dock_height = int(vf.origin.y)
            vis_bottom = screen_h - dock_height
        except Exception:
            pass
    elif platform.system() == "Windows":
        try:
            import ctypes
            from ctypes import wintypes
            rect = wintypes.RECT()
            ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0)  # SPI_GETWORKAREA
            vis_x, vis_y_top = rect.left, rect.top
            vis_w = rect.right - rect.left
            vis_bottom = rect.bottom
        except Exception:
            pass

    if "left" in dock:
        x = vis_x + margin_x
    elif "center" in dock:
        x = vis_x + (vis_w - width) // 2
    else:
        x = vis_x + vis_w - width - margin_x

    y = max(vis_y_top, vis_bottom - height - margin_y)
    return int(x), int(y)


class _OverlayBridge:
    """JS-to-Python API exposed to CAPRI's desktop window for smooth expand/shrink & quit."""

    def __init__(self, cfg: dict[str, Any]):
        self.cfg = cfg
        self.window: Any = None
        ocfg = cfg.get("overlay", {})
        self.compact_size = (int(ocfg.get("width", 340)), int(ocfg.get("height", 390)))
        self.expanded_size = (int(ocfg.get("expanded_width", 470)), int(ocfg.get("expanded_height", 660)))

    def set_expanded(self, expanded: bool) -> dict[str, Any]:
        if self.window is None:
            return {"ok": False}
        w, h = self.expanded_size if expanded else self.compact_size
        x, y = compute_taskbar_position(w, h, self.cfg)
        try:
            self.window.resize(w, h)
            self.window.move(x, y)
            return {"ok": True, "width": w, "height": h}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def reposition_dock(self) -> dict[str, Any]:
        return self.set_expanded(False)

    def quit_app(self) -> None:
        if self.window is not None:
            self.window.destroy()


def _configure_macos_window(window: Any) -> None:
    """Keep CAPRI perched across macOS Spaces without a window box or drop shadow."""
    if platform.system() != "Darwin":
        return
    try:
        import AppKit
        native = getattr(window, "native", None)
        if native is None:
            return
        native.setHasShadow_(False)
        native.setOpaque_(False)
        native.setBackgroundColor_(AppKit.NSColor.clearColor())
        # CanJoinAllSpaces (1 << 0) | Stationary (1 << 4) | FullScreenAuxiliary (1 << 8)
        native.setCollectionBehavior_((1 << 0) | (1 << 8))
    except Exception:
        pass


def launch_overlay(url: str, cfg: dict[str, Any]) -> None:
    """Launch CAPRI as a native transparent always-on-top desktop companion perched on your taskbar."""
    ocfg = cfg.get("overlay", {})
    overlay_url = f"{url}/?overlay=1"
    try:
        import webview
    except ImportError:
        print("[overlay] pywebview is not installed. Run `uv sync` to install it.")
        print(f"[overlay] Opening CAPRI in browser fallback: {url}")
        webbrowser.open(url)
        return

    w = int(ocfg.get("width", 340))
    h = int(ocfg.get("height", 390))
    x, y = compute_taskbar_position(w, h, cfg)
    api = _OverlayBridge(cfg)

    window = webview.create_window(
        title=str(cfg.get("name", "CAPRI")),
        url=overlay_url,
        js_api=api,
        width=w,
        height=h,
        x=x,
        y=y,
        frameless=bool(ocfg.get("frameless", True)),
        easy_drag=True,
        shadow=False,
        focus=False,
        on_top=bool(ocfg.get("always_on_top", True)),
        transparent=bool(ocfg.get("transparent", True)),
        resizable=True,
        background_color="#000000",
    )
    api.window = window

    def _on_loaded():
        _configure_macos_window(window)

    webview.start(_on_loaded, debug=False)
