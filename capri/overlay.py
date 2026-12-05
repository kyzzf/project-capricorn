"""Full-screen transparent click-through native desktop overlay for CAPRI (macOS Cocoa + Windows Win32).

Empty transparent desktop space passes clicks straight through to the apps behind Capri.
When the cursor hovers over Capri's live projected hit-zones (head, hands, arms, body) or the
head-click Console is open, mouse input engages immediately so you can click her head or grab-and-drag
her by her hands/arms anywhere across your monitor.
"""
from __future__ import annotations

import platform
import threading
import time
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


def sanitize_hit_rects(
    rects: list[dict[str, float]] | None,
    win_w: int,
    win_h: int,
) -> list[dict[str, float]]:
    """Reject empty or bogus full-screen rects so an overlay can NEVER swallow the entire desktop."""
    clean: list[dict[str, float]] = []
    max_w = max(480.0, float(win_w) * 0.72)
    max_h = max(480.0, float(win_h) * 0.85)
    for r in rects or []:
        try:
            rx = float(r.get("x", 0))
            ry = float(r.get("y", 0))
            rw = float(r.get("w", 0))
            rh = float(r.get("h", 0))
        except (TypeError, ValueError):
            continue
        if rw <= 1 or rh <= 1:
            continue
        # Fail-safe: never allow a single hit rect to cover most of the monitor
        if rw > max_w and rh > max_h:
            continue
        clean.append({"x": rx, "y": ry, "w": rw, "h": rh})
    return clean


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
        self.tick_count: int = 0
        self.clickthrough_active: bool = False

    def set_hit_rects(self, rects: list[dict[str, float]], force_capture: bool = False) -> None:
        safe = sanitize_hit_rects(rects, self.win_w, self.win_h)
        with self._lock:
            self._rects = safe
            self._force_capture = bool(force_capture)

    def clear_force_capture(self) -> None:
        with self._lock:
            self._force_capture = False

    def should_capture_mouse(self, local_x: float, local_y: float, mouse_pressed: bool = True) -> bool:
        with self._lock:
            if self._force_capture:
                if mouse_pressed:
                    return True
                # Fail-safe: mouse button released outside window -> never stay stuck capturing!
                self._force_capture = False
            if not self._rects:
                return False
            return point_in_hit_rects(local_x, local_y, self._rects)

    def quit_app(self) -> None:
        if self.window is not None:
            self.window.destroy()


def _resolve_macos_nswindow(window: Any) -> Any:
    """Reliably fetch the Cocoa NSWindow for a pywebview Window across pywebview versions."""
    native = getattr(window, "native", None)
    if native is not None:
        return native
    try:
        from webview.platforms import cocoa as wv_cocoa
        bv = wv_cocoa.BrowserView.instances.get(getattr(window, "uid", None))
        if bv is not None and getattr(bv, "window", None) is not None:
            return bv.window
    except Exception:
        pass
    return None


def _install_macos_clickthrough(window: Any, bridge: _OverlayBridge, hz: int = 30) -> None:
    """Install macOS Cocoa click-through GUARANTEED on the main AppKit thread & main RunLoop."""
    if platform.system() != "Darwin":
        return

    # Wait briefly (from pywebview's worker thread) for the Cocoa NSWindow to exist
    native = None
    deadline = time.monotonic() + 8.0
    while native is None and time.monotonic() < deadline:
        native = _resolve_macos_nswindow(window)
        if native is None:
            time.sleep(0.03)

    if native is None:
        print("[overlay] ERROR: Could not resolve macOS NSWindow; closing window to avoid blocking clicks.", flush=True)
        try:
            window.destroy()
        except Exception:
            pass
        return

    try:
        import AppKit
        import Foundation
        import objc
        from PyObjCTools import AppHelper

        def _setup_on_main_thread() -> None:
            try:
                native.setHasShadow_(False)
                native.setOpaque_(False)
                native.setBackgroundColor_(AppKit.NSColor.clearColor())
                native.setLevel_(AppKit.NSFloatingWindowLevel)
                native.setHidesOnDeactivate_(False)
                # CanJoinAllSpaces (1 << 0) | FullScreenAuxiliary (1 << 8)
                native.setCollectionBehavior_((1 << 0) | (1 << 8))
                # Start strictly click-through everywhere until cursor enters Capri's tight hit box!
                native.setIgnoresMouseEvents_(True)
                bridge._ignoring = True

                class _HitPoller(Foundation.NSObject):
                    def tick_(self, _timer):
                        try:
                            bridge.tick_count += 1
                            pt = AppKit.NSEvent.mouseLocation()
                            pressed = int(AppKit.NSEvent.pressedMouseButtons()) != 0
                            wframe = native.frame()
                            local_x = float(pt.x - wframe.origin.x)
                            local_y = float((wframe.origin.y + wframe.size.height) - pt.y)
                            capture = bridge.should_capture_mouse(local_x, local_y, mouse_pressed=pressed)
                            want_ignore = not capture
                            if want_ignore != bridge._ignoring:
                                bridge._ignoring = want_ignore
                                native.setIgnoresMouseEvents_(want_ignore)
                        except Exception:
                            # Fail-safe: on any error, always stay click-through!
                            if not bridge._ignoring:
                                bridge._ignoring = True
                                native.setIgnoresMouseEvents_(True)

                poller = _HitPoller.alloc().init()
                interval = 1.0 / max(10, min(60, hz))
                timer = Foundation.NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_(
                    interval,
                    poller,
                    objc.selector(_HitPoller.tick_, signature=b"v@:@"),
                    None,
                    True,
                )
                # Attach directly to the MAIN AppKit RunLoop in CommonModes so it runs reliably at 30Hz!
                Foundation.NSRunLoop.mainRunLoop().addTimer_forMode_(
                    timer, Foundation.NSRunLoopCommonModes
                )
                bridge._macos_poller = poller
                bridge._macos_timer = timer
                bridge.clickthrough_active = bool(native.ignoresMouseEvents())
                print(
                    f"[overlay] macOS click-through active (ignoresMouseEvents={bridge.clickthrough_active}, {hz}Hz main RunLoop)",
                    flush=True,
                )
            except Exception as exc:
                print(f"[overlay] macOS main-thread click-through setup error: {exc}", flush=True)
                try:
                    native.setIgnoresMouseEvents_(True)
                except Exception:
                    pass

        AppHelper.callAfter(_setup_on_main_thread)
    except Exception as exc:
        print(f"[overlay] macOS click-through setup warning: {exc}", flush=True)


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

    def _on_started():
        if fullscreen_ct:
            _install_macos_clickthrough(window, bridge, hz=hz)

    webview.start(_on_started, debug=False)
