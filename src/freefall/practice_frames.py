"""Practice runs keep the frames the planner saw, so a failed run can be replayed.

Only when the window guard is on (FREEFALL_ONLY_WINDOWS), and only the run's own windows:
everything else on the screen (the desktop, the taskbar, any other window, also where it
lies over ours) is painted black before anything is written. Pixels stay where they were,
so logged click points still land on the same spot of a saved frame.
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable

Rect = tuple[float, float, float, float]   # left, top, right, bottom in screen pixels
EDGE = 3   # screen px


def mask(width: int, height: int, display: Rect, windows: list[tuple[Rect, bool]]):
    """A PIL "L" mask of the frame: 255 where one of our windows shows, 0 elsewhere.

    `windows` are visible top-level windows from the BOTTOM of the z-order to the top,
    each with whether it is ours; a later (higher) window covers an earlier one."""
    from PIL import Image, ImageDraw

    m = Image.new("L", (width, height), 0)
    draw = ImageDraw.Draw(m)
    dx, dy, dr, db = display
    sx, sy = width / (dr - dx), height / (db - dy)
    for (l, t, r, b), ours in windows:
        # Ours shrinks by EDGE screen px and any other window grows by it, so borders and
        # shadows of a neighbour never show at the edge of what is kept.
        e = -EDGE if ours else EDGE
        l, t, r, b = l - e, t - e, r + e, b + e
        if r <= l or b <= t:
            continue
        box = ((l - dx) * sx, (t - dy) * sy, (r - dx) * sx - 1, (b - dy) * sy - 1)
        if box[2] < 0 or box[3] < 0 or box[0] >= width or box[1] >= height:
            continue
        draw.rectangle(box, fill=255 if ours else 0)
    return m


def masked_picture(jpeg: bytes, m) -> bytes:
    import io

    from PIL import Image

    img = Image.open(io.BytesIO(jpeg)).convert("RGB")
    if m.size != img.size:
        m = m.resize(img.size)
    out = Image.new("RGB", img.size, (0, 0, 0))
    out.paste(img, (0, 0), m)
    buf = io.BytesIO()
    out.save(buf, "PNG", optimize=True)   # lossless: black stays exactly black at our window's edge
    return buf.getvalue()


# The assistant's own see-through windows (the bar, the icon, the pointer and the glow it draws
# round the window it works in): left out of the mask, so what lies under them is kept or blacked
# out by its own window. Counted as someone else's, the glow blacked out the practice Sheet the
# agent was typing into in every saved frame, and the bar's clear margin the top of it.
from .pointer import GLOW_TITLE, POINTER_TITLE, SHOW_TITLE  # noqa: E402
from .winplatform import OWN_TITLES  # noqa: E402

SEE_THROUGH = frozenset(OWN_TITLES) | {GLOW_TITLE, POINTER_TITLE, SHOW_TITLE}


def visible_windows(own_titles: set[str]) -> list[tuple[Rect, bool]]:
    """Visible, uncloaked top-level windows bottom to top, by their visible frame (Windows).
    Only titles are compared here; no title of another window is kept or returned."""
    import ctypes
    from ctypes import wintypes

    u, dwm = ctypes.windll.user32, ctypes.windll.dwmapi
    found: list[tuple[Rect, bool]] = []
    EnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def keep(h, _):
        if not u.IsWindowVisible(h) or u.IsIconic(h):
            return True
        cloaked = wintypes.DWORD()
        dwm.DwmGetWindowAttribute(h, 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked))   # DWMWA_CLOAKED
        if cloaked.value:
            return True
        r = wintypes.RECT()
        if dwm.DwmGetWindowAttribute(h, 9, ctypes.byref(r), ctypes.sizeof(r)) != 0:      # visible frame
            u.GetWindowRect(h, ctypes.byref(r))
        if r.right - r.left <= 0 or r.bottom - r.top <= 0:
            return True
        buf = ctypes.create_unicode_buffer(256)
        u.GetWindowTextW(h, buf, 256)
        if buf.value in SEE_THROUGH:
            return True
        pid = wintypes.DWORD()
        u.GetWindowThreadProcessId(h, ctypes.byref(pid))
        style = u.GetWindowLongW(h, -16) & 0xFFFFFFFF                          # GWL_STYLE
        ex = u.GetWindowLongW(h, -20) & 0xFFFFFFFF                             # GWL_EXSTYLE
        # A pop-up with no title bar (Tk names its drop-down list "popdown", style WS_CHILD, ex
        # WS_EX_TOOLWINDOW) is a helper of its program, like an untitled one: counted as a
        # title, it made our own form's list black.
        popup = bool(style & 0xC0000000 or ex & 0x80) and (style & 0x00C00000) != 0x00C00000
        titled = bool(buf.value.strip()) and not popup
        found.append(((r.left, r.top, r.right, r.bottom), buf.value in own_titles, pid.value, titled))
        return True

    u.EnumWindows(EnumProc(keep), 0)          # top to bottom
    return own_helpers(found)[::-1]


def own_helpers(found):
    """(rect, ours) for each (rect, title is ours, process, has a title). A browser draws one of our
    practice pages with untitled helper windows of the same process over it: those count as ours.
    A process is trusted only if every titled window it shows is one of ours (a throwaway profile
    holds just our page); any untitled window of another process stays someone else's."""
    ours = {pid for _r, own, pid, _t in found if own}
    ours -= {pid for _r, own, pid, titled in found if titled and not own}
    return [(r, own or (not titled and pid in ours)) for r, own, pid, titled in found]


class FrameKeeper:
    """Writes the planner's frame of each turn, masked to our own windows, into the run folder.
    `windows()` is given to the capturer, which calls it at every grab."""

    def __init__(self, folder: Path, own_titles: set[str]):
        self.folder, self.own = Path(folder), set(own_titles)

    def windows(self) -> list[tuple[Rect, bool]]:
        return visible_windows(self.own)
        self.folder.mkdir(parents=True, exist_ok=True)

    def keep(self, frame, turn: int) -> Path | None:
        """Only with the window list taken at this frame's own grab (frame.meta["grab_windows"]):
        a list taken later could miss a window that was on screen then, or show what was
        behind one of ours that has moved since."""
        d = frame.display
        seen = frame.meta.get("grab_windows")
        if d is None or not seen:
            return None                      # no trusted picture of what was where: keep nothing
        try:
            m = mask(frame.width, frame.height, (d.x, d.y, d.x + d.width_pt, d.y + d.height_pt), seen)
            self.folder.mkdir(parents=True, exist_ok=True)
            path = self.folder / f"turn-{turn:02d}-seq{frame.seq}.png"
            path.write_bytes(masked_picture(frame.jpeg, m))
            return path
        except Exception:
            return None
