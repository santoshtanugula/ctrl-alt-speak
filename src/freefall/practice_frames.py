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
        box = ((l - dx) * sx, (t - dy) * sy, (r - dx) * sx - 1, (b - dy) * sy - 1)
        if box[2] < 0 or box[3] < 0 or box[0] >= width or box[1] >= height:
            continue
        draw.rectangle(box, fill=255 if ours else 0)
    return m


def masked_jpeg(jpeg: bytes, m) -> bytes:
    import io

    from PIL import Image

    img = Image.open(io.BytesIO(jpeg)).convert("RGB")
    if m.size != img.size:
        m = m.resize(img.size)
    out = Image.new("RGB", img.size, (0, 0, 0))
    out.paste(img, (0, 0), m)
    buf = io.BytesIO()
    out.save(buf, "JPEG", quality=80)
    return buf.getvalue()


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
        found.append(((r.left, r.top, r.right, r.bottom), buf.value in own_titles))
        return True

    u.EnumWindows(EnumProc(keep), 0)          # top to bottom
    return found[::-1]


class FrameKeeper:
    """Writes the planner's frame of each turn, masked to our own windows, into the run folder."""

    def __init__(self, folder: Path, own_titles: set[str],
                 windows: Callable[[set[str]], list[tuple[Rect, bool]]] = visible_windows):
        self.folder, self.own, self.windows = Path(folder), set(own_titles), windows
        self.folder.mkdir(parents=True, exist_ok=True)

    def keep(self, frame, turn: int) -> Path | None:
        d = frame.display
        if d is None:
            return None                      # no idea where the frame sits: keep nothing
        try:
            m = mask(frame.width, frame.height, (d.x, d.y, d.x + d.width_pt, d.y + d.height_pt),
                     self.windows(self.own))
            path = self.folder / f"turn-{turn:02d}-seq{frame.seq}.jpg"
            path.write_bytes(masked_jpeg(frame.jpeg, m))
            return path
        except Exception:
            return None
