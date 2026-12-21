"""The glass bar: the floating window that shows what Ctrl+Alt+Speak hears and does.

Every pixel of the bar comes from skin.render_bar (the look Santosh approved);
this file is only the window around it: Qt for the window, clicks, dragging,
the type-instead box and the timing of the animation.

Rules it keeps:
- it never takes the keyboard from the app you are in (a tap on it does not
  move your typing), except the type box, and only while you type in it;
- it stays on top, at the top centre of the screen, and remembers where you drag it;
- it is left out of screenshots (Windows display affinity), so the model never
  sees or clicks it. FREEFALL_SHOW_BAR=1 shows it in recordings for demos.

Same interface as the old Tk icon (orb.Icon): .views (a queue of orb.View),
.loop(), .close(), and on_tap / on_close / on_double callbacks.
"""
from __future__ import annotations

import os
import queue
import sys
import threading
import time
from typing import Callable

from . import skin
from .orb import ASKING, ASLEEP, HEARD, LISTENING, WORKING, View, load_place, save_place, window_in_front

TITLE = "Ctrl+Alt+Speak bar"
TYPE_TITLE = "Ctrl+Alt+Speak type box"
HIT_TITLE = "Ctrl+Alt+Speak bar pill"   # the invisible window over the pill that takes taps
DUCK_S = 0.6             # after the agent points under the pill: let its click through for this long
DUCK_MAX_S = 3.0
DUCK_OPACITY = 0.3
ACTED_GRACE_S = 0.05     # after the agent's action went out, the OS still delivers it: a short margin
FPS = 20                 # how often the window checks for a new picture
PHASES = 16              # an animation loop is this many pictures, drawn once and then reused
LEVELS = 4               # mic loudness steps for the listening wave
CACHE = 96               # pictures kept (about 0.7 MB each at 150%)
DONE_SHOW_S = 3.5        # how long "Done" / "Stopped" stays before the bar rests again
CAPTION_REST_S = 5.0     # a note shown at rest (e.g. "Mic problem") fades after this
MORPH_S = 0.18           # the pill grows or shrinks between its two widths, eased, in this long
MORPH_STEPS = (0.3, 0.6, 0.85)   # eased fractions drawn on the way (cached: drawn once per pair)
FADE_S = 0.12            # new words cross-fade over the old ones


def ease_out(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return 1 - (1 - t) ** 3


def morph_view(old_w: int, new: skin.BarView, t: float) -> skin.BarView | None:
    """The in-between picture of the pill at time fraction t (None when it has arrived)."""
    new_w = skin.bar_width(new)
    if t >= 1.0 or old_w == new_w:
        return None
    e = ease_out(t)
    step = max([f for f in MORPH_STEPS if f <= e], default=MORPH_STEPS[0])
    return skin.BarView(new.state, width=int(round(old_w + (new_w - old_w) * step)))


def type_hint(key_label: str | None) -> str:
    return f"or press {key_label} to type" if key_label else "or right-click to type"


def understood(words: str) -> str:
    """What the bar shows for a heard request: what it understood, in sentence case, never the raw
    hearing. Live, "jump to Demographics" came back "jumped to demographics" and was shown that way."""
    from . import instant

    words = " ".join((words or "").strip().strip("“”\"").split())
    if not words:
        return ""
    name = instant.jump_name(words)
    if name:
        return f"Jump to {name[:1].upper()}{name[1:]}"
    if instant.match(words) is not None:
        t = instant.tidy(words)
        return t[:1].upper() + t[1:]
    return words[:1].upper() + words[1:]


def _name(word: str) -> str:
    """The wake word as a name ("Chotu"), the way the pointer's label already writes it."""
    return (word or "")[:1].upper() + (word or "")[1:]


def _starting(cap: str) -> bool:
    return cap in ("", "Loading…") or cap.endswith("…")


def bar_view(view: View, wake_word: str, was_working: bool,
             key_label: str | None = "Ctrl + Space") -> tuple[skin.BarView, bool]:
    """orb.View (the controller's state) -> what the bar draws. Returns the view and
    whether it is a "finished" view that should rest after a moment."""
    cap = (view.caption or "").strip()
    if view.state == ASLEEP:
        if cap and _starting(cap):
            # Start-up: a calm "Getting ready" with the voice mark moving, not "Paused / Loading…"
            return skin.BarView(skin.READY, "Getting ready", "" if cap == "Loading…" else cap[:80]), False
        if getattr(view, "done", False) and cap:
            return skin.BarView(skin.DONE, cap[:110], ""), True
        if cap:
            return skin.BarView(skin.IDLE, cap[:80], "Tap to listen"), False
        return skin.BarView(skin.IDLE, "Paused", "Tap to listen"), False
    if view.state == LISTENING:
        if getattr(view, "done", False) and cap:
            # An instant answer ("Here is History.", "Scrolled down."): a finished look, no Stop.
            failed = cap.startswith("That did not work") or "never-look" in cap
            return skin.BarView(skin.STOPPED if failed else skin.DONE, cap[:110], ""), True
        if was_working and cap:
            stopped = cap.lower().startswith("stopped") or "did not work" in cap.lower()
            return skin.BarView(skin.STOPPED if stopped else skin.DONE, cap[:110],
                                "" if stopped or cap.lower().startswith("done") else "Done"), True
        if cap and not cap.startswith("Say "):
            return skin.BarView(skin.LISTENING, cap, "Listening"), False
        return skin.BarView(skin.IDLE, f"Say “{_name(wake_word)}”", type_hint(key_label)), False
    if view.state == HEARD:
        words = cap.strip("“”\"")
        if words == "Yes?":
            return skin.BarView(skin.LISTENING, "Yes?", "Say what to do"), False
        return skin.BarView(skin.LISTENING, understood(words), "Got it"), False
    if view.state == WORKING:
        title, _, detail = cap.partition("\n")
        if not title or title.startswith("Working"):
            title, detail = "Working on it", detail or 'Say "stop" to end it'
        return skin.BarView(skin.WORKING, title, detail), False
    if view.state == ASKING:
        question = cap.split('  Say "yes"')[0]
        return skin.BarView(skin.ASKING, question, "Say “yes” or “no”"), False
    return skin.BarView(skin.IDLE, cap), False


def _win_style(hwnd: int, show_in_capture: bool, click_through: bool = False) -> None:
    """Never the active window; no taskbar button; out of screenshots. The painted bar is
    click-through: its clear glow margin must never catch a click meant for the app under it."""
    if sys.platform != "win32":
        return
    import ctypes

    u = ctypes.windll.user32
    u.GetWindowLongW.argtypes = (ctypes.c_void_p, ctypes.c_int)
    u.SetWindowLongW.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_long)
    style = u.GetWindowLongW(hwnd, -20)
    style |= 0x08000000 | 0x80 | 0x8                               # NOACTIVATE | TOOLWINDOW | TOPMOST
    if click_through:
        style |= 0x80000 | 0x20                                     # LAYERED | TRANSPARENT
    u.SetWindowLongW(hwnd, -20, style)
    if not show_in_capture:
        u.SetWindowDisplayAffinity.argtypes = (ctypes.c_void_p, ctypes.c_uint)
        u.SetWindowDisplayAffinity(hwnd, 0x11)  # WDA_EXCLUDEFROMCAPTURE


def _give_back(hwnd) -> None:
    if sys.platform != "win32" or not hwnd:
        return
    import ctypes

    u = ctypes.windll.user32
    u.SetForegroundWindow.argtypes = (ctypes.c_void_p,)
    u.SetForegroundWindow(hwnd)


class GlassBar:
    """The window. Made on the main thread; everything else talks to it through .views."""

    def __init__(self, on_tap: Callable[[], None], on_close: Callable[[], None] | None = None,
                 on_double: Callable[[], None] | None = None, on_answer: Callable[[bool], None] | None = None,
                 on_stop: Callable[[], None] | None = None, on_typed: Callable[[str], None] | None = None,
                 wake_word: str = "chotu", levels: Callable[[], float] | None = None,
                 on_settings: Callable[[dict], None] | None = None, type_key: str | None = None):
        from PySide6 import QtCore, QtGui, QtWidgets

        self.Qt, self.QtCore, self.QtGui, self.QtWidgets = QtCore.Qt, QtCore, QtGui, QtWidgets
        self.on_tap, self.on_close, self.on_double = on_tap, on_close, on_double
        self.on_answer, self.on_stop, self.on_typed = on_answer, on_stop, on_typed
        self.wake_word, self.levels = wake_word, levels or (lambda: 0.0)
        self.on_settings = on_settings
        self._panel = None
        self.views: queue.Queue[View] = queue.Queue()
        self.show_in_capture = os.environ.get("FREEFALL_SHOW_BAR", "") == "1"
        self.had_keyboard = window_in_front()

        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        self.app.setQuitOnLastWindowClosed(False)
        self.view = skin.BarView(skin.READY, "Getting ready", "")
        self._was_working = False
        self._morph: tuple[int, float] | None = None   # (width it grows from, when it started)
        self._rest_at = 0.0
        self._phase0 = time.monotonic()
        self._frame = None            # (QImage, BarView) last drawn
        self._lock = threading.Lock()
        self._want = self.view
        self._drawn_for = None
        self._wake = threading.Event()
        self._closing = False
        from collections import OrderedDict

        self._cache: "OrderedDict[skin.BarView, object]" = OrderedDict()

        self.w = _Window(self)
        self.scale = self.w.devicePixelRatioF() or 1.0
        place = load_place(_place_path())
        geo = self.app.primaryScreen().availableGeometry()
        self.anchor = place if place else (geo.center().x(), geo.top() + skin.PAD)
        self.typebox = _TypeBox(self)
        self.hit = _HitWindow(self)
        self._duck_until = 0.0          # monotonic time the pill takes taps again
        self._ducked = False
        self.overlay, self.pointer_service = None, None
        try:   # our own pointer and the glow round the window a task acts in (pointer.py)
            from . import pointer

            self.overlay = pointer.make_overlay(lambda: (self.wake_word or "Speak").capitalize(),
                                                self.show_in_capture)
            self.pointer_service = pointer.PointerService(self._deliver)
        except Exception:
            self.overlay = self.pointer_service = None

        threading.Thread(target=self._painter, daemon=True, name="bar-paint").start()
        self.timer = QtCore.QTimer()
        self.timer.timeout.connect(self._tick)
        self.timer.start(1000 // FPS)
        self._hotkey = None
        self.key_label: str | None = None
        self.set_type_key(type_key)

    # ---------------------------------------------------------------- frames
    def _render(self, view: skin.BarView):
        qimg = self._cache.get(view)
        if qimg is None:
            img = skin.render_bar(view, self.scale)   # ~50-80 ms; each loop picture is drawn once
            qimg = self.QtGui.QImage(img.tobytes("raw", "RGBA"), img.width, img.height,
                                     self.QtGui.QImage.Format_RGBA8888).copy()
            qimg.setDevicePixelRatio(self.scale)
            self._cache[view] = qimg
            while len(self._cache) > CACHE:
                self._cache.popitem(last=False)
        else:
            self._cache.move_to_end(view)
        return qimg

    def _warm_morphs(self) -> None:
        """The in-between pictures of the pill, drawn before they are first needed (about 1 s, once),
        so the first grow is as smooth as the rest."""
        grow = [skin.BarView(st, width=int(round(skin.REST_W + (skin.BUSY_W - skin.REST_W) * f)))
                for st in (skin.LISTENING, skin.WORKING, skin.DONE, skin.STOPPED) for f in MORPH_STEPS]
        shrink = [skin.BarView(skin.IDLE, width=int(round(skin.BUSY_W + (skin.REST_W - skin.BUSY_W) * f)))
                  for f in MORPH_STEPS]
        for v in grow + shrink:
            if self._closing:
                return
            self._render(v)                     # the cache is this thread's own: no lock

    def _painter(self) -> None:
        """Draw pictures off the main thread (35 ms each) so the window never stutters."""
        self._warm_morphs()
        while not self._closing:
            self._wake.wait(1.0)
            self._wake.clear()
            with self._lock:
                want = self._want
            if want == self._drawn_for:
                continue
            qimg = self._render(want)
            with self._lock:
                self._frame = (qimg, want)
                self._drawn_for = want

    # ---------------------------------------------------------------- ducking
    def _deliver(self, msg: dict) -> None:
        """A message from the task (any thread). When the agent is about to act under the pill,
        the pill lets that action through at once, from this thread, before the click is sent."""
        if msg.get("acted"):
            if self._duck_until:                      # the action is out: end the duck almost at once
                self._duck_until = min(self._duck_until, time.monotonic() + ACTED_GRACE_S)
                threading.Timer(ACTED_GRACE_S, self._end_duck_now).start()
            return
        if self.overlay is not None:
            self.overlay.deliver(msg)
        if "point" in msg:
            hold = min(DUCK_MAX_S, max(DUCK_S, float(msg.get("hold") or 0.0)))
            if self.hit.covers(*msg["point"]):
                self.duck(hold)

    def duck(self, seconds: float) -> None:
        """Let input through the pill for `seconds` (thread-safe: a window style, set directly)."""
        self._duck_until = max(self._duck_until, time.monotonic() + seconds)
        self.hit.set_through(True)

    def _end_duck_now(self) -> None:
        """From a timer thread: give the pill its taps back without waiting for the UI tick."""
        if time.monotonic() >= self._duck_until and self.hit.through:
            self.hit.set_through(False)

    def _unduck_if_due(self) -> None:
        ducking = time.monotonic() < self._duck_until
        if ducking != self._ducked:
            self._ducked = ducking
            self.w.setWindowOpacity(DUCK_OPACITY if ducking else 1.0)
        if not ducking and self.hit.through:
            self.hit.set_through(False)

    def _moving(self) -> bool:
        return self.view.state in (skin.LISTENING, skin.WORKING, skin.ASKING, skin.READY)

    def _tick(self) -> None:
        changed = False
        try:
            while True:
                v = self.views.get_nowait()
                self.view, rests = bar_view(v, self.wake_word, self._was_working, self.key_label)
                self._was_working = v.state in (WORKING, ASKING)
                self._rest_at = time.monotonic() + DONE_SHOW_S if rests else 0.0
                if v.state == ASLEEP and v.caption and not _starting(v.caption) and not rests:
                    self._rest_at = time.monotonic() + CAPTION_REST_S
                changed = True
        except queue.Empty:
            pass
        if self._rest_at and time.monotonic() > self._rest_at:
            self._rest_at = 0.0
            resting_state = skin.IDLE
            if self.view.state in (skin.DONE, skin.STOPPED):
                self.view = skin.BarView(resting_state, f"Say “{_name(self.wake_word)}”", type_hint(self.key_label))
            else:
                self.view = skin.BarView(resting_state, "Paused", "Tap to listen")
            changed = True
        want = self.view
        if changed:
            shown = self.w.shown_view
            old_w = skin.bar_width(shown) if shown is not None else skin.bar_width(want)
            if old_w != skin.bar_width(want):
                self._morph = (old_w, time.monotonic())
        if self._morph is not None:
            between = morph_view(self._morph[0], want, (time.monotonic() - self._morph[1]) / MORPH_S)
            if between is None:
                self._morph = None
            else:
                want = between
        if want.width:
            pass                                  # an in-between picture: no moving parts, no words
        elif self._moving():
            phase = ((time.monotonic() - self._phase0) * 0.8) % 1.0
            level = max(0.0, min(1.0, float(self.levels() or 0.0))) if want.state == skin.LISTENING else 0.0
            want = skin.BarView(want.state, want.title, want.detail, want.partial,
                                (int(phase * PHASES) % PHASES) / PHASES, round(level * LEVELS) / LEVELS,
                                self.w.stop_hot)
        elif self.w.stop_hot != want.stop_hot:
            want = skin.BarView(want.state, want.title, want.detail, want.partial, 0.0, 0.0, self.w.stop_hot)
        with self._lock:
            if want != self._want:
                self._want = want
                self._wake.set()
            frame = self._frame
        if frame is not None and frame[0] is not self.w.image:
            self.w.show_image(frame[0], frame[1])
        elif changed:
            self._wake.set()
        if self.w.previous is not None:
            self.w.update()                       # the cross-fade runs on the window's own repaints
        self._unduck_if_due()
        self.w.keep_on_top()
        self.hit.keep_on_top()

    # ----------------------------------------------------------------- input
    def click(self, x: float, y: float) -> None:
        """A tap at (x, y) design pixels inside the picture."""
        v = self.w.shown_view or self.view
        box = skin.stop_box(v, 1.0)
        if box and box[0] <= x <= box[2] and box[1] <= y <= box[3]:
            if v.state == skin.ASKING:
                yes = x < (box[0] + box[2]) / 2
                if self.on_answer:
                    self.on_answer(yes)
                    return
            elif self.on_stop:
                self.on_stop()
                return
        self.on_tap()

    def set_type_key(self, text: str | None) -> None:
        """Use this global key for the type box (None: the saved setting). The old key is
        given back to other apps first; a key another app holds is not taken."""
        from . import settings as S

        if text is None:
            text = S.load().get("type_key", "ctrl+space")
        if self._hotkey is not None:
            self._hotkey.stop()
        self._hotkey, self.key_label = None, None
        parsed = S.parse_key(text) if text not in ("off", "none", "") else None
        if parsed:
            hk = _HotKey(self.typebox.open_box, parsed[0], parsed[1])
            if hk.ok:
                self._hotkey, self.key_label = hk, parsed[2]
        if self.view.title.startswith("Say “"):
            self.view = skin.BarView(self.view.state, self.view.title, type_hint(self.key_label))

    def open_settings(self) -> None:
        if self._panel is None:
            from .panel import make_panel

            def changed(changes: dict) -> None:
                if "wake_words" in changes and changes["wake_words"]:
                    self.wake_word = changes["wake_words"][0]
                    if self.view.title.startswith("Say “"):     # the idle line names the word
                        self.view = skin.BarView(self.view.state, f"Say “{_name(self.wake_word)}”", self.view.detail)
                if "type_key" in changes:
                    self.set_type_key(changes["type_key"])
                if self.on_settings:
                    self.on_settings(changes)

            self._panel = make_panel(self, changed)
        self._panel.open_panel()

    def moved(self, centre_x: int, top: int) -> None:
        self.anchor = (centre_x, top)
        save_place(centre_x, top, _place_path())

    def close(self) -> None:
        self._closing = True
        self._wake.set()
        if self.on_close:
            self.on_close()
        if self._hotkey is not None:
            self._hotkey.stop()
            self._hotkey = None
        if self.pointer_service is not None:
            self.pointer_service.close()
        if self.overlay is not None:
            self.overlay.close()
        self.typebox.close()
        self.hit.close()
        self.w.close()
        self.app.quit()

    def loop(self) -> None:
        self.w.place_and_show()
        self.hit.follow()
        _give_back(self.had_keyboard if window_in_front() in self.w.handles() else None)
        self.app.exec()


def _place_path():
    from pathlib import Path

    return Path.home() / ".freefall" / "bar.json"


def _make_window_class():
    from PySide6 import QtCore, QtGui, QtWidgets

    Qt = QtCore.Qt

    class Window(QtWidgets.QWidget):
        def __init__(self, host: GlassBar):
            super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
                             | Qt.WindowDoesNotAcceptFocus | Qt.WindowTransparentForInput)
            self.host = host
            self.setWindowTitle(TITLE)
            self.setAttribute(Qt.WA_TranslucentBackground)
            self.setAttribute(Qt.WA_ShowWithoutActivating)
            self.setFocusPolicy(Qt.NoFocus)
            self.setMouseTracking(True)
            self.image = None
            self.previous, self.fade_t0 = None, 0.0
            self.shown_view = None
            self.stop_hot = False
            self._press = None
            self._last_click = 0.0
            self._click_timer = QtCore.QTimer(self)
            self._click_timer.setSingleShot(True)
            self._click_timer.timeout.connect(self._single)
            self._pending = None
            self.resize(int(300 + 2 * skin.PAD), int(skin.BAR_H + 2 * skin.PAD))

        def handles(self):
            return {int(self.winId())}

        def place_and_show(self):
            self.create()  # make the native window first: style it before it is ever shown
            _win_style(int(self.winId()), self.host.show_in_capture, click_through=True)
            self._place()
            self.show()
            _win_style(int(self.winId()), self.host.show_in_capture, click_through=True)

        def moveEvent(self, e):
            super().moveEvent(e)
            self.host.hit.follow()

        def resizeEvent(self, e):
            super().resizeEvent(e)
            self.host.hit.follow()

        def keep_on_top(self):
            if sys.platform == "win32" and self.isVisible():
                import ctypes

                u = ctypes.windll.user32
                u.SetWindowPos.argtypes = (ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                                           ctypes.c_int, ctypes.c_int, ctypes.c_uint)
                u.SetWindowPos(int(self.winId()), ctypes.c_void_p(-1), 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)

        def _place(self):
            cx, top = self.host.anchor
            w = self.width()
            self.move(int(cx - w / 2), int(top - skin.PAD))

        def show_image(self, img, view):
            old, old_view = self.image, self.shown_view
            words = (lambda v: None if v is None else (v.state, v.title, v.detail, v.width))
            if (old is not None and words(old_view) != words(view) and old.size() == img.size()
                    and not view.width):
                self.previous, self.fade_t0 = old, time.monotonic()      # cross-fade the words
            elif old is None or old.size() != img.size():
                self.previous = None
            self.image, self.shown_view = img, view
            size = img.size() / img.devicePixelRatio()
            if size.width() != self.width() or size.height() != self.height():
                self.resize(int(size.width()), int(size.height()))
                self._place()
            self.update()

        def fading(self) -> bool:
            return self.previous is not None and time.monotonic() - self.fade_t0 < FADE_S

        def paintEvent(self, _e):
            if self.image is None:
                return
            p = QtGui.QPainter(self)
            p.setCompositionMode(QtGui.QPainter.CompositionMode_Source)
            if self.fading():
                a = ease_out((time.monotonic() - self.fade_t0) / FADE_S)
                p.fillRect(self.rect(), Qt.transparent)
                p.setCompositionMode(QtGui.QPainter.CompositionMode_SourceOver)
                p.setOpacity(1 - a)
                p.drawImage(0, 0, self.previous)
                p.setOpacity(a)
                p.drawImage(0, 0, self.image)
            else:
                self.previous = None
                p.drawImage(0, 0, self.image)
            p.end()

        # clicks: a tap, a double tap (circle something), a drag (move it), right click (menu)
        def mousePressEvent(self, e):
            if e.button() == Qt.LeftButton:
                self._press = (e.globalPosition().toPoint(), self.pos(), False)
            elif e.button() == Qt.RightButton:
                self._menu(e.globalPosition().toPoint())

        def mouseMoveEvent(self, e):
            pos = e.position()
            v = self.shown_view
            box = skin.stop_box(v, 1.0) if v else None
            hot = bool(box and box[0] <= pos.x() <= box[2] and box[1] <= pos.y() <= box[3])
            if hot != self.stop_hot:
                self.stop_hot = hot
            if self._press is None:
                return
            start, origin, moved = self._press
            d = e.globalPosition().toPoint() - start
            if moved or abs(d.x()) + abs(d.y()) > 6:
                self.move(origin + d)
                self._press = (start, origin, True)

        def mouseReleaseEvent(self, e):
            press, self._press = self._press, None
            if press is None or e.button() != Qt.LeftButton:
                return
            if press[2]:
                self.host.moved(self.x() + self.width() // 2, self.y() + skin.PAD)
                return
            pos = (e.position().x(), e.position().y())
            if self.host.on_double and self._click_timer.isActive():
                self._click_timer.stop()
                self.host.on_double()
                return
            self._pending = pos
            if self.host.on_double:
                self._click_timer.start(300)
            else:
                self._single()

        def leaveEvent(self, _e):
            self.stop_hot = False

        def _single(self):
            if self._pending:
                self.host.click(*self._pending)
                self._pending = None

        def _menu(self, where):
            m = QtWidgets.QMenu()
            m.addAction("Type instead" + (f"  ({self.host.key_label})" if self.host.key_label else ""),
                        self.host.typebox.open_box)
            m.addAction("Settings…", self.host.open_settings)
            m.addAction("Pause / listen", self.host.on_tap)
            m.addSeparator()
            m.addAction("Quit Ctrl+Alt+Speak", self.host.close)
            m.exec(where)

    class TypeBox(QtWidgets.QWidget):
        """Type a task instead of saying it. Takes the keyboard only while open, and
        gives it back to the app you were in after Enter or Esc."""

        def __init__(self, host: GlassBar):
            super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
            self.host = host
            self.setWindowTitle(TYPE_TITLE)
            self.setAttribute(Qt.WA_TranslucentBackground)
            self.back_to = None
            lay = QtWidgets.QHBoxLayout(self)
            lay.setContentsMargins(0, 0, 0, 0)
            self.edit = QtWidgets.QLineEdit(self)
            self.edit.setPlaceholderText("Type a task and press Enter  ·  Esc to cancel")
            fam = _load_font("Instrument-500")
            self.edit.setStyleSheet(
                "QLineEdit{background:rgba(14,18,44,235);color:#EDF0F7;border:1px solid rgba(107,77,255,190);"
                f"border-radius:20px;padding:9px 18px;font-family:'{fam}';font-size:15px;"
                "selection-background-color:#6B4DFF}")
            self.edit.setMinimumWidth(560)
            lay.addWidget(self.edit)
            self.edit.returnPressed.connect(self._enter)

        def open_box(self):
            if self.isVisible():
                self.edit.setFocus()
                return
            self.back_to = window_in_front()
            if self.back_to in self.host.w.handles():
                self.back_to = self.host.had_keyboard
            bar = self.host.w
            self.adjustSize()
            self.move(bar.x() + bar.width() // 2 - self.width() // 2, bar.y() + bar.height() - skin.PAD + 6)
            self.show()
            if not self.host.show_in_capture and sys.platform == "win32":
                import ctypes

                ctypes.windll.user32.SetWindowDisplayAffinity(int(self.winId()), 0x11)
            self.raise_()
            self.activateWindow()
            self.edit.setFocus()

        def _enter(self):
            text = self.edit.text().strip()
            self._done()
            if text and self.host.on_typed:
                self.host.on_typed(text)

        def keyPressEvent(self, e):
            if e.key() == Qt.Key_Escape:
                self._done()
            else:
                super().keyPressEvent(e)

        def _done(self):
            self.edit.clear()
            self.hide()
            _give_back(self.back_to)

    class _Fwd:
        """A mouse event from the pill, in the painted window's own coordinates."""

        def __init__(self, e, dx, dy):
            self.e, self.dx, self.dy = e, dx, dy

        def button(self):
            return self.e.button()

        def position(self):
            return self.e.position() + QtCore.QPointF(self.dx, self.dy)

        def globalPosition(self):            # noqa: N802
            return self.e.globalPosition()

    class HitWindow(QtWidgets.QWidget):
        """Invisible, exactly over the pill: the only part of the bar that takes a tap, a drag or a
        right click. The painted window round it (glow, shadow) lets every click through."""

        def __init__(self, host: GlassBar):
            super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
                             | Qt.WindowDoesNotAcceptFocus)
            self.host = host
            self.through = False
            self.setWindowTitle(HIT_TITLE)
            self.setAttribute(Qt.WA_ShowWithoutActivating)
            self.setFocusPolicy(Qt.NoFocus)
            self.setMouseTracking(True)
            self.setWindowOpacity(0.01)           # hit-testable, never seen
            self._shown = False

        def _fwd(self, e):
            return _Fwd(e, skin.PAD, skin.PAD)

        def follow(self):
            bar = self.host.w
            if not bar.isVisible():
                return
            w, h = bar.width() - 2 * skin.PAD, bar.height() - 2 * skin.PAD
            if w <= 0 or h <= 0:
                return
            self.setGeometry(bar.x() + skin.PAD, bar.y() + skin.PAD, w, h)
            if not self._shown:
                self.create()
                _win_style(int(self.winId()), self.host.show_in_capture)
                self.show()
                _win_style(int(self.winId()), self.host.show_in_capture)
                self._shown = True
                self.set_through(self.through)

        def keep_on_top(self):
            if sys.platform == "win32" and self.isVisible():
                import ctypes

                u = ctypes.windll.user32
                u.SetWindowPos.argtypes = (ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                                           ctypes.c_int, ctypes.c_int, ctypes.c_uint)
                u.SetWindowPos(int(self.winId()), ctypes.c_void_p(-1), 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)

        def covers(self, x: float, y: float) -> bool:
            """Is this screen point (physical pixels) on the pill? Any thread."""
            r = native_rect(int(self.winId())) if self._shown else None
            return bool(r and r[0] <= x < r[2] and r[1] <= y < r[3])

        def set_through(self, on: bool) -> None:
            """Let input pass the pill (while the agent acts under it). Any thread: a style bit."""
            self.through = on
            if sys.platform != "win32" or not self._shown:
                return
            import ctypes

            u = ctypes.windll.user32
            hwnd = int(self.winId())
            style = u.GetWindowLongW(hwnd, -20)
            u.SetWindowLongW(hwnd, -20, (style | 0x20) if on else (style & ~0x20))   # WS_EX_TRANSPARENT

        def mousePressEvent(self, e):
            self.host.w.mousePressEvent(self._fwd(e))

        def mouseMoveEvent(self, e):
            self.host.w.mouseMoveEvent(self._fwd(e))

        def mouseReleaseEvent(self, e):
            self.host.w.mouseReleaseEvent(self._fwd(e))

        def leaveEvent(self, e):
            self.host.w.leaveEvent(e)

    return Window, TypeBox, HitWindow


_CLASSES = None


def _Window(host):  # noqa: N802
    global _CLASSES
    _CLASSES = _CLASSES or _make_window_class()
    return _CLASSES[0](host)


def _TypeBox(host):  # noqa: N802
    global _CLASSES
    _CLASSES = _CLASSES or _make_window_class()
    return _CLASSES[1](host)


def _HitWindow(host):  # noqa: N802
    global _CLASSES
    _CLASSES = _CLASSES or _make_window_class()
    return _CLASSES[2](host)


def native_rect(hwnd: int) -> tuple[int, int, int, int] | None:
    """A window's rectangle in physical screen pixels (as the agent's clicks are)."""
    if sys.platform != "win32" or not hwnd:
        return None
    import ctypes
    from ctypes import wintypes

    r = wintypes.RECT()
    u = ctypes.WinDLL("user32")
    u.GetWindowRect.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.RECT))
    return (r.left, r.top, r.right, r.bottom) if u.GetWindowRect(hwnd, ctypes.byref(r)) else None


def _load_font(name: str) -> str:
    from PySide6 import QtGui

    fid = QtGui.QFontDatabase.addApplicationFont(str(skin._FONTS / f"{name}.ttf"))
    fams = QtGui.QFontDatabase.applicationFontFamilies(fid) if fid >= 0 else []
    return fams[0] if fams else "Segoe UI"


class _HotKey:
    """One global key that opens the type box (Windows RegisterHotKey; nothing is hooked).
    stop() gives the key back to every other app."""

    ID = 0xCA5

    def __init__(self, action: Callable[[], None], mods: int = 0x0002, vk: int = 0x20):
        self.action, self.ok, self._filter = action, False, None
        if sys.platform != "win32":
            return
        try:
            import ctypes

            from PySide6 import QtCore

            self.ok = bool(ctypes.windll.user32.RegisterHotKey(None, self.ID, mods | 0x4000, vk))  # 0x4000: no repeat
            if not self.ok:                       # another app has it: leave it there
                return
            outer = self

            class Filter(QtCore.QAbstractNativeEventFilter):
                def nativeEventFilter(self, kind, message):
                    if kind == b"windows_generic_MSG":
                        from ctypes import wintypes

                        msg = wintypes.MSG.from_address(int(message))
                        if msg.message == 0x0312 and msg.wParam == outer.ID:  # WM_HOTKEY
                            QtCore.QTimer.singleShot(0, outer.action)
                            return True, 0
                    return False, 0

            self._filter = Filter()
            QtCore.QCoreApplication.instance().installNativeEventFilter(self._filter)
        except Exception:
            self.ok = False

    def stop(self) -> None:
        if self.ok and sys.platform == "win32":
            import ctypes

            from PySide6 import QtCore

            ctypes.windll.user32.UnregisterHotKey(None, self.ID)
            if self._filter is not None:
                QtCore.QCoreApplication.instance().removeNativeEventFilter(self._filter)
            self.ok, self._filter = False, None


def available() -> bool:
    """Can this PC show the glass bar? (PySide6 loads; FREEFALL_OLD_ICON=1 forces the old dot.)"""
    if os.environ.get("FREEFALL_OLD_ICON") == "1":
        return False
    try:
        import PySide6.QtWidgets  # noqa: F401

        return True
    except Exception:
        return False


def demo(seconds: float = 14.0) -> int:
    """Cycle through every state, no microphone, nothing done: for a look and for pictures."""
    bar = GlassBar(on_tap=lambda: None, wake_word="chotu")
    steps = [View(ASLEEP), View(LISTENING, 'Say "chotu"'), View(HEARD, "“type hello in Notepad”"),
             View(WORKING, "Typing in Notepad\nStep 2 of 3"), View(ASKING, 'Send this email to Ravi?  Say "yes" or "no"'),
             View(LISTENING, "Done. I typed hello in Notepad.")]
    each = max(0.6, seconds / (len(steps) + 1))
    from PySide6 import QtCore

    for i, v in enumerate(steps):
        QtCore.QTimer.singleShot(int(i * each * 1000), lambda v=v: bar.views.put(v))
    QtCore.QTimer.singleShot(int(seconds * 1000), bar.close)
    bar.loop()
    return 0
