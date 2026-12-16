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

import os

import re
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


def foreground_window() -> tuple[str, str] | None:
    """(window title, program name like "notepad") of the window that gets
    keyboard input right now. None off Windows or when nothing is in front."""
    if not is_windows():
        return None
    u = _win()
    hwnd = u.GetForegroundWindow()
    if not hwnd:
        return None
    return _title(u, hwnd), _app_of(hwnd)


def window_rect(hwnd: int) -> tuple[int, int, int, int] | None:
    """The visible frame of a window in screen pixels (no drop shadow), or None if it is gone,
    hidden or minimised."""
    if not is_windows() or not hwnd:
        return None
    import ctypes
    from ctypes import wintypes

    ensure_dpi_aware()
    u = _win()
    h = wintypes.HWND(hwnd)
    if not u.IsWindow(h) or not u.IsWindowVisible(h) or u.IsIconic(h):
        return None
    r = wintypes.RECT()
    try:
        ok = ctypes.WinDLL("dwmapi").DwmGetWindowAttribute(h, 9, ctypes.byref(r), ctypes.sizeof(r)) == 0
    except OSError:
        ok = False
    if not ok and not u.GetWindowRect(h, ctypes.byref(r)):
        return None
    return r.left, r.top, r.right, r.bottom


def app_of_hwnd(hwnd: int) -> str:
    return _app_of(hwnd) if is_windows() else ""


def foreground_hwnd() -> int | None:
    """Handle of the window in front. Two windows of one program can share a title
    (shown with two test pads on a real PC); only the handle tells them apart."""
    if not is_windows():
        return None
    return int(_win().GetForegroundWindow() or 0) or None


def front_popups() -> frozenset[int]:
    """Visible pop-up windows (no title bar) of the program in front, other than the front
    window itself: an open drop-down list. Tk and browsers draw these as their own top-level
    windows of the same process, often unowned."""
    if not is_windows():
        return frozenset()
    import ctypes
    from ctypes import wintypes

    u = _win()
    front = u.GetForegroundWindow()
    if not front:
        return frozenset()
    pid = wintypes.DWORD(0)
    u.GetWindowThreadProcessId(front, ctypes.byref(pid))
    found: set[int] = set()
    get_style = getattr(u, "GetWindowLongPtrW", None) or u.GetWindowLongW
    get_style.restype = ctypes.c_ssize_t

    def each(h, _):
        if h and h != front and u.IsWindowVisible(h):
            other = wintypes.DWORD(0)
            u.GetWindowThreadProcessId(h, ctypes.byref(other))
            if other.value == pid.value:
                style = get_style(h, -16) & 0xFFFFFFFF                  # GWL_STYLE
                ex = get_style(h, -20) & 0xFFFFFFFF                     # GWL_EXSTYLE
                # No title bar, and a pop-up, a tool window or (Tk's top-level list, probed on the
                # PC: style 0x56000008, ex 0x88) a top-level window marked WS_CHILD.
                if (style & 0x00C00000) != 0x00C00000 and (style & 0xC0000000 or ex & 0x80):
                    found.add(int(h))
        return True

    u.EnumWindows(ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(each), 0)
    return frozenset(found)


def window_rect(h: int) -> tuple[float, float, float, float] | None:
    """A window's screen rectangle in physical pixels (the process is DPI aware)."""
    if not is_windows():
        return None
    import ctypes
    from ctypes import wintypes

    r = wintypes.RECT()
    if not ctypes.windll.user32.GetWindowRect(wintypes.HWND(h), ctypes.byref(r)):
        return None
    return float(r.left), float(r.top), float(r.right), float(r.bottom)


def window_matches(want: str, window: tuple[str, str] | None) -> bool:
    """True when `want` names the window in front: part of its title or its program name."""
    if not window or not want.strip():
        return False
    w = want.strip().lower()
    title, app = window[0].lower(), window[1].lower()
    return w in title or (bool(app) and (w in app or app in w.replace(" ", "")))


def _win():
    """user32 with the argument types the window helpers need."""
    import ctypes
    from ctypes import wintypes

    u = ctypes.WinDLL("user32", use_last_error=True)
    u.GetForegroundWindow.restype = wintypes.HWND
    u.GetWindowTextW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    u.GetWindowTextLengthW.argtypes = (wintypes.HWND,)
    u.IsWindowVisible.argtypes = (wintypes.HWND,)
    u.IsIconic.argtypes = (wintypes.HWND,)
    u.ShowWindow.argtypes = (wintypes.HWND, ctypes.c_int)
    u.SetForegroundWindow.argtypes = (wintypes.HWND,)
    u.BringWindowToTop.argtypes = (wintypes.HWND,)
    u.GetWindowRect.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.RECT))
    u.GetWindowLongW.argtypes = (wintypes.HWND, ctypes.c_int)
    u.GetWindowLongW.restype = ctypes.c_long
    u.GetWindow.argtypes = (wintypes.HWND, ctypes.c_uint)
    u.GetWindow.restype = wintypes.HWND
    return u


def _title(u, hwnd) -> str:
    import ctypes

    n = u.GetWindowTextLengthW(hwnd)
    if n <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    u.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def _app_of(hwnd) -> str:
    """Program name of a window's process, like "notepad". "" when unknown."""
    import ctypes
    from ctypes import wintypes

    u = _win()
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    u.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = (
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD))
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    pid = wintypes.DWORD(0)
    u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    handle = kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(1024)
        path = ctypes.create_unicode_buffer(1024)
        if not kernel32.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(size)):
            return ""
        return path.value.replace("/", "\\").rsplit("\\", 1)[-1].rsplit(".", 1)[0].lower()
    finally:
        kernel32.CloseHandle(handle)


def window_labels(windows: list[tuple[str, str]], limit: int = 12, task: str = "") -> list[str]:
    """What the planner is shown for each open window (title, app), front to back.

    Titles carry private text (a note's first line, an email subject, a page
    title), and most of these windows are not even in the screenshot. So no
    title is ever sent: a window is named by its program, and several windows
    of one program are numbered front to back: chrome, chrome (2), chrome (3).
    The one exception is a window the user's own request names in full: that
    title came from the user, so it is shown as is (two unnamed "pythonw"
    windows made a model guess which one it was asked to type in)."""
    said = " ".join(task.split()).casefold()
    own = {t for t in os.environ.get("FREEFALL_ONLY_WINDOWS", "").split("|") if t}
    seen: dict[str, int] = {}
    out: list[str] = []
    for title, app in windows:
        app = app or "unknown"
        seen[app] = seen.get(app, 0) + 1
        name = " ".join(title.split())
        if title in own and " · " in name:
            # a practice run's own browser window ("Mail · Tinbird - Google Chrome"): its app name,
            # which is how the task names it ("In Mail"); made-up data, nothing private
            out.append(name.split(" · ", 1)[0])
        elif len(name) >= 4 and name.casefold() in said:
            out.append(name)
        else:
            out.append(app if seen[app] == 1 else f"{app} ({seen[app]})")
    return out[:limit]


def _top_windows() -> list[tuple[int, str]]:
    """(handle, title) of the windows a person could switch to, front to back."""
    import ctypes
    from ctypes import wintypes

    u = _win()
    dwm = None
    try:
        dwm = ctypes.WinDLL("dwmapi")
    except OSError:
        pass
    out: list[tuple[int, str]] = []
    EnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(hwnd, _lparam):
        if not u.IsWindowVisible(hwnd):
            return True
        title = _title(u, hwnd)
        if not title.strip():
            return True
        if u.GetWindowLongW(hwnd, -20) & 0x80:  # GWL_EXSTYLE & WS_EX_TOOLWINDOW
            return True
        if u.GetWindow(hwnd, 4):  # GW_OWNER: an owned popup, not a window of its own
            return True
        if dwm is not None:
            cloaked = wintypes.DWORD(0)  # DWMWA_CLOAKED: hidden store apps, other virtual desktops
            dwm.DwmGetWindowAttribute(wintypes.HWND(hwnd), 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
            if cloaked.value:
                return True
        out.append((int(hwnd), title))
        return True

    keep = EnumProc(cb)
    u.EnumWindows.argtypes = (EnumProc, wintypes.LPARAM)
    u.EnumWindows(keep, 0)
    return out


# The labels last shown to the planner, each with its window. Twins are numbered front to back, and
# that order changes as soon as another window comes forward: "python (2)" must still mean the window
# that was second when the planner read the list, not whichever is second when the line runs.
_SHOWN: dict[str, int] = {}


def list_windows(limit: int = 12, task: str = "") -> list[str]:
    """Privacy-trimmed labels of the open windows, front to back (see
    window_labels). Empty off Windows."""
    if not is_windows():
        return []
    try:
        windows = _top_windows()
        labels = window_labels([(t, _app_of(h)) for h, t in windows], len(windows), task)
        _SHOWN.clear()
        _SHOWN.update({label.casefold(): hwnd for label, (hwnd, _t) in zip(labels, windows)})
        return labels[:limit]
    except Exception:
        return []


def window_boxes() -> list[tuple[str, tuple[int, int, int, int], bool]]:
    """Every window on screen, front to back, as (program, box, solid) for the
    never-look list. Boxes are in screen pixels. `solid` is an ordinary opaque
    window; see-through and overlay windows are not, so they never uncover
    something that should stay hidden."""
    if not is_windows():
        return []
    import ctypes
    from ctypes import wintypes

    ensure_dpi_aware()
    u = _win()
    try:
        dwm = ctypes.WinDLL("dwmapi")
    except OSError:
        dwm = None
    out: list[tuple[str, tuple[int, int, int, int], bool]] = []
    EnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(hwnd, _lparam):
        if not u.IsWindowVisible(hwnd) or u.IsIconic(hwnd):
            return True
        r = wintypes.RECT()
        got = False
        if dwm is not None:
            cloaked = wintypes.DWORD(0)
            dwm.DwmGetWindowAttribute(wintypes.HWND(hwnd), 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
            if cloaked.value:
                return True
            got = dwm.DwmGetWindowAttribute(wintypes.HWND(hwnd), 9, ctypes.byref(r), ctypes.sizeof(r)) == 0
        if not got and not u.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(r)):
            return True
        if r.right <= r.left or r.bottom <= r.top:
            return True
        ex = u.GetWindowLongW(hwnd, -20)  # GWL_EXSTYLE
        solid = not ex & (0x80000 | 0x20 | 0x80) and bool(_title(u, hwnd).strip())  # LAYERED, TRANSPARENT, TOOLWINDOW
        out.append((_app_of(hwnd), (r.left, r.top, r.right, r.bottom), solid))
        return True

    keep = EnumProc(cb)
    u.EnumWindows.argtypes = (EnumProc, wintypes.LPARAM)
    u.EnumWindows(keep, 0)
    return out


OWN_TITLES = ("Ctrl+Alt+Speak icon", "Ctrl+Alt+Speak mark", "Ctrl+Alt+Speak bar", "Ctrl+Alt+Speak type box",
              "Ctrl+Alt+Speak bar pill")
PILL_TITLE = "Ctrl+Alt+Speak bar pill"   # bar.HIT_TITLE: it steps aside when the agent acts under it


def own_boxes() -> list[tuple[int, int, int, int]]:
    """Screen rectangles of the assistant's own floating windows (the icon, the
    circle overlay). The agent must never click these: a click on the icon is a
    tap, and a real run stopped its own task that way."""
    if not is_windows():
        return []
    import ctypes
    from ctypes import wintypes

    ensure_dpi_aware()
    u = _win()
    u.FindWindowW.restype = ctypes.c_void_p
    u.FindWindowW.argtypes = (ctypes.c_wchar_p, ctypes.c_wchar_p)
    out = []
    for title in OWN_TITLES:
        hwnd = u.FindWindowW(None, title)
        r = wintypes.RECT()
        if hwnd and u.IsWindowVisible(wintypes.HWND(hwnd)) and u.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(r)):
            out.append((r.left, r.top, r.right, r.bottom))
    return out


def own_window_at(x: int, y: int) -> str | bool | None:
    """Would a click at this screen point land on one of the assistant's own windows? Asks Windows
    the way the click itself will be routed (WindowFromPoint), so the clear, see-through margin
    round the bar does not count: a real run was refused a click on a sheet cell just under the
    bar, because the bar's window rectangle (with its shadow margin) covered it. Returns the title
    of our window there, False when it is not ours, None when it cannot tell."""
    if not is_windows():
        return None
    import ctypes
    from ctypes import wintypes

    ensure_dpi_aware()
    u = _win()
    u.WindowFromPoint.restype = ctypes.c_void_p
    u.WindowFromPoint.argtypes = (wintypes.POINT,)
    u.GetAncestor.restype = ctypes.c_void_p
    u.GetAncestor.argtypes = (ctypes.c_void_p, ctypes.c_uint)
    h = u.WindowFromPoint(wintypes.POINT(int(x), int(y)))
    if not h:
        return None
    top = u.GetAncestor(h, 2) or h                                   # GA_ROOT
    title = _title(u, top)
    return title if title in OWN_TITLES else False


def window_titles(limit: int = 50) -> list[str]:
    """Full titles, front to back. For tests and local checks only: never sent to a model."""
    return [t for _h, t in _top_windows()[:limit]] if is_windows() else []


def find_window(want: str) -> int | None:
    """Handle of the open window `want` names. In order: an exact title, a
    label from the open-windows list ("notepad", "chrome (2)" = second chrome
    window from the front), then the front-most title that contains it."""
    w = want.strip().lower()
    if not w or not is_windows():
        return None
    windows = _top_windows()
    allowed = {t for t in os.environ.get("FREEFALL_ONLY_WINDOWS", "").split("|") if t}
    if allowed:
        # A practice run looks only among its own windows: "Mail" must find the practice Mail, never
        # a window of the person's whose title happens to contain the word.
        windows = [(h, t) for h, t in windows if t in allowed]
    for hwnd, title in windows:
        if title.strip().lower() == w:
            return hwnd
    if allowed:
        for hwnd, title in windows:
            if " · " in title and title.split(" · ", 1)[0].strip().lower() == w:
                return hwnd               # a practice web app by its app name: focus "Mail"
    shown = _SHOWN.get(want.strip().casefold())
    if shown is not None and any(h == shown for h, _t in windows):
        return shown                      # the window this label named when the list was shown
    m = re.fullmatch(r"(.+?)(?: \((\d+)\))?", w)
    app_part, nth = m.group(1).strip(), int(m.group(2) or 1)
    count = 0
    for hwnd, _title in windows:
        if _app_of(hwnd) == app_part:
            count += 1
            if count == nth:
                return hwnd
    for hwnd, title in windows:
        if w in title.lower():
            return hwnd
    return None


# Alt down, a key that means nothing, that key up, Alt up. A bare Alt down+up means "open
# the menu bar": the window that came to the front was left in menu mode and its menu loop
# swallowed the next key (on a real PC the first typed letter was lost 10 of 10 times in a
# classic edit box, a rich edit box and our test pad: "birch-9801" arrived as "irch-9801").
# 0xE8 is unassigned; with a key between down and up, Alt no longer opens the menu.
ALT_TAP = ((0x12, 0), (0xE8, 0), (0xE8, 2), (0x12, 2))  # 2 = KEYEVENTF_KEYUP


def in_menu_mode(hwnd: int) -> bool:
    """Is that window's thread in a menu loop (where the next key would be eaten)?"""
    import ctypes
    from ctypes import wintypes

    class GUITHREADINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD), ("hwndActive", wintypes.HWND),
                    ("hwndFocus", wintypes.HWND), ("hwndCapture", wintypes.HWND),
                    ("hwndMenuOwner", wintypes.HWND), ("hwndMoveSize", wintypes.HWND),
                    ("hwndCaret", wintypes.HWND), ("rcCaret", wintypes.RECT)]

    u = ctypes.windll.user32
    info = GUITHREADINFO()
    info.cbSize = ctypes.sizeof(info)
    thread = u.GetWindowThreadProcessId(wintypes.HWND(hwnd), None)
    if not thread or not u.GetGUIThreadInfo(thread, ctypes.byref(info)):
        return False
    return bool(info.flags & 0x4)  # GUI_INMENUMODE


def focus_window(want: str) -> bool:
    """Bring the named window to the front. True when Windows accepted it;
    the caller still checks foreground_window() before sending input."""
    import ctypes

    hwnd = find_window(want)
    if hwnd is None:
        return False
    import time

    from .act.win32input import OUR_TAG

    u = _win()
    u.keybd_event.argtypes = (ctypes.c_ubyte, ctypes.c_ubyte, ctypes.c_ulong, ctypes.c_size_t)
    if u.IsIconic(hwnd):
        u.ShowWindow(hwnd, 9)  # SW_RESTORE
    # A window that is still opening can take the front back a moment later (seen
    # on a slow machine), so check that the change held and ask again if not.
    for attempt in range(3):
        if not u.SetForegroundWindow(hwnd) or attempt:
            # Windows refuses focus changes from a background program unless it has
            # just sent input. A tap of Alt (tagged as ours) is the documented way in.
            for vk, flags in ALT_TAP:
                u.keybd_event(vk, 0, flags, OUR_TAG)
            u.BringWindowToTop(hwnd)
            u.SetForegroundWindow(hwnd)
        held = time.monotonic() + 0.25
        while time.monotonic() < held and u.GetForegroundWindow() == hwnd:
            time.sleep(0.05)
        if u.GetForegroundWindow() == hwnd:
            return True
    return False


def foreground_center() -> tuple[float, float] | None:
    """Middle of the window in front, in the same coordinates as the displays."""
    if not is_windows():
        return None
    from ctypes import byref, wintypes

    ensure_dpi_aware()
    u = _win()
    hwnd = u.GetForegroundWindow()
    r = wintypes.RECT()
    if not hwnd or not u.GetWindowRect(hwnd, byref(r)) or r.right <= r.left:
        return None
    return (r.left + r.right) / 2, (r.top + r.bottom) / 2
