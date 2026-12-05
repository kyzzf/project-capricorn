"""Full-screen transparent click-through native desktop overlay for CAPRI (macOS Cocoa + Windows Win32).

Empty transparent desktop space passes clicks straight through to the apps behind Capri.
When the cursor hovers over Capri's live projected hit-zones (head, hands, arms, body) or the
head-click Console is open, mouse input engages immediately so you can click her head or grab-and-drag
her by her hands/arms anywhere across your monitor.
"""
from __future__ import annotations

import platform
import threading
import webbrowser
from typing import Any


def get_usable_screen_bounds() -> tuple[int, int, int, int, int]:
    """Return (x, top_y, width, height, full_screen_height) for the primary usable desktop area above Dock/taskbar."""
    if platform.system() == "Darwin":
        try:
            import AppKit
            screen = AppKit.NSScreen.mainScreen()
            frame = screen.frame()
            vf = screen.visibleFrame()
            full_h = int(frame.size.height)
            x = int(vf.origin.x)
            w = int(vf.size.width)
            h = int(vf.size.height)
            # Cocoa visibleFrame origin is bottom-left; convert to top-left Y for pywebview
            top_y = full_h - int(vf.origin.y + vf.size.height)
            return x, top_y, w, h, full_h
        except Exception:
            pass
    elif platform.system() == "Windows":
        try:
            import ctypes
            from ctypes import wintypes
            rect = wintypes.RECT()
            ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0)
            w = rect.right - rect.left
            h = rect.bottom - rect.top
            return rect.left, rect.top, w, h, rect.bottom
        except Exception:
            pass
    return 0, 25, 1440, 820, 900


def point_in_hit_rects(px: float, py: float, rects: list[dict[str, float]]) -> bool:
    """Pure hit-test helper (unit-tested independently of OS window APIs)."""
    for r in rects:
        rx = float(r.get("x", 0))
        ry = float(r.get("y", 0))
        rw = float(r.get("w", 0))
        rh = float(r.get("h", 0))
        if rx <= px <= (rx + rw) and ry <= py <= (ry + rh):
            return True
    return False


class _OverlayBridge:
    """JS-to-Python bridge receiving Capri's live hit-zone rects and drag/console capture lock."""

    def __init__(self, win_x: int, win_top_y: int, win_w: int, win_h: int, full_h: int):
        self.window: Any = None
        self.win_x = win_x
        self.win_top_y = win_top_y
        self.win_w = win_w
        self.win_h = win_h
        self.full_h = full_h
        self._lock = threading.Lock()
        self._rects: list[dict[str, float]] = []
        self._force_capture: bool = False
        self._ignoring: bool = True

    def set_hit_rects(self, rects: list[dict[str, float]], force_capture: bool = False) -> None:
        with self._lock:
            self._rects = list(rects or [])
            self._force_capture = bool(force_capture)

    def should_capture_mouse(self, local_x: float, local_y: float) -> bool:
        with self._lock:
            if self._force_capture:
                return True
            if not self._rects:
                return False
            return point_in_hit_rects(local_x, local_y, self._rects)

    def quit_app(self) -> None:
        if self.window is not None:
            self.window.destroy()


def _install_macos_clickthrough(window: Any, bridge: _OverlayBridge, hz: int = 30) -> None:
    if platform.system() != "Darwin":
        return
    try:
        import AppKit
        import Foundation
        import objc

        native = getattr(window, "native", None)
        if native is None:
            return

        native.setHasShadow_(False)
        native.setOpaque_(False)
        native.setBackgroundColor_(AppKit.NSColor.clearColor())
        native.setLevel_(AppKit.NSFloatingWindowLevel)
        # CanJoinAllSpaces (1 << 0) | FullScreenAuxiliary (1 << 8)
        native.setCollectionBehavior_((1 << 0) | (1 << 8))
        native.setIgnoresMouseEvents_(True)

        class _HitPoller(Foundation.NSObject):
            def tick_(self, _timer):
                try:
                    pt = AppKit.NSEvent.mouseLocation()
                    # Convert global Cocoa bottom-left (pt.x, pt.y) -> window top-left local coords
                    wframe = native.frame()
                    local_x = float(pt.x - wframe.origin.x)
                    local_y = float((wframe.origin.y + wframe.size.height) - pt.y)
                    capture = bridge.should_capture_mouse(local_x, local_y)
                    want_ignore = not capture
                    if want_ignore != bridge._ignoring:
                        bridge._ignoring = want_ignore
                        native.setIgnoresMouseEvents_(want_ignore)
                except Exception:
                    pass

        poller = _HitPoller.alloc().init()
        interval = 1.0 / max(10, min(60, hz))
        timer = Foundation.NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
            interval, poller, objc.selector(_HitPoller.tick_, signature=b"v@:@"), None, True
        )
        # Keep strong references on the bridge so PyObjC never garbage-collects the timer
        bridge._macos_poller = poller
        bridge._macos_timer = timer
    except Exception as exc:
        print(f"[overlay] macOS click-through setup warning: {exc}")


def launch_overlay(url: str, cfg: dict[str, Any]) -> None:
    """Launch Capri in a full-screen transparent click-through native desktop window."""
    ocfg = cfg.get("overlay", {})
    overlay_url = f"{url}/?overlay=1"
    try:
        import webview
    except ImportError:
        print("[overlay] pywebview not installed. Opening browser fallback:", url)
        webbrowser.open(url)
        return

    fullscreen_ct = bool(ocfg.get("fullscreen_clickthrough", True))
    if fullscreen_ct:
        x, y, w, h, full_h = get_usable_screen_bounds()
    else:
        _, _, sw, sh, full_h = get_usable_screen_bounds()
        w = int(ocfg.get("fallback_width", 420))
        h = int(ocfg.get("fallback_height", 520))
        x = max(0, sw - w - 18)
        y = max(0, sh - h)

    bridge = _OverlayBridge(x, y, w, h, full_h)
    window = webview.create_window(
        title=str(cfg.get("name", "Capri")),
        url=overlay_url,
        js_api=bridge,
        width=w,
        height=h,
        x=x,
        y=y,
        frameless=bool(ocfg.get("frameless", True)),
        easy_drag=False,  # Hand/arm dragging moves Capri inside the full-screen transparent stage!
        shadow=False,
        focus=False,
        on_top=bool(ocfg.get("always_on_top", True)),
        transparent=bool(ocfg.get("transparent", True)),
        resizable=False,
        background_color="#000000",
    )
    bridge.window = window
    hz = int(ocfg.get("hit_test_hz", 30))

    def _on_loaded():
        if fullscreen_ct:
            _install_macos_clickthrough(window, bridge, hz=hz)

    webview.start(_on_loaded, debug=False)
