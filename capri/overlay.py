"""Full-screen transparent click-through native desktop overlay for CAPRI (macOS Cocoa + Windows Win32 + Linux GTK).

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


def _enable_windows_dpi_awareness() -> None:
    if platform.system() != "Windows":
        return
    try:
        import ctypes
        try:
            # PROCESS_PER_MONITOR_DPI_AWARE = 2
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def _get_windows_scale(hwnd: int | None = None) -> float:
    if platform.system() != "Windows":
        return 1.0
    try:
        import ctypes
        user32 = ctypes.windll.user32
        dpi = 0
        if hwnd and hasattr(user32, "GetDpiForWindow"):
            dpi = int(user32.GetDpiForWindow(hwnd))
        if not dpi and hasattr(user32, "GetDpiForSystem"):
            dpi = int(user32.GetDpiForSystem())
        if dpi > 0:
            return dpi / 96.0
    except Exception:
        pass
    return 1.0


def _linux_supports_gtk_clickthrough() -> bool:
    if platform.system() != "Linux":
        return False
    try:
        import cairo  # noqa: F401
        import gi
        gi.require_version("Gtk", "3.0")
        from gi.repository import Gdk, GLib, Gtk  # noqa: F401
        return True
    except Exception:
        return False


def get_usable_screen_bounds() -> tuple[int, int, int, int, int]:
    """Return logical (x, top_y, width, height, full_screen_height) for the primary usable desktop area."""
    sys_name = platform.system()
    if sys_name == "Darwin":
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
    elif sys_name == "Windows":
        try:
            import ctypes
            from ctypes import wintypes
            _enable_windows_dpi_awareness()
            scale = _get_windows_scale()
            rect = wintypes.RECT()
            # SPI_GETWORKAREA returns usable area above the Windows Taskbar in physical pixels
            ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0)
            full_h_phys = int(ctypes.windll.user32.GetSystemMetrics(1))
            # pywebview 6 WinForms multiplies initial_x/y/width/height by DPI scale -> return logical pixels!
            x = int(round(rect.left / scale))
            y = int(round(rect.top / scale))
            w = int(round((rect.right - rect.left) / scale))
            h = int(round((rect.bottom - rect.top) / scale))
            full_h = int(round((full_h_phys or rect.bottom) / scale))
            return x, y, w, h, full_h
        except Exception:
            pass
    elif sys_name == "Linux":
        try:
            import gi
            gi.require_version("Gdk", "3.0")
            from gi.repository import Gdk
            display = Gdk.Display.get_default()
            if display is not None:
                monitor = display.get_primary_monitor() or display.get_monitor(0)
                if monitor is not None:
                    wa = monitor.get_workarea()
                    geo = monitor.get_geometry()
                    return int(wa.x), int(wa.y), int(wa.width), int(wa.height), int(geo.height)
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


def physical_to_local_logical(
    cursor_x: float,
    cursor_y: float,
    win_left: float,
    win_top: float,
    dpi_scale: float = 1.0,
) -> tuple[float, float]:
    """Convert Win32 physical screen coords + window origin to logical CSS coords for hit-testing."""
    scale = max(0.5, float(dpi_scale or 1.0))
    return (float(cursor_x) - float(win_left)) / scale, (float(cursor_y) - float(win_top)) / scale


class _OverlayBridge:
    """JS-to-Python bridge receiving Capri's live hit-zone rects and drag/console capture lock."""

    def __init__(self, win_x: int, win_top_y: int, win_w: int, win_h: int, full_h: int):
        self._window: Any = None
        self.win_x = win_x
        self.win_top_y = win_top_y
        self.win_w = win_w
        self.win_h = win_h
        self.full_h = full_h
        self._lock = threading.Lock()
        self._rects: list[dict[str, float]] = []
        self._force_capture: bool = False
        self._ignoring: bool = True
        self._stop_event = threading.Event()
        self.tick_count: int = 0
        self.clickthrough_active: bool = False

    def set_hit_rects(self, rects: list[dict[str, float]], force_capture: bool = False) -> None:
        safe = sanitize_hit_rects(rects, self.win_w, self.win_h)
        with self._lock:
            self._rects = safe
            self._force_capture = bool(force_capture)

    def get_hit_rects_snapshot(self) -> tuple[list[dict[str, float]], bool]:
        with self._lock:
            return list(self._rects), self._force_capture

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

    def stop(self) -> None:
        self._stop_event.set()

    def quit_app(self) -> None:
        self._stop_event.set()
        if self._window is not None:
            self._window.destroy()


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


def _resolve_windows_hwnd(window: Any, title: str) -> tuple[int | None, Any]:
    """Resolve Win32 HWND + WinForms Form from a pywebview window."""
    native = getattr(window, "native", None)
    if native is None:
        try:
            from webview.platforms import winforms as wv_wf
            native = wv_wf.BrowserView.instances.get(getattr(window, "uid", None))
        except Exception:
            native = None
    if native is not None and hasattr(native, "Handle"):
        try:
            handle = native.Handle
            hwnd = int(handle.ToInt64()) if hasattr(handle, "ToInt64") else int(handle.ToInt32())
            if hwnd:
                return hwnd, native
        except Exception:
            pass
    try:
        import ctypes
        hwnd = int(ctypes.windll.user32.FindWindowW(None, title))
        if hwnd:
            return hwnd, native
    except Exception:
        pass
    return None, native


def _install_windows_clickthrough(
    window: Any,
    bridge: _OverlayBridge,
    title: str,
    hz: int = 30,
    loaded_event: threading.Event | None = None,
) -> None:
    """Install Windows Win32 + WebView2 transparency & 30Hz WS_EX_TRANSPARENT click-through."""
    if loaded_event is not None:
        loaded_event.wait(timeout=8.0)

    hwnd: int | None = None
    native: Any = None
    deadline = time.monotonic() + 8.0
    while hwnd is None and time.monotonic() < deadline:
        hwnd, native = _resolve_windows_hwnd(window, title)
        if hwnd is None:
            time.sleep(0.04)

    if not hwnd:
        print("[overlay] ERROR: Could not resolve Windows HWND; closing window to avoid blocking clicks.", flush=True)
        try:
            window.destroy()
        except Exception:
            pass
        return

    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        dwmapi = ctypes.windll.dwmapi
        GWL_EXSTYLE = -20
        WS_EX_TRANSPARENT = 0x00000020
        WS_EX_TOOLWINDOW = 0x00000080
        WS_EX_LAYERED = 0x00080000
        WS_EX_NOACTIVATE = 0x08000000
        LWA_ALPHA = 0x00000002
        HWND_TOPMOST = -1
        SWP_NOMOVE = 0x0002
        SWP_NOSIZE = 0x0001
        SWP_NOACTIVATE = 0x0010
        SWP_FRAMECHANGED = 0x0020
        SW_HIDE = 0
        SW_SHOWNOACTIVATE = 4
        VK_LBUTTON = 0x01
        # Windows 11 DWM attributes: disable pywebview's Mica gray backdrop, rounded corners, and border
        DWMWA_WINDOW_CORNER_PREFERENCE = 33
        DWMWCP_DONOTROUND = 1
        DWMWA_BORDER_COLOR = 34
        DWMWA_COLOR_NONE = 0xFFFFFFFE
        DWMWA_SYSTEMBACKDROP_TYPE = 38
        DWMSBT_NONE = 1

        class _MARGINS(ctypes.Structure):
            _fields_ = [
                ("cxLeftWidth", ctypes.c_int),
                ("cxRightWidth", ctypes.c_int),
                ("cyTopHeight", ctypes.c_int),
                ("cyBottomHeight", ctypes.c_int),
            ]

        # Use DWM per-pixel alpha glass (DwmExtendFrameIntoClientArea(-1) + BackColor=Black + DWMSBT_NONE)
        # instead of LWA_COLORKEY/TransparencyKey: WebView2 renders via DirectComposition outside the Form's
        # GDI surface, so LWA_COLORKEY makes 100% of WebView2 permanently click-through even without WS_EX_TRANSPARENT.
        # With DWM glass + WS_EX_LAYERED (LWA_ALPHA=255), toggling WS_EX_TRANSPARENT cleanly toggles clicks!
        if native is not None:
            try:
                import System
                from System.Drawing import Color

                def _apply_winforms() -> None:
                    try:
                        native.TransparencyKey = Color.Empty
                        native.BackColor = Color.Black
                        wv_ctrl = getattr(native, "webview", None)
                        if wv_ctrl is not None:
                            wv_ctrl.BackColor = Color.Black
                            wv_ctrl.DefaultBackgroundColor = Color.Transparent
                        native.TopMost = True
                        native.Invalidate(True)
                        native.Update()
                    except Exception as exc:
                        print(f"[overlay] Windows WinForms transparency apply warning: {exc}", flush=True)

                if getattr(native, "InvokeRequired", False):
                    native.Invoke(System.Action(_apply_winforms))
                else:
                    _apply_winforms()
            except Exception as exc:
                print(f"[overlay] Windows UI-thread invoke warning: {exc}", flush=True)

        # Allow the Console drawer to receive keyboard focus once the user clicks Capri's head
        try:
            window.focus = True
        except Exception:
            pass

        # Refresh HWND in case WinForms updated it before WebView2 settled
        refreshed_hwnd, _ = _resolve_windows_hwnd(window, title)
        if refreshed_hwnd:
            hwnd = refreshed_hwnd

        # Strip Windows 11 Mica backdrop / rounded corners / 1px border and extend DWM glass across full client area
        try:
            dwmapi.DwmSetWindowAttribute(
                hwnd, DWMWA_SYSTEMBACKDROP_TYPE, ctypes.byref(ctypes.c_int(DWMSBT_NONE)), 4
            )
            dwmapi.DwmSetWindowAttribute(
                hwnd, DWMWA_WINDOW_CORNER_PREFERENCE, ctypes.byref(ctypes.c_int(DWMWCP_DONOTROUND)), 4
            )
            dwmapi.DwmSetWindowAttribute(
                hwnd, DWMWA_BORDER_COLOR, ctypes.byref(ctypes.c_uint(DWMWA_COLOR_NONE)), 4
            )
            margins = _MARGINS(-1, -1, -1, -1)
            dwmapi.DwmExtendFrameIntoClientArea(hwnd, ctypes.byref(margins))
        except Exception:
            pass

        # Apply Win32 layered (LWA_ALPHA=255) + click-through + toolwindow (hides taskbar button) + topmost
        cur_style = int(user32.GetWindowLongW(hwnd, GWL_EXSTYLE))
        base_style = cur_style | WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
        user32.ShowWindow(hwnd, SW_HIDE)
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, base_style | WS_EX_TRANSPARENT)
        user32.SetLayeredWindowAttributes(hwnd, 0, 255, LWA_ALPHA)
        user32.ShowWindow(hwnd, SW_SHOWNOACTIVATE)
        user32.SetWindowPos(
            hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_FRAMECHANGED | SWP_NOACTIVATE
        )

        bridge._ignoring = True
        bridge.clickthrough_active = True
        print(f"[overlay] Windows Win32 click-through active (hwnd={hwnd}, {hz}Hz)", flush=True)

        interval = 1.0 / max(10, min(60, hz))

        def _poll_loop() -> None:
            pt = wintypes.POINT()
            rect = wintypes.RECT()
            while not bridge._stop_event.is_set():
                try:
                    if not user32.IsWindow(hwnd):
                        break
                    bridge.tick_count += 1
                    user32.GetCursorPos(ctypes.byref(pt))
                    user32.GetWindowRect(hwnd, ctypes.byref(rect))
                    scale = _get_windows_scale(hwnd)
                    local_x, local_y = physical_to_local_logical(pt.x, pt.y, rect.left, rect.top, scale)
                    pressed = (int(user32.GetAsyncKeyState(VK_LBUTTON)) & 0x8000) != 0
                    capture = bridge.should_capture_mouse(local_x, local_y, mouse_pressed=pressed)
                    want_ignore = not capture

                    cur = int(user32.GetWindowLongW(hwnd, GWL_EXSTYLE))
                    is_currently_ignoring = bool(cur & WS_EX_TRANSPARENT)
                    if want_ignore != is_currently_ignoring:
                        bridge._ignoring = want_ignore
                        new_style = (
                            (cur | WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE)
                            if want_ignore
                            else ((cur | WS_EX_LAYERED | WS_EX_TOOLWINDOW) & ~(WS_EX_TRANSPARENT | WS_EX_NOACTIVATE))
                        )
                        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, new_style)
                        user32.SetWindowPos(
                            hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_FRAMECHANGED | SWP_NOACTIVATE
                        )
                except Exception:
                    try:
                        cur = int(user32.GetWindowLongW(hwnd, GWL_EXSTYLE))
                        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, cur | WS_EX_LAYERED | WS_EX_TRANSPARENT)
                        bridge._ignoring = True
                    except Exception:
                        pass
                time.sleep(interval)

        t = threading.Thread(target=_poll_loop, daemon=True)
        t.start()
        bridge._win32_thread = t
    except Exception as exc:
        print(f"[overlay] Windows click-through setup warning: {exc}", flush=True)


def _install_linux_clickthrough(window: Any, bridge: _OverlayBridge, hz: int = 30) -> None:
    """Install Linux GTK3 compositor-level click-through via cairo.Region input_shape_combine_region."""
    gtk_win = None
    deadline = time.monotonic() + 8.0
    while gtk_win is None and time.monotonic() < deadline:
        gtk_win = getattr(window, "native", None)
        if gtk_win is None:
            time.sleep(0.04)

    if gtk_win is None:
        print("[overlay] ERROR: Could not resolve Linux GTK window.", flush=True)
        return

    try:
        import cairo
        import gi
        gi.require_version("Gtk", "3.0")
        from gi.repository import GLib

        last_sig: list[Any] = [None]

        def _apply_region() -> bool:
            if bridge._stop_event.is_set():
                return False
            try:
                bridge.tick_count += 1
                rects, force = bridge.get_hit_rects_snapshot()
                if force:
                    sig = ("force", bridge.win_w, bridge.win_h)
                    if sig != last_sig[0]:
                        last_sig[0] = sig
                        gtk_win.input_shape_combine_region(
                            cairo.Region(cairo.RectangleInt(0, 0, int(bridge.win_w), int(bridge.win_h)))
                        )
                    return True

                sig = tuple((int(r["x"]), int(r["y"]), int(r["w"]), int(r["h"])) for r in rects)
                if sig != last_sig[0]:
                    last_sig[0] = sig
                    region = cairo.Region()
                    for rx, ry, rw, rh in sig:
                        if rw > 0 and rh > 0:
                            region.union(cairo.RectangleInt(rx, ry, rw, rh))
                    gtk_win.input_shape_combine_region(region)
            except Exception:
                pass
            return True

        def _setup_on_gtk_main() -> bool:
            try:
                gtk_win.set_keep_above(True)
                gtk_win.set_skip_taskbar_hint(True)
                gtk_win.set_skip_pager_hint(True)
                gtk_win.stick()
                # Start strictly click-through with empty input region!
                gtk_win.input_shape_combine_region(cairo.Region())
                bridge.clickthrough_active = True
                interval_ms = max(16, int(1000 / max(10, min(60, hz))))
                GLib.timeout_add(interval_ms, _apply_region)
                print(f"[overlay] Linux GTK click-through active ({hz}Hz input_shape)", flush=True)
            except Exception as exc:
                print(f"[overlay] Linux GTK click-through setup error: {exc}", flush=True)
            return False

        GLib.idle_add(_setup_on_gtk_main)
    except Exception as exc:
        print(f"[overlay] Linux click-through setup warning: {exc}", flush=True)


def launch_overlay(url: str, cfg: dict[str, Any]) -> None:
    """Launch Capri in a transparent click-through native desktop window (macOS / Windows / Linux)."""
    ocfg = cfg.get("overlay", {})
    overlay_url = f"{url}/?overlay=1"
    try:
        import webview
    except ImportError:
        print("[overlay] pywebview not installed. Opening browser fallback:", url)
        webbrowser.open(url)
        return

    sys_name = platform.system()
    if sys_name == "Windows":
        import os
        os.environ.setdefault("WEBVIEW2_DEFAULT_BACKGROUND_COLOR", "0")
        _enable_windows_dpi_awareness()

    fullscreen_ct = bool(ocfg.get("fullscreen_clickthrough", True))
    # On Linux, only use full-screen click-through if GTK3 + cairo input_shape is available;
    # otherwise fall back safely to a compact corner window so clicks are NEVER blocked.
    if fullscreen_ct and sys_name == "Linux" and not _linux_supports_gtk_clickthrough():
        print("[overlay] Linux GTK/cairo input_shape unavailable; using safe corner overlay window.", flush=True)
        fullscreen_ct = False

    if fullscreen_ct:
        x, y, w, h, full_h = get_usable_screen_bounds()
    else:
        sx, sy, sw, sh, full_h = get_usable_screen_bounds()
        w = int(ocfg.get("fallback_width", 420))
        h = int(ocfg.get("fallback_height", 520))
        x = max(sx, sx + sw - w - 18)
        y = max(sy, sy + sh - h)

    title = str(cfg.get("name", "Capri"))
    bridge = _OverlayBridge(x, y, w, h, full_h)
    window = webview.create_window(
        title=title,
        url=overlay_url,
        js_api=bridge,
        width=w,
        height=h,
        x=x,
        y=y,
        frameless=bool(ocfg.get("frameless", True)),
        easy_drag=not fullscreen_ct,  # Fullscreen uses hand/arm drag; compact fallback allows easy window drag
        shadow=False,
        focus=False,
        on_top=bool(ocfg.get("always_on_top", True)),
        transparent=bool(ocfg.get("transparent", True)),
        resizable=False,
        background_color="#010203" if sys_name == "Windows" else "#000000",
    )
    bridge._window = window
    hz = int(ocfg.get("hit_test_hz", 30))
    loaded_event = threading.Event()
    try:
        window.events.loaded += loaded_event.set
    except Exception:
        loaded_event.set()

    def _on_started() -> None:
        if not fullscreen_ct:
            return
        if sys_name == "Darwin":
            _install_macos_clickthrough(window, bridge, hz=hz)
        elif sys_name == "Windows":
            _install_windows_clickthrough(window, bridge, title=title, hz=hz, loaded_event=loaded_event)
        elif sys_name == "Linux":
            _install_linux_clickthrough(window, bridge, hz=hz)

    try:
        webview.start(_on_started, debug=False)
    finally:
        bridge.stop()
