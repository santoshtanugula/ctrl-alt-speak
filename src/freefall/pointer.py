"""Our own pointer: you see where the agent is about to click, and which window it works in.

While a task acts, the bar shows a violet arrow (skin.render_cursor) that glides to each
click point just before the click, and a soft glow ring round the window being clicked.

- The task process (`run`) only sends "point at x, y" over a local socket and waits
  GLIDE_S, then clicks. Typing never waits. With no bar running, nothing waits.
- The bar process draws: two small windows that never take the keyboard, let every
  click through and are left out of every screenshot (so the agent never sees them).

Coordinates are physical screen pixels, the same ones the clicks use.
"""
from __future__ import annotations

import json
import os
import queue
import threading
import time
from pathlib import Path
from typing import Callable

GLIDE_S = 0.15          # the click waits this long for the arrow, no more
ANIM_S = 0.12           # the arrow's trip (shorter, so it has landed before the click)
GLOW_FADE_S = 0.6
HIDE_AFTER_S = 6.0      # no new point for this long: the arrow fades away
POINTER_TITLE = "Ctrl+Alt+Speak pointer"
GLOW_TITLE = "Ctrl+Alt+Speak glow"
SHOW_TITLE = "Ctrl+Alt+Speak show"
SHOW_S = 5.0            # how long a "show me" ring stays before it fades
FLASH_TITLE = "Ctrl+Alt+Speak flash"
FLASH_S = 0.9           # the mint glow round a part a jump brought up: shown, then eased out
CLICK_VERBS = {"click", "double", "drag"}


def outline_points(cx, cy, hw, hh, round_r=None, n=96):
    """A closed pen path: a circle (round_r None, hw is the radius) or a rounded rectangle of
    half-width hw and half-height hh with corner radius round_r, starting at the top middle."""
    import math

    if round_r is None:
        return [(cx + hw * math.cos(a / n * 2 * math.pi - math.pi / 2),
                 cy + hw * math.sin(a / n * 2 * math.pi - math.pi / 2)) for a in range(n + 1)]
    rr = max(1.0, min(round_r, hw, hh))
    corners = [(cx + hw - rr, cy - hh + rr, -90), (cx + hw - rr, cy + hh - rr, 0),
               (cx - hw + rr, cy + hh - rr, 90), (cx - hw + rr, cy - hh + rr, 180)]
    pts = [(cx, cy - hh)]
    for ox, oy, start in corners:
        for k in range(9):
            a = math.radians(start + k * 90 / 8)
            pts.append((ox + rr * math.cos(a), oy + rr * math.sin(a)))
    pts.append((cx, cy - hh))
    return pts


def service_path() -> Path:
    return Path.home() / ".freefall" / "pointer-service.json"


def ease(t: float) -> float:
    """Ease-out cubic: quick start, soft landing. 0..1 -> 0..1."""
    t = max(0.0, min(1.0, t))
    return 1 - (1 - t) ** 3


def glide_path(start: tuple[float, float] | None, end: tuple[float, float], t: float) -> tuple[float, float]:
    if start is None:
        return end
    k = ease(t)
    return start[0] + (end[0] - start[0]) * k, start[1] + (end[1] - start[1]) * k


# --------------------------------------------------------------- task side
class PointerClient:
    """Used by the executor: point(x, y) tells the bar and waits for the glide."""

    def __init__(self, port: int, token: str, glide_s: float = GLIDE_S, window_at=None):
        import socket

        self.token, self.glide_s = token, glide_s
        self.conn = socket.create_connection(("127.0.0.1", port), timeout=0.5)
        self.conn.settimeout(0.5)
        self.window_at = window_at or _window_box_at
        self.sent = 0

    def _send(self, msg: dict) -> bool:
        try:
            self.conn.sendall((json.dumps({"token": self.token, **msg}) + "\n").encode())
            return True
        except OSError:
            return False

    async def point(self, x: float, y: float, wait: bool = True, hold: float | None = None) -> float:
        """Show the arrow gliding to (x, y). Returns the seconds spent waiting."""
        import asyncio

        try:
            box = self.window_at(x, y)
        except Exception:
            box = None
        msg = {"point": [x, y], "glow": box}
        if hold:
            msg["hold"] = float(hold)          # a drag: the bar's pill stays out of the way this long
        if not self._send(msg):
            return 0.0
        self.sent += 1
        if not wait:
            return 0.0
        t0 = time.perf_counter()
        await asyncio.sleep(self.glide_s)
        return time.perf_counter() - t0

    def acted(self) -> bool:
        """The action went out: the bar's pill may take taps again at once."""
        return self._send({"acted": True})

    def show(self, x: float, y: float, r: float, label: str = "", box=None) -> bool:
        """Ring (x, y) with radius r and a short label: the user asked where something is.
        With the control's box (left, top, right, bottom) the outline fits it instead."""
        msg = {"show": [x, y, r], "label": str(label)[:60]}
        if box:
            msg["box"] = [float(v) for v in box]
        return self._send(msg)

    def done(self) -> None:
        self._send({"hide": True})
        try:
            self.conn.close()
        except OSError:
            pass


def connect(path: Path | None = None) -> PointerClient | None:
    """The bar's pointer, or None when no bar runs (then clicks never wait)."""
    if os.environ.get("FREEFALL_NO_POINTER") == "1":
        return None
    try:
        info = json.loads((path or service_path()).read_text(encoding="utf-8"))
        return PointerClient(int(info["port"]), str(info["token"]))
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _window_box_at(x: float, y: float) -> list[int] | None:
    """The top-level window under a point, as its visible box (physical pixels)."""
    import ctypes
    from ctypes import wintypes


    from .winplatform import ensure_dpi_aware

    ensure_dpi_aware()                                     # physical pixels, like the clicks
    u = ctypes.WinDLL("user32", use_last_error=True)       # own copy: typed calls, no clash
    u.WindowFromPoint.argtypes = (wintypes.POINT,)
    u.WindowFromPoint.restype = wintypes.HWND
    u.GetAncestor.argtypes = (wintypes.HWND, ctypes.c_uint)
    u.GetAncestor.restype = wintypes.HWND
    hwnd = u.WindowFromPoint(wintypes.POINT(int(x), int(y)))
    hwnd = u.GetAncestor(hwnd, 2) if hwnd else None        # GA_ROOT
    if not hwnd:
        return None
    buf = ctypes.create_unicode_buffer(256)
    u.GetWindowTextW(hwnd, buf, 256)
    from .winplatform import OWN_TITLES

    if buf.value in OWN_TITLES or buf.value in (POINTER_TITLE, GLOW_TITLE, SHOW_TITLE, "Ctrl+Alt+Speak settings"):
        return None
    r = wintypes.RECT()
    try:   # the visible frame, without the invisible resize border
        if ctypes.windll.dwmapi.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(r), ctypes.sizeof(r)) != 0:
            raise OSError
    except OSError:
        u.GetWindowRect(hwnd, ctypes.byref(r))
    return [r.left, r.top, r.right, r.bottom]


# ---------------------------------------------------------------- bar side
class PointerService:
    """Listens on 127.0.0.1 (token in the user's own folder) and hands each message to
    `deliver` on the socket's thread. The bar passes a function that wakes its UI thread."""

    def __init__(self, deliver: Callable[[dict], None], path: Path | None = None):
        import secrets
        import socket

        self.deliver, self.path = deliver, path or service_path()
        self.token = secrets.token_hex(16)
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.port = self.sock.getsockname()[1]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({"port": self.port, "token": self.token}), encoding="utf-8")
        self._stop = False
        threading.Thread(target=self._accept, daemon=True, name="pointer-service").start()

    def _accept(self) -> None:
        while not self._stop:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn) -> None:
        with conn, conn.makefile("rb") as f:
            for raw in f:
                try:
                    msg = json.loads(raw)
                except ValueError:
                    return
                if not isinstance(msg, dict) or msg.get("token") != self.token:
                    return
                clean = {}
                p = msg.get("point")
                if isinstance(p, list) and len(p) == 2 and all(isinstance(v, (int, float)) for v in p):
                    clean["point"] = (float(p[0]), float(p[1]))
                g = msg.get("glow")
                if isinstance(g, list) and len(g) == 4 and all(isinstance(v, (int, float)) for v in g):
                    clean["glow"] = tuple(int(v) for v in g)
                sh = msg.get("show")
                if isinstance(sh, list) and len(sh) == 3 and all(isinstance(v, (int, float)) for v in sh):
                    clean["show"] = (float(sh[0]), float(sh[1]), max(4.0, min(400.0, float(sh[2]))))
                    lab = msg.get("label")
                    clean["label"] = lab[:60] if isinstance(lab, str) and lab.isprintable() else ""
                    bx = msg.get("box")
                    if (isinstance(bx, list) and len(bx) == 4 and all(isinstance(v, (int, float)) for v in bx)
                            and 4 <= bx[2] - bx[0] <= 4000 and 4 <= bx[3] - bx[1] <= 3000):
                        clean["box"] = tuple(float(v) for v in bx)
                h = msg.get("hold")
                if "point" in clean and isinstance(h, (int, float)) and 0 < h <= 10:
                    clean["hold"] = float(h)
                if msg.get("acted") is True:
                    clean["acted"] = True
                if msg.get("hide"):
                    clean["hide"] = True
                if clean:
                    self.deliver(clean)

    def close(self) -> None:
        self._stop = True
        try:
            self.sock.close()
        except OSError:
            pass
        try:
            if json.loads(self.path.read_text(encoding="utf-8")).get("token") == self.token:
                self.path.unlink()
        except (OSError, ValueError):
            pass


def flash_picture(w: int, h: int, inset: int, s: float):
    """A soft mint rounded frame, `inset` pixels in from the picture's edge, glowing outward."""
    from PIL import Image, ImageDraw, ImageFilter

    from . import skin

    glow = Image.new("RGBA", (w, h), (*skin.MINT, 0))
    box = (inset, inset, w - inset, h - inset)
    rad = int(12 * s)
    ImageDraw.Draw(glow).rounded_rectangle(box, radius=rad, outline=(*skin.MINT, 220), width=max(3, int(6 * s)))
    glow = glow.filter(ImageFilter.GaussianBlur(max(2.0, 8 * s)))
    sharp = Image.new("RGBA", (w * 3, h * 3), (*skin.MINT, 0))      # drawn 3x and shrunk: smooth corners
    ImageDraw.Draw(sharp).rounded_rectangle(tuple(v * 3 for v in box), radius=rad * 3, fill=(*skin.MINT, 28),
                                            outline=(*skin.MINT, 255), width=max(3, int(2 * s * 3)))
    glow.alpha_composite(sharp.resize((w, h), Image.LANCZOS))
    return glow


def make_overlay(label: Callable[[], str], show_in_capture: bool = False):
    """The arrow and the glow, as two PySide6 windows. Returns an object with
    .deliver(msg) (thread-safe), .hide() and .close()."""
    from PySide6 import QtCore, QtGui, QtWidgets
    from PySide6.QtCore import Qt

    from . import skin

    def native(w, transparent=True):
        if os.name != "nt":
            return
        import ctypes

        u = ctypes.windll.user32
        hwnd = int(w.winId())
        ex = u.GetWindowLongW(hwnd, -20)
        # layered, click-through, no activate, tool window, topmost
        u.SetWindowLongW(hwnd, -20, ex | 0x80000 | (0x20 if transparent else 0) | 0x08000000 | 0x80 | 0x8)
        if not show_in_capture:
            u.SetWindowDisplayAffinity(hwnd, 0x11)

    def place(w, x, y, width, height):
        """Physical pixels, whatever the screen's scaling (Qt's own move() would scale)."""
        if os.name == "nt":
            import ctypes

            ctypes.windll.user32.SetWindowPos(int(w.winId()), -1, int(x), int(y), int(width), int(height),
                                              0x0010 | 0x0200)   # no activate, no owner z-order
        else:
            w.setGeometry(int(x), int(y), int(width), int(height))

    def scale_at(x, y) -> float:
        try:
            from .winplatform import list_displays

            for d in list_displays():
                if d.x <= x < d.x + d.width_pt and d.y <= y < d.y + d.height_pt:   # pixels on Windows
                    return float(d.scale)
        except Exception:
            pass
        return 1.0

    class Picture(QtWidgets.QWidget):
        def __init__(self, title):
            super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool |
                             Qt.WindowDoesNotAcceptFocus | Qt.WindowTransparentForInput)
            self.setWindowTitle(title)
            self.setAttribute(Qt.WA_TranslucentBackground)
            self.setAttribute(Qt.WA_ShowWithoutActivating)
            self.image = None
            self.opacity = 1.0

        def set_image(self, pil):
            self.image = QtGui.QImage(pil.tobytes("raw", "RGBA"), pil.width, pil.height,
                                      QtGui.QImage.Format_RGBA8888).copy()
            self.update()

        def paintEvent(self, _e):
            if self.image is None:
                return
            p = QtGui.QPainter(self)
            p.setOpacity(self.opacity)
            p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
            p.drawImage(self.rect(), self.image)
            p.end()

    class Overlay(QtCore.QObject):
        got = QtCore.Signal(dict)

        def __init__(self):
            super().__init__()
            self.arrow, self.glow = Picture(POINTER_TITLE), Picture(GLOW_TITLE)
            self.ring = Picture(SHOW_TITLE)
            self.flash = Picture(FLASH_TITLE)
            self.flash_t0 = 0.0
            self.ring_t0 = 0.0
            self.shown: list[tuple] = []          # (box, label) of each ring drawn (for checks)
            for w in (self.arrow, self.glow, self.ring, self.flash):
                w.show()
                native(w)
                w.hide()
            self.at: tuple[float, float] | None = None
            self.start = self.end = None
            self.t0 = 0.0
            self.last = 0.0
            self.scale = 0.0
            self.label = ""
            self.tip = (8, 6)
            self.glow_box = None
            self.glow_t0 = 0.0
            self.timer = QtCore.QTimer()
            self.timer.timeout.connect(self.tick)
            self.timer.start(16)
            self.got.connect(self.handle, Qt.QueuedConnection)
            self.times: list[float] = []      # seconds from message to the arrow arriving (for measuring)

        def deliver(self, msg: dict) -> None:   # any thread
            msg = dict(msg)
            msg["_t"] = time.perf_counter()
            self.got.emit(msg)

        def _arrow_image(self, x, y):
            s, lab = scale_at(x, y), label() or "Speak"
            if s != self.scale or lab != self.label:
                self.scale, self.label = s, lab
                img = skin.render_cursor(lab, s)
                self.arrow.set_image(img)
                self.arrow_size = img.size
                self.tip = (8 * s, 6 * s)

        def handle(self, msg: dict) -> None:
            if msg.get("hide"):
                self.hide()
                return
            if "show" in msg:
                self._draw_ring(*msg["show"], msg.get("label", ""), msg.get("box"))
                return
            if "flash" in msg:
                self._draw_flash(msg["flash"])
                return
            if "point" in msg:
                x, y = msg["point"]
                self._arrow_image(x, y)
                self.start, self.end, self.t0 = self.at, (x, y), time.perf_counter()
                self.sent_t = msg["_t"]
                self.last = time.perf_counter()
                self.arrow.opacity = 1.0
                if not self.arrow.isVisible():
                    self.arrow.show()
                    native(self.arrow)
            box = msg.get("glow")
            if box and box != self.glow_box:
                self.glow_box, self.glow_t0 = box, time.perf_counter()
                self._draw_glow(box)

        def _draw_glow(self, box):
            l, t, r, b = box
            s = scale_at((l + r) / 2, (t + b) / 2)
            pad = int(18 * s)
            w, h = r - l + 2 * pad, b - t + 2 * pad
            if w * h > 40_000_000 or w <= 0 or h <= 0:
                return
            from PIL import Image, ImageDraw, ImageFilter

            small = 4                                         # drawn small, blurred, scaled up
            img = Image.new("RGBA", (max(1, w // small), max(1, h // small)), (0, 0, 0, 0))
            d = ImageDraw.Draw(img)
            inset = pad / small
            d.rounded_rectangle((inset - 2, inset - 2, img.width - inset + 1, img.height - inset + 1),
                                radius=int(12 * s / small) + 2, outline=(*skin.MINT, 210), width=max(2, int(3 * s / small)))
            img = img.filter(ImageFilter.GaussianBlur(max(1.0, 5 * s / small)))
            ring = Image.new("RGBA", img.size, (0, 0, 0, 0))
            ImageDraw.Draw(ring).rounded_rectangle((inset - 1, inset - 1, img.width - inset, img.height - inset),
                                                   radius=int(10 * s / small) + 2, outline=(*skin.MINT, 255),
                                                   width=max(1, int(2 * s / small)))
            img.alpha_composite(ring)
            self.glow.set_image(img)                          # paintEvent scales it to the window
            self.glow.opacity = 0.0
            if not self.glow.isVisible():                     # show first: showing re-applies Qt's size
                self.glow.show()
                native(self.glow)
            place(self.glow, l - pad, t - pad, w, h)

        def _draw_flash(self, box):
            l, t, r, b = (int(v) for v in box)
            s = scale_at((l + r) / 2, (t + b) / 2)
            gap, pad = int(10 * s), int(22 * s)     # the frame sits `gap` outside the part, glow beyond it
            w, h = r - l + 2 * (gap + pad), b - t + 2 * (gap + pad)
            if w <= 0 or h <= 0 or w * h > 20_000_000:
                return
            self.flash.set_image(flash_picture(w, h, pad, s))
            self.flash.opacity = 1.0
            if not self.flash.isVisible():
                self.flash.show()
                native(self.flash)
            place(self.flash, l - gap - pad, t - gap - pad, w, h)
            self.flash_t0 = time.perf_counter()

        def _draw_ring(self, x, y, r, label, box=None):
            from PIL import Image, ImageDraw

            s = scale_at(x, y)
            f = skin.font("Instrument-600", int(14 * s))
            tw = int(ImageDraw.Draw(Image.new("L", (1, 1))).textlength(label, font=f)) if label else 0
            pad = int(16 * s)
            if box:                                   # fit the control, a little outside it
                gap = 7 * s
                hw, hh = (box[2] - box[0]) / 2 + gap, (box[3] - box[1]) / 2 + gap
                x, y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
            else:
                hw = hh = r
            w = int(2 * hw + 2 * pad + (tw + 40 * s if label else 0))
            h = int(2 * hh + 2 * pad)
            cx, cy = pad + hw, pad + hh
            pts = outline_points(cx, cy, hw, hh, round_r=None if not box else min(14 * s, hh))
            img = skin.render_ink(pts, (w, h), s)
            if label:
                d = ImageDraw.Draw(img)
                lx, ly = cx + hw + 10 * s, cy - 13 * s
                d.rounded_rectangle((lx, ly, lx + tw + 22 * s, ly + 26 * s), int(13 * s), fill=(*skin.VIOLET, 255))
                d.text((lx + 11 * s, ly + 13 * s), label, font=f, fill=(255, 255, 255, 255), anchor="lm")
            self.ring.set_image(img)
            self.ring.opacity = 1.0
            if not self.ring.isVisible():
                self.ring.show()
                native(self.ring)
            place(self.ring, x - cx, y - cy, w, h)
            self.ring_t0 = time.perf_counter()
            self.shown.append(((round(x - hw), round(y - hh), round(x + hw), round(y + hh)), label))

        def tick(self):
            now = time.perf_counter()
            if self.flash.isVisible():
                k = (now - self.flash_t0) / FLASH_S
                self.flash.opacity = max(0.0, 1 - k * k * (3 - 2 * k)) if k < 1 else 0.0   # holds, then eases away
                self.flash.update()
                if self.flash.opacity <= 0:
                    self.flash.hide()
            if self.ring.isVisible():
                age = now - self.ring_t0
                if age > SHOW_S:
                    self.ring.opacity = max(0.0, 1 - (age - SHOW_S) / 0.5)
                    self.ring.update()
                    if self.ring.opacity <= 0:
                        self.ring.hide()
            if self.end is not None and self.arrow.isVisible():
                k = (now - self.t0) / ANIM_S
                x, y = glide_path(self.start, self.end, k)
                self.at = (x, y)
                w, h = self.arrow_size
                place(self.arrow, x - self.tip[0], y - self.tip[1], w, h)
                if k >= 1 and self.start is not self.end:
                    self.times.append(now - self.sent_t)
                    self.start = self.end
                if now - self.last > HIDE_AFTER_S:
                    self.arrow.opacity = max(0.0, 1 - (now - self.last - HIDE_AFTER_S) / 0.4)
                    self.arrow.update()
                    if self.arrow.opacity <= 0:
                        self.arrow.hide()
                        self.end = None
            if self.glow.isVisible():
                age = now - self.glow_t0
                want = min(1.0, age / 0.25)
                if now - self.last > HIDE_AFTER_S:
                    want = max(0.0, 1 - (now - self.last - HIDE_AFTER_S) / GLOW_FADE_S)
                if abs(want - self.glow.opacity) > 0.01:
                    self.glow.opacity = want
                    self.glow.update()
                if want <= 0:
                    self.glow.hide()
                    self.glow_box = None

        def hide(self):
            self.last = time.perf_counter() - HIDE_AFTER_S       # fade both out now

        def close(self):
            self.timer.stop()
            self.arrow.close()
            self.glow.close()
            self.ring.close()
            self.flash.close()

    return Overlay()
