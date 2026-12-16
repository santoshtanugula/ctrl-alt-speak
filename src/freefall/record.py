"""A small recording of ONE window of our own (the test pad), saved as a GIF.

Used by `selftest --live --record out.gif` so a result can be shown, not just
claimed. Only the named window's rectangle is captured, and only while that
window is the one in front: if anything else comes to the front, those frames
are skipped, so nothing else on the screen can end up in the picture.
"""
from __future__ import annotations

import hashlib
import threading
import time
from pathlib import Path
from typing import Callable

MAX_WIDTH = 640
CAPTION_H = 44
EDGE = 10  # pixels kept clear of the window edge


def window_box(title: str) -> tuple[int, int, int, int] | None:
    """Screen rectangle of the window with this exact title, only while it is in front."""
    from . import winplatform as wp

    if not wp.is_windows():
        return None
    front = wp.foreground_window()
    if not front or front[0] != title:
        return None
    hwnd = wp.find_window(title)
    if not hwnd:
        return None
    import ctypes
    from ctypes import wintypes

    # The inside of the window only, a little in from its edge: the outer frame has
    # invisible resize borders and rounded corners that show what is behind it.
    wp.ensure_dpi_aware()
    u = ctypes.windll.user32
    r, p = wintypes.RECT(), wintypes.POINT(0, 0)
    if not u.GetClientRect(wintypes.HWND(hwnd), ctypes.byref(r)) or not u.ClientToScreen(wintypes.HWND(hwnd), ctypes.byref(p)):
        return None
    return inset((p.x, p.y, p.x + r.right, p.y + r.bottom))


def inset(box: tuple[int, int, int, int], by: int = EDGE) -> tuple[int, int, int, int] | None:
    left, top, right, bottom = box[0] + by, box[1] + by, box[2] - by, box[3] - by
    return (left, top, right, bottom) if right - left >= 40 and bottom - top >= 40 else None


def grab_box(box: tuple[int, int, int, int]):
    import mss
    from PIL import Image

    left, top, right, bottom = box
    with mss.mss() as s:
        shot = s.grab({"left": left, "top": top, "width": right - left, "height": bottom - top})
    return Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")


def _font(size: int):
    from PIL import ImageFont

    for name in ("segoeui.ttf", "arial.ttf", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def with_caption(frame, text: str):
    """The frame, at most MAX_WIDTH wide, with one line of text under it."""
    from PIL import Image, ImageDraw

    if frame.width > MAX_WIDTH:
        frame = frame.resize((MAX_WIDTH, round(frame.height * MAX_WIDTH / frame.width)))
    out = Image.new("RGB", (frame.width, frame.height + CAPTION_H), (15, 20, 32))
    out.paste(frame, (0, 0))
    ImageDraw.Draw(out).text((12, frame.height + 11), text[:80], fill=(232, 236, 244), font=_font(17))
    return out


class WindowRecorder:
    def __init__(self, title: str, every: float = 0.2, box_of: Callable = window_box, grab: Callable = grab_box,
                 clock: Callable[[], float] = time.monotonic, spool: Path | None = None):
        self.title, self.every, self.box_of, self.grab, self.clock = title, every, box_of, grab, clock
        # (seconds since start, picture). With `spool`, each picture goes to a PNG there and this
        # holds its path: a 2-minute full-screen demo at 12 fps is several GB of pictures in memory
        # (a real recording ran out of memory).
        self.frames: list[tuple[float, object]] = []
        self.spool = spool
        self._last: bytes | None = None
        self.skipped = 0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._t0 = 0.0

    def snap(self) -> bool:
        """Take one frame now. False when the window was not in front (nothing is kept)."""
        box = self.box_of(self.title)
        if box is None:
            self.skipped += 1
            return False
        try:
            picture = self.grab(box)
        except Exception:
            self.skipped += 1
            return False
        t = self.clock() - self._t0
        digest = hashlib.blake2b(repr(picture.size).encode() + picture.tobytes(), digest_size=16).digest()
        if self.frames and digest == self._last:
            return True  # nothing changed: the last frame simply stays on longer
        self._last = digest
        if self.spool is not None:
            self.spool.mkdir(parents=True, exist_ok=True)
            path = self.spool / f"{len(self.frames):05d}.png"
            picture.save(path, compress_level=1)
            picture = path
        self.frames.append((t, picture))
        return True

    def start(self) -> None:
        self._t0 = self.clock()

        def loop():
            while not self._stop.is_set():
                self.snap()
                self._stop.wait(self.every)

        self._thread = threading.Thread(target=loop, daemon=True)
        self._thread.start()

    def stop(self) -> float:
        self._stop.set()
        if self._thread:
            self._thread.join(3)
        return self.clock() - self._t0

    def save(self, path: Path, caption: str, total: float | None = None, hold_last: float = 2.5) -> bool:
        """Write the GIF. Each frame shows the caption and the real time since the start."""
        if not self.frames:
            return False
        total = total if total is not None else self.frames[-1][0]
        size = self.frames[0][1].size
        pictures, durations = [], []
        for i, (t, picture) in enumerate(self.frames):
            if picture.size != size:
                continue  # the window was resized mid-way: keep the GIF one size
            until = self.frames[i + 1][0] if i + 1 < len(self.frames) else total
            pictures.append(with_caption(picture, f"{caption}   {t:4.1f} s"))
            durations.append(max(60, int((until - t) * 1000)))
        durations[-1] += int(hold_last * 1000)
        path.parent.mkdir(parents=True, exist_ok=True)
        pictures[0].save(path, save_all=True, append_images=pictures[1:], duration=durations, loop=0, optimize=True)
        return True
