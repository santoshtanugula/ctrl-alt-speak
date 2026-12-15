"""Windows platform helpers: DPI awareness, monitors, cursor. ctypes only.

Uses only ctypes and user32/shcore, which ship with Windows and with the signed
python.org Python, so Smart App Control does not block them.

Coordinate space on Windows: physical pixels of the virtual desktop, origin at
the top-left of the primary monitor, Y down (secondary monitors can sit at
negative x or y). We make the process per-monitor DPI aware first so that
monitor rectangles, the cursor, screen capture and SendInput all agree on
physical pixels even with 125% / 150% scaling.
"""
from __future__ import annotations

import sys

from .types import DisplayGeometry

_dpi_done = False


def is_windows() -> bool:
    return sys.platform == "win32"


def ensure_dpi_aware() -> str:
    """Make this process per-monitor DPI aware (v2 if available). Idempotent."""
    global _dpi_done
    if _dpi_done or not is_windows():
        return "n/a"
    import ctypes

    user32 = ctypes.windll.user32
    result = "unaware"
    try:
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
        if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            result = "per-monitor v2"
    except Exception:
        pass
    if result == "unaware":
        try:
            if ctypes.windll.shcore.SetProcessDpiAwareness(2) == 0:  # PROCESS_PER_MONITOR_DPI_AWARE
                result = "per-monitor"
        except Exception:
            pass
    if result == "unaware":
        # Already set (by the manifest or an earlier call) also lands here: check.
        try:
            ctx = user32.GetThreadDpiAwarenessContext()
            if user32.AreDpiAwarenessContextsEqual(ctx, ctypes.c_void_p(-4)):
                result = "per-monitor v2"
        except Exception:
            pass
    _dpi_done = True
    return result


def _monitor_scale(hmon) -> float:
    import ctypes
    from ctypes import wintypes

    try:
        dx, dy = wintypes.UINT(), wintypes.UINT()
        if ctypes.windll.shcore.GetDpiForMonitor(hmon, 0, ctypes.byref(dx), ctypes.byref(dy)) == 0:
            return dx.value / 96.0
    except Exception:
        pass
    return 1.0


def list_displays() -> list[DisplayGeometry]:
    """All monitors in physical pixels. Primary first, then left-to-right.

    width_pt/height_pt hold PHYSICAL pixels here (the global unit on Windows),
    and `scale` holds the Windows scaling factor (1.5 at 150%) for display only.
    """
    ensure_dpi_aware()
    import ctypes
    from ctypes import wintypes

    class MONITORINFOEXW(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                    ("dwFlags", wintypes.DWORD), ("szDevice", wintypes.WCHAR * 32)]

    user32 = ctypes.windll.user32
    found: list[DisplayGeometry] = []
    MonitorEnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC,
                                         ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)

    def _cb(hmon, _hdc, _rect, _data):
        info = MONITORINFOEXW()
        info.cbSize = ctypes.sizeof(MONITORINFOEXW)
        if user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
            r = info.rcMonitor
            found.append(DisplayGeometry(
                display_id=len(found) + 1,
                x=float(r.left), y=float(r.top),
                width_pt=float(r.right - r.left), height_pt=float(r.bottom - r.top),
                scale=_monitor_scale(hmon),
                is_main=bool(info.dwFlags & 1),  # MONITORINFOF_PRIMARY
            ))
        return True

    user32.EnumDisplayMonitors(None, None, MonitorEnumProc(_cb), 0)
    found.sort(key=lambda d: (not d.is_main, d.x, d.y))
    return found


def cursor_position() -> tuple[float, float]:
    ensure_dpi_aware()
    import ctypes
    from ctypes import wintypes

    p = wintypes.POINT()
    ctypes.windll.user32.GetCursorPos(ctypes.byref(p))
    return float(p.x), float(p.y)


def virtual_desktop():
    """Bounding box of all monitors (for SendInput normalisation)."""
    from .act.win32input import VirtualDesktop

    ensure_dpi_aware()
    import ctypes

    m = ctypes.windll.user32.GetSystemMetrics
    # SM_XVIRTUALSCREEN 76, SM_YVIRTUALSCREEN 77, SM_CXVIRTUALSCREEN 78, SM_CYVIRTUALSCREEN 79
    return VirtualDesktop(m(76), m(77), m(78), m(79))


def make_live_backend():
    """The OS input backend for --live on this platform."""
    if is_windows():
        from .act.win32input import Win32Backend

        return Win32Backend()
    from .act.quartz import QuartzBackend

    return QuartzBackend()
