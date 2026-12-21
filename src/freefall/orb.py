"""The floating icon: a small dot on top of everything that shows what the
assistant is doing, and the one place to tap to pause or stop it.

    python -m freefall orb            (practice mode: plans, clicks nothing)
    python -m freefall orb --live     (really does what you say)

  grey    asleep: the microphone is closed
  blue    listening for your wake word (speech stays on this PC)
  green   heard you: shows what it understood
  orange  working: say "stop" or tap the dot to end it
  purple  asking before a risky step: say "yes" or "no" (a tap means no)

Tap (mouse or pen): asleep <-> listening; while working, stop. Drag to move.
Double-tap (or say "chotu, look here"): circle something on screen, then say
what to do with it.
The dot never takes the keyboard, so your typing keeps going where it was.
"""
from __future__ import annotations

import asyncio
import json
import queue
import re
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .audio.wake import Hit, WakeWords
from .audio.wake_cli import COMMAND_WINDOW_S, says_stop, utterances

ASLEEP, LISTENING, HEARD, WORKING, ASKING = "asleep", "listening", "heard", "working", "asking"
COLOURS = {ASLEEP: "#7b8494", LISTENING: "#2f6fed", HEARD: "#17a34a", WORKING: "#f08c00", ASKING: "#9333ea"}
SYMBOLS = {ASLEEP: "z", LISTENING: "●", HEARD: "✓", WORKING: "▶"}
SIZE = 56
MARK_WORDS = {"mark", "look here", "point", "circle", "let me show you", "show you"}  # opens the circle screen
HEARD_SHOW_S = 0.5  # how long "heard you" shows before work starts ("On it." is said meanwhile)


ECHO_S = 8.0  # how long a line the bar said can come back through the microphone
ECHO_TAIL_S = 2.5  # a phrase heard this long after the voice went quiet cannot be the voice
FOLLOW_S, FOLLOW_ASKED_S = 8.0, 15.0  # after a task: how long the next phrase needs no wake word


def _plain(line: str) -> str:
    return " ".join("".join(ch if ch.isalnum() else " " for ch in line.casefold()).split())


def _mostly(heard: list[str], spoken: list[str], share: float = 0.6) -> bool:
    """Most of the heard words are words of the spoken line, give or take how the speech model
    wrote them ("typed" came back as "type", "green tea" as "Grantier")."""
    from difflib import SequenceMatcher

    hits = sum(1 for h in heard if any(h == s or SequenceMatcher(None, h, s).ratio() >= 0.75 for s in spoken))
    return hits / len(heard) >= share


def say_caption(words) -> str:
    """Every wake word works, so the caption names them all (up to three)."""
    names = [str(w) for w in words]
    if len(names) <= 1:
        return f'Say "{names[0]}"' if names else ""
    shown = names[:3]
    more = " ..." if len(names) > 3 else ""
    return "Say " + " or ".join(f'"{w}"' for w in shown) + more



@dataclass
class View:
    state: str
    caption: str = ""


def confirm_id(task):
    return getattr(task, "confirm_id", None) or getattr(task, "pid", None)


def _prefs_now() -> dict:
    """The assistant's own settings, to notice a task that changed them by voice."""
    try:
        from . import prefs

        return prefs.current()
    except Exception:
        return {}


class Controller:
    """Microphone -> wake word -> task, with a state the icon can show.
    No window code here, so it runs the same in tests."""

    def __init__(self, wake: WakeWords, stt, mic: Callable, runner: Callable[[str], object],
                 show: Callable[[View], None], heard_show_s: float = HEARD_SHOW_S, poll_s: float = 0.2,
                 confirm_dir: Path | None = None, marker: Callable[[], object] | None = None,
                 take_mark: Callable[[], tuple | None] | None = None,
                 instant: Callable[[str], str | None] | None = None):
        self.wake, self.stt, self.mic, self.runner, self.show = wake, stt, mic, runner, show
        self.heard_show_s, self.poll_s, self.confirm_dir = heard_show_s, poll_s, confirm_dir
        self.marker, self.take_mark = marker, take_mark
        self.instant = instant                # instant.press_now: one key press here, no new process
        self.mark_pending = None              # () -> bool: a circle is waiting for the next task
        self.state = ASLEEP
        self.wire_dir = None                  # taskwire's folder (tests set their own)
        self._told_until = 0.0
        self.say = None                       # the bar's own voice: say(line), set by run()
        self.voice_quiet = None               # seconds since the bar's voice last sounded, set by run()
        self._follow_until = 0.0              # until then a phrase needs no wake word (just after a task)
        self.change_voice = None              # change_voice(name, sample=False), set by run()
        self.task = None                      # the running task's process
        self._listening: asyncio.Task | None = None
        self._waiting: tuple[Hit, float] | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        # Live mode: after the wake word a realtime model hears the rest and acts while the user is
        # still talking. live_runner(text) starts it (a process that reads the mic on its stdin).
        self.live_runner: Callable[[str], object] | None = None
        self._peek: asyncio.Task | None = None

    def _live(self) -> bool:
        t = self.task
        return t is not None and getattr(t, "live", False) and t.poll() is None

    def _feed_live(self, pcm: bytes) -> None:
        """The bar's own mic, passed on to the live session (16 kHz PCM16)."""
        if not self._live():
            return
        try:
            self.task.stdin.write(pcm)
            self.task.stdin.flush()
        except (OSError, ValueError, AttributeError):
            pass

    def open_live(self, text: str, heard_so_far: bytes = b"") -> None:
        """The wake word was heard: open the live session and hand it what was said so far.
        Nothing reached the live model before this."""
        if self.live_runner is None or self._live():
            return
        self.task = self.live_runner(text)
        self.task.live = True
        self._set(WORKING, "Listening\nLive")
        self._feed_live(heard_so_far)
        asyncio.get_running_loop().create_task(self._watch(self.task))

    def _set(self, state: str, caption: str = "") -> None:
        self.state = state
        self.show(View(state, caption))

    def _own_words(self, line: str) -> None:
        """Remember what the bar itself just showed or said (its voice reads these lines out)."""
        now = time.monotonic()
        self._echo = [(w, t) for w, t in getattr(self, "_echo", []) if now <= t]
        key = _plain(line)
        if key:
            self._echo.append((key, now + ECHO_S + 0.06 * len(key)))   # a long line takes longer to say

    def _follow_open(self) -> bool:
        """Just after a task: the next phrase needs no wake word. The window is counted from when
        the bar stops talking, since it may still be saying the task's last line."""
        if not self._follow_until:
            return False
        now = time.monotonic()
        if now <= self._follow_until:
            return True
        try:
            still = self.voice_quiet is not None and self.voice_quiet() <= FOLLOW_S
        except Exception:
            still = False
        if not still or now > self._follow_until + 30:
            self._follow_until = 0.0
        return still

    def _is_echo(self, words: str) -> bool:
        """The microphone picking up the bar's own voice from the speakers, not the user."""
        key, now = _plain(words), time.monotonic()
        if not key:
            return False
        if self.voice_quiet is not None:
            try:
                if self.voice_quiet() > ECHO_TAIL_S:
                    return False              # the voice has been silent: whoever spoke, it was not the bar
            except Exception:
                pass
        heard = key.split()
        part = len(heard) >= 3                # a sentence of a longer spoken line; "send it" alone is the user
        for w, t in getattr(self, "_echo", []):
            if now > t:
                continue
            if key == w or w in key or (part and key in w):
                return True
            # While the voice is known to be sounding, what the microphone hears is mostly the voice:
            # "I typed hello" came back as "I typed a low." (2 of 4 words) and became a step.
            if part and _mostly(heard, w.split(), 0.4 if self.voice_quiet is not None else 0.6):
                return True
            # A short line of its own: "Scrolled down." came back as "Scroll down." and scrolled again.
            if len(heard) == 2 and len(w.split()) <= 3 and _mostly(heard, w.split(), 1.0):
                return True
        return False

    # ---- called from the icon (any thread) ----
    def tap(self) -> None:
        if self._loop is not None:
            self._loop.call_soon_threadsafe(self._tap)

    def double_tap(self) -> None:
        if self._loop is not None:
            self._loop.call_soon_threadsafe(self.start_mark)

    def answer(self, yes: bool) -> None:
        """Yes / No tapped on the bar while it asks."""
        if self._loop is not None:
            self._loop.call_soon_threadsafe(lambda: self._answer(yes) if self.state == ASKING else None)

    def stop(self) -> None:
        """Stop tapped on the bar."""
        if self._loop is not None:
            self._loop.call_soon_threadsafe(
                lambda: self.stop_task("Stopped.") if self.state in (WORKING, ASKING) else self.sleep())

    def typed(self, text: str) -> None:
        """A task typed in the bar's box instead of spoken."""
        if self._loop is not None:
            self._loop.call_soon_threadsafe(lambda: self._loop.create_task(self.command(text)))

    def start_mark(self) -> None:
        """Let the user circle something; the next spoken task is about it."""
        if self.marker is None or self.state in (WORKING, ASKING):
            return
        self.marker()
        if self._listening is None or self._listening.done():
            self.wake_up()
        self._set(LISTENING, "Circle it, then say what to do")

    def _tap(self) -> None:
        if self.state == ASKING:
            self._answer(False)               # a tap while it asks means no
        elif self.state == WORKING:
            self.stop_task("Stopped.")
        elif self.state == ASLEEP:
            self.wake_up()
        else:
            self.sleep()

    # ---- on the loop ----
    def wake_up(self) -> None:
        if self._listening is None or self._listening.done():
            self._listening = asyncio.get_running_loop().create_task(self._listen())

    def sleep(self) -> None:
        if self._listening is not None:
            self._listening.cancel()          # closes the microphone
            self._listening = None
        self._waiting = None
        if self.state not in (WORKING, ASKING):
            self._set(ASLEEP)

    def _answer(self, yes: bool) -> None:
        from .safety import voiceconfirm

        pid = confirm_id(self.task)
        if pid is not None:
            voiceconfirm.answer(pid, yes, self.confirm_dir)
        self._set(WORKING, "OK, doing it\u2026" if yes else "Skipped that step.")

    def stop_task(self, caption: str = "") -> None:
        if self.task is not None and self.task.poll() is None:
            self.task.terminate()
        self.task = None
        self._set(LISTENING if self._listening else ASLEEP, caption)

    async def _listen(self) -> None:
        words = ", ".join(self.wake.words) or "no wake word yet"
        self._set(LISTENING, say_caption(self.wake.words) if self.wake.words else words)
        chunks = None
        try:
            chunks = self.mic()
            if self.live_runner is not None:
                chunks = self._tee(chunks)
            async for pcm, rate in utterances(chunks):
                await self.heard(await self.stt.transcribe(pcm, rate))
        except asyncio.CancelledError:
            raise
        except Exception as exc:              # microphone unplugged, model missing, ...
            self._listening = None
            self._set(ASLEEP, f"Mic problem: {str(exc)[:80]}")
        finally:
            close = getattr(chunks, "aclose", None)
            if close:
                try:
                    await close()
                except Exception:
                    pass

    async def _tee(self, chunks):
        """Live mode: every mic chunk also goes to an open live session, and while the user talks,
        the start of the phrase is written down early so the wake word opens the session mid-phrase
        (the request is then heard live, not after the phrase ends)."""
        from .live.agent import voiced

        seg, quiet, last_peek = bytearray(), 0.0, 0.0
        async for pcm, rate in chunks:
            if self._live():
                self._feed_live(pcm)
                seg.clear()
            elif voiced(pcm, 0.01):
                seg += pcm
                quiet = 0.0
                said = len(seg) / 2 / rate
                if said >= PEEK_FIRST_S and said - last_peek >= PEEK_EVERY_S and (self._peek is None or self._peek.done()):
                    last_peek = said
                    self._peek = asyncio.get_running_loop().create_task(self._peek_wake(bytes(seg), rate))
            elif seg:
                seg += pcm
                quiet += len(pcm) / 2 / rate
                if quiet > 0.6:
                    seg.clear()
                    last_peek = 0.0
            yield pcm, rate

    async def _peek_wake(self, pcm: bytes, rate: int) -> None:
        if self.state in (WORKING, ASKING) or self._live():
            return
        try:
            text = await self.stt.transcribe(pcm, rate)
        except Exception:
            return
        hit = self.wake.match(self._drop_echo_start(text))
        if hit is not None and not self._live() and self.state not in (WORKING, ASKING):
            self.open_live(hit.command or "", pcm)

    def _drop_echo_start(self, text: str) -> str:
        """Live: the bar's own "Here is History." and the user's next request ran together into one
        phrase, "Here is history. Chotu jumped to demographics.", which then became a task with the
        echo in it. A leading sentence that is a line the bar itself said in the last ECHO_S seconds
        is dropped. How long the voice has been quiet does not count here: the phrase ends with the
        user's own words, long after the voice stopped (2 of 2 takes)."""
        parts = [p for p in re.split(r"(?<=[.!?])\s+", text.strip()) if p]
        now = time.monotonic()
        own = [w for w, t in getattr(self, "_echo", []) if now <= t + ECHO_S]
        while len(parts) > 1:
            key = _plain(parts[0]).split()
            if not key or not any(key == w.split() or (len(key) >= 2 and _mostly(key, w.split(), 0.75)) for w in own):
                break
            parts.pop(0)
        return " ".join(parts) if parts else text

    async def heard(self, text: str) -> None:
        """One spoken phrase, already written down by the speech model."""
        text = self._drop_echo_start(text)
        hit = self.wake.match(text)
        if self.state == ASKING:
            from .safety.voiceconfirm import said

            reply = said(hit.command if hit and hit.command else text)
            if reply is not None:
                self._answer(reply)
            return
        if self.state == WORKING and self._live():
            # The live model hears it all itself; here only "stop" counts.
            if says_stop(hit.command if hit else text):
                self.stop_task("Stopped.")
            return
        if self.state == WORKING:
            words = hit.command if hit else text
            if says_stop(words):
                self.stop_task("Stopped.")
            elif (hit.command if hit is not None else len(words.split()) >= 2) and not self._is_echo(words):
                # Everything said while it works is for the task: the next step, a correction. On a
                # real PC the user paused after the wake word and between steps (a 0.5 s pause ends a
                # phrase), so only "Open Notepad." of a three-step request arrived and the rest,
                # said without the wake word, was dropped. One stray word alone is not taken.
                self.tell_task(words.strip())
            return
        if hit is None and self._waiting and time.monotonic() - self._waiting[1] <= COMMAND_WINDOW_S and text.strip():
            hit = Hit(self._waiting[0].word, text.strip(), self._waiting[0].heard, self._waiting[0].score)
        self._waiting = None
        if hit is None and self._follow_open() and len(text.split()) >= 2 and not self._is_echo(text):
            # Live: the task asked "could you clarify?" and ended; the user's answer, said without
            # the wake word, was dropped. Right after a task the conversation is still open.
            hit = Hit("", text.strip(), text, 1.0)
        if hit is not None:
            # Only a phrase that is taken closes the window: live, the bar's own "Done." came back
            # through the microphone first and closed it before the user had spoken.
            self._follow_until = 0.0
        if hit is None:
            return
        if not hit.command:
            self._waiting = (hit, time.monotonic())
            self._set(HEARD, "Yes?")
            return
        if says_stop(hit.command):
            self._set(LISTENING)
            return
        if self.live_runner is not None:
            self.open_live(hit.command)        # the phrase ended before the early look found the wake word
            return
        if self.marker is not None and hit.command.casefold().strip(" .!") in MARK_WORDS:
            self.start_mark()
            return
        await self.command(hit.command)

    async def command(self, text: str) -> None:
        """Start one task (heard after the wake word, or typed in the bar)."""
        text = text.strip()
        if not text:
            return
        if self.state in (WORKING, ASKING):
            if says_stop(text):
                self.stop_task("Stopped.")
                self.acknowledge("Stopped.")
            elif self.state == WORKING:
                self.tell_task(text)
                self.acknowledge("Got it.")
            return
        self._set(HEARD, f"“{text}”")
        if self.instant is not None and not (self.mark_pending and self.mark_pending()):
            # (a circled thing makes it a task about that thing: "make it bigger" there is no zoom key)
            # "scroll down", "next tab": pressed right here. Starting a task process for it cost
            # ~0.6 s and the 0.5 s "heard" pause another 0.5 s of a 2.2 s spoken scroll on a real PC.
            try:
                reply = await asyncio.get_running_loop().run_in_executor(None, self.instant, text)
            except Exception:
                reply = "That did not work."
            if reply is not None:
                self._own_words(reply)       # live: its own "Went back." was heard back and became a task
                if self.say:
                    self.say(reply)
                # Live: "go back" (instant), then "now open the talk page" 6 s later was dropped:
                # only a task's end opened the no-wake-word window.
                self._follow_until = time.monotonic() + FOLLOW_S
                self._set(LISTENING if self._listening else ASLEEP, reply)
                return
        self.acknowledge("On it.")             # heard: say so at once (cached, ~0 ms); the task's words come later
        await asyncio.sleep(self.heard_show_s)
        if self.state != HEARD:               # tapped asleep meanwhile
            return
        mark = self.take_mark() if self.take_mark else None
        self.task = self.runner(text, mark) if mark else self.runner(text)
        self._set(WORKING, 'Working… say "stop"')
        asyncio.get_running_loop().create_task(self._watch(self.task))

    def settings_changed(self, changes: dict) -> None:
        """The panel saved something: use it now, without a restart."""
        if "wake_words" in changes:
            from .audio.wake import WakeWords

            fresh = WakeWords.load(getattr(self.wake, "path", None))
            self.wake.words = fresh.words
            if self.stt is not None and hasattr(self.stt, "hint"):
                self.stt.hint = self.wake.hint()
        if "voice" in changes and self.change_voice:
            self.change_voice(changes["voice"])
        if "hear" in changes and self.change_voice:
            self.change_voice(changes["hear"], sample=True)

    def acknowledge(self, line: str) -> None:
        """Say a short line out loud (the bar's own voice; silent when there is none)."""
        self._own_words(line)
        if self.say is None:
            return
        try:
            self.say(line)
        except Exception:
            pass

    def tell_task(self, text: str) -> None:
        """Pass words to the running task; it takes them at its next step."""
        from . import taskwire

        tid = confirm_id(self.task)
        if tid is not None and taskwire.send_words(str(tid), text, self.wire_dir):
            self._told_until = time.monotonic() + 2.5
            self._set(WORKING, f"Got it: {text[:80]}\nChanging course")

    async def _watch(self, task) -> None:
        from . import taskwire
        from .safety.voiceconfirm import pending

        shown = None
        before = _prefs_now()
        while task.poll() is None:
            await asyncio.sleep(self.poll_s)
            if self.task is not task:
                continue
            tid = confirm_id(task)
            question = pending(tid, self.confirm_dir)
            if question and self.state == WORKING:
                self._set(ASKING, f'{question}  Say "yes" or "no"')
            elif not question and self.state == ASKING:
                self._set(WORKING, "No answer: skipped that step.")
            elif self.state == WORKING and tid is not None and time.monotonic() > self._told_until:
                status = taskwire.read_status(str(tid), self.wire_dir)
                if status and status.get("title"):
                    line = f'{status["title"]}\n{status.get("detail") or ""}'.rstrip("\n")
                    if line != shown:
                        shown = line
                        self._set(WORKING, line)
        tid = confirm_id(task)
        if tid is not None:
            taskwire.clear(str(tid), self.wire_dir)
        after = _prefs_now()
        if before and after and before != after:   # "answer to Jarvis too", "use another voice"
            changed = {}
            if before.get("wake_words") != after.get("wake_words"):
                changed["wake_words"] = after["wake_words"]
            if before.get("voice") != after.get("voice"):
                changed["voice"] = after["voice"]
            if changed:
                self.settings_changed(changed)
        if self.task is task:                 # ended by itself, not stopped
            self.task = None
            ended = self.outcome(task)
            self._follow_until = time.monotonic() + (FOLLOW_ASKED_S if ended.rstrip().endswith("?") else FOLLOW_S)
            self._set(LISTENING if self._listening else ASLEEP, ended)

    def outcome(self, task) -> str:
        """What to show when a task ends: its answer if it left one."""
        path = getattr(task, "result_file", None)
        missing = False
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8")) if path else {}
            Path(path).unlink(missing_ok=True) if path else None
        except (OSError, ValueError):
            data, missing = {}, True
        said = (data.get("said") or [])[-1:] or [data.get("summary") or ""]
        code = getattr(task, "returncode", None)
        if data.get("status") in {"error", "timeout"} or (missing and code not in (None, 0)):
            # a task that died without a word must never be shown as "Done."
            return "That did not work."
        return said[0][:110] or "Done."

    async def run(self, start_listening: bool = True) -> None:
        self._loop = asyncio.get_running_loop()
        self._quit = asyncio.Event()
        if start_listening:
            self.wake_up()
        else:
            self._set(ASLEEP)
        await self._quit.wait()
        self.sleep()
        if self.task is not None and self.task.poll() is None:
            self.task.terminate()

    def quit(self) -> None:
        if self._loop is not None:
            self._loop.call_soon_threadsafe(self._quit.set)


# ------------------------------------------------------------------- window
def place_path() -> Path:
    return Path.home() / ".freefall" / "orb.json"


def load_place(path: Path | None = None) -> tuple[int, int] | None:
    try:
        d = json.loads((path or place_path()).read_text(encoding="utf-8"))
        return int(d["x"]), int(d["y"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def save_place(x: int, y: int, path: Path | None = None) -> None:
    path = path or place_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"x": int(x), "y": int(y)}), encoding="utf-8")


def window_in_front():
    """Handle of the window that has the keyboard now (Windows), else None."""
    import sys

    if sys.platform != "win32":
        return None
    import ctypes

    ctypes.windll.user32.GetForegroundWindow.restype = ctypes.c_void_p
    return ctypes.windll.user32.GetForegroundWindow()


def never_take_focus(root, give_back=None) -> None:
    """Windows: mark the icon as a tool window that cannot become the active
    window, so a tap on it never moves the keyboard away from the user's app.
    A new window is made active once when it first appears (a test caught the
    icon taking the keyboard from a text box), so hand it straight back to
    `give_back`, the window that had it."""
    import sys

    if sys.platform != "win32":
        return
    import ctypes

    u = ctypes.windll.user32
    u.GetParent.restype = ctypes.c_void_p
    u.GetWindowLongW.argtypes = (ctypes.c_void_p, ctypes.c_int)
    u.SetWindowLongW.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_long)
    root.update_idletasks()
    hwnd = u.GetParent(root.winfo_id()) or root.winfo_id()
    style = u.GetWindowLongW(hwnd, -20)
    u.SetWindowLongW(hwnd, -20, style | 0x08000000 | 0x80)  # WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW
    root.update()
    u.GetForegroundWindow.restype = ctypes.c_void_p
    u.SetForegroundWindow.argtypes = (ctypes.c_void_p,)
    if give_back and u.GetForegroundWindow() != give_back:
        u.SetForegroundWindow(give_back)


class Icon:
    TITLE = "Ctrl+Alt+Speak icon"
    CLEAR = "#010203"  # this exact colour is see-through, which makes the window round

    def __init__(self, on_tap: Callable[[], None], on_close: Callable[[], None] | None = None,
                 on_double: Callable[[], None] | None = None):
        import tkinter as tk

        self.tk = tk
        self.on_tap, self.on_close, self.on_double = on_tap, on_close, on_double
        self._tap_timer = None
        self.views: queue.Queue[View] = queue.Queue()
        had_keyboard = window_in_front()
        self.root = root = tk.Tk()
        root.withdraw()  # placed and marked "never active" before it is first shown (it flashed top-left)
        root.title(self.TITLE)
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        root.configure(bg=self.CLEAR)
        try:
            root.attributes("-transparentcolor", self.CLEAR)
        except tk.TclError:
            pass
        # Tk makes the first window a program creates the active one, even while it is
        # still hidden (a real PC showed the keyboard leaving the user's app for ~80 ms).
        # So create it now, mark it never-active and hand the keyboard back at once,
        # before any drawing work is done.
        never_take_focus(root, had_keyboard)
        self.caption = tk.Label(root, text="", bg="#11151c", fg="white", font=("Segoe UI", 10), padx=10, pady=6)
        self.canvas = tk.Canvas(root, width=SIZE, height=SIZE, bg=self.CLEAR, highlightthickness=0)
        self.canvas.pack(side="right")
        self.dot = self.canvas.create_oval(3, 3, SIZE - 3, SIZE - 3, fill=COLOURS[ASLEEP], outline="white", width=2)
        self.mark = self.canvas.create_text(SIZE // 2, SIZE // 2, text=SYMBOLS[ASLEEP], fill="white",
                                            font=("Segoe UI", 16, "bold"))
        place = load_place()
        if place is None:
            place = (root.winfo_screenwidth() - SIZE - 40, root.winfo_screenheight() - SIZE - 120)
        self.right, self.bottom = place[0] + SIZE, place[1] + SIZE   # the dot's corner stays put as the caption grows
        self._drag: tuple[int, int, bool] | None = None
        self._caption_until = 0.0
        self.canvas.bind("<ButtonPress-1>", self._press)
        self.canvas.bind("<B1-Motion>", self._move)
        self.canvas.bind("<ButtonRelease-1>", self._release)
        self.canvas.bind("<Button-3>", lambda _e: self.close())
        self._layout(settle=False)
        never_take_focus(root, None)
        root.deiconify()
        self._layout()
        never_take_focus(root, had_keyboard)
        self._guard_start(had_keyboard, time.monotonic() + 3.0)
        root.after(80, self._pump)

    def _layout(self, settle: bool = True) -> None:
        self.root.update_idletasks()
        w, h = self.root.winfo_reqwidth(), self.root.winfo_reqheight()
        self.root.geometry(f"{w}x{h}+{self.right - w}+{self.bottom - h}")
        if settle:
            # seen on a real PC: the first caption widened the window to the right for a moment
            self.root.after(40, lambda: self._layout(settle=False))

    def _press(self, e) -> None:
        self._drag = (e.x_root, e.y_root, False)

    def _move(self, e) -> None:
        if self._drag is None:
            return
        x0, y0, moved = self._drag
        if moved or abs(e.x_root - x0) + abs(e.y_root - y0) > 6:
            self.right += e.x_root - x0
            self.bottom += e.y_root - y0
            self._drag = (e.x_root, e.y_root, True)
            self._layout()

    def _release(self, _e) -> None:
        drag, self._drag = self._drag, None
        if drag and drag[2]:
            save_place(self.right - SIZE, self.bottom - SIZE)
        elif drag and self.on_double is None:
            self.on_tap()
        elif drag and self._tap_timer is not None:      # second tap in time: a double-tap
            self.root.after_cancel(self._tap_timer)
            self._tap_timer = None
            self.on_double()
        elif drag:
            self._tap_timer = self.root.after(320, self._single_tap)

    def _single_tap(self) -> None:
        self._tap_timer = None
        self.on_tap()

    def draw(self, view: View) -> None:
        self.canvas.itemconfigure(self.dot, fill=COLOURS.get(view.state, COLOURS[ASLEEP]))
        self.canvas.itemconfigure(self.mark, text=SYMBOLS.get(view.state, "?"))
        if view.caption:
            self.caption.configure(text=view.caption[:110], wraplength=360, justify="left")
            if not self.caption.winfo_ismapped():
                self._make_room(view.caption[:110])
            self.caption.pack(side="left", padx=(0, 8))
            self._caption_until = time.monotonic() + (3600 if view.state in (HEARD, WORKING, ASKING) else 3.0)
        else:
            self.caption.pack_forget()
        self._layout()

    def _make_room(self, text: str) -> None:
        """Widen to the LEFT before the caption appears. Without this the window
        grew to the right for one frame (seen on a real PC, partly off the screen)."""
        try:
            from tkinter import font as tkfont

            wide = min(tkfont.Font(font=self.caption["font"]).measure(text), 360) + 20 + 8 + SIZE
            h = max(self.root.winfo_height(), SIZE)
            self.root.geometry(f"{wide}x{h}+{self.right - wide}+{self.bottom - h}")
        except Exception:
            pass  # the exact layout that follows still puts it right

    def _guard_start(self, give_back, until: float) -> None:
        """For the first moments, hand the keyboard straight back if Windows makes the
        new icon the active window (a real PC showed a 50 ms blip at start-up)."""
        import sys

        if sys.platform != "win32" or not give_back or time.monotonic() > until:
            return
        import ctypes

        u = ctypes.windll.user32
        u.GetForegroundWindow.restype = ctypes.c_void_p
        u.GetParent.restype = ctypes.c_void_p
        u.SetForegroundWindow.argtypes = (ctypes.c_void_p,)
        mine = {u.GetParent(self.root.winfo_id()), self.root.winfo_id()}
        if u.GetForegroundWindow() in mine:
            u.SetForegroundWindow(give_back)
        self.root.after(10, lambda: self._guard_start(give_back, until))

    def _pump(self) -> None:
        try:
            while True:
                self.draw(self.views.get_nowait())
        except queue.Empty:
            pass
        if self.caption.winfo_ismapped() and time.monotonic() > self._caption_until:
            self.caption.pack_forget()
            self._layout()
        self.root.attributes("-topmost", True)
        self.root.after(80, self._pump)

    def close(self) -> None:
        if self.on_close:
            self.on_close()
        self.root.destroy()

    def loop(self) -> None:
        self.root.mainloop()


def demo(seconds: float = 12.0) -> int:
    """Show the icon cycling through its states, with no microphone: for a look and for tests."""
    icon = Icon(on_tap=lambda: None)
    steps = [View(ASLEEP), View(LISTENING, 'Say "chotu"'), View(HEARD, "“open notepad”"),
             View(WORKING, 'Working… say "stop"'), View(LISTENING, "Done.")]
    each = max(0.4, seconds / (len(steps) + 1))
    for i, view in enumerate(steps):
        icon.root.after(int(i * each * 1000), lambda v=view: icon.views.put(v))
    icon.root.after(int(seconds * 1000), icon.root.destroy)
    icon.loop()
    return 0


def get_ready(wake, have_model, download, say) -> str:
    """What stands between a click on the shortcut and a working icon.
    Returns "" when ready, else the one line to show next to the dot
    (there is no console to print to when started from the shortcut)."""
    if not wake.words:
        return "No wake word yet. Add one: wake add <your word>"
    if not have_model(wake.model):
        say("Getting the speech model (one time, about a minute)…")
        try:
            download(wake.model)
        except Exception as exc:
            return f"Could not get the speech model: {str(exc)[:50]}"
    return ""


def only_one() -> bool:
    """False when another icon is already open (Windows). Two would both
    hear the wake word and start the same task twice."""
    if sys.platform != "win32":
        return True
    import ctypes

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateMutexW.restype = ctypes.c_void_p
    only_one.handle = k.CreateMutexW(None, False, "Local\\CtrlAltSpeakIcon")  # kept for the life of the program
    return ctypes.get_last_error() != 183  # ERROR_ALREADY_EXISTS


def start_voice():
    """The icon runs for hours, so it owns the natural voice (loaded once) and lends
    it to each task over a local socket. Returns the service, or None when the
    natural voice is not downloaded (tasks then use Windows' voice)."""
    try:
        from .voice import NaturalVoice, VoiceService, pick_voice

        own = pick_voice(own=True)
        if isinstance(own, NaturalVoice):
            start_voice.service = VoiceService(own)
            return start_voice.service
    except Exception:
        pass
    return None


SAMPLE_LINE = "Hi! This is how I'll sound when I tell you what I did."


def change_voice(name: str, sample: bool = False) -> None:
    """The panel picked a voice. A natural one is loaded in the background and takes over
    from the old one (the bar keeps working meanwhile). Windows or silent: the bar stops
    lending its voice, so each task uses the saved choice itself."""
    from .voice import CATALOGUE, NaturalVoice, VoiceService, have_model, Choice

    service = getattr(start_voice, "service", None)
    if name in CATALOGUE and have_model():
        old = getattr(service, "voice", None) if service else None
        voice = old if isinstance(old, NaturalVoice) and old.voice == name else \
            NaturalVoice(voice=name, speed=Choice.load().speed)
        if service is None:
            start_voice.service = service = VoiceService(voice)
        service.voice = voice
        if sample:
            voice.Speak(SAMPLE_LINE, 1)       # only when the user pressed "Hear it"
        return
    if service is not None and name in ("windows", "off"):
        service.close()
        start_voice.service = None


PEEK_FIRST_S, PEEK_EVERY_S = 0.9, 0.7   # live mode: write down the phrase so far at 0.9 s, then every 0.7 s


def task_options(result, speak: bool = True) -> list[str]:
    """How the icon starts a task. Without `speak` answers are only shown next to the dot."""
    return ["--confirm-by", "voice", *(["--speak"] if speak else []), "--result-file", str(result)]


async def file_then_silence(path, quiet_s: float | None = None):
    """A sound file played once as if it were the microphone, then silence
    (so the icon can be tried and shown with no microphone and no sound)."""
    from .audio.sources import CHUNK_MS, wav_chunks

    rate = 16000
    async for pcm, rate in wav_chunks(path):
        yield pcm, rate
    quiet = b"\x00\x00" * (rate * CHUNK_MS // 1000)
    sent = 0.0
    while quiet_s is None or sent < quiet_s:
        await asyncio.sleep(CHUNK_MS / 1000)
        sent += CHUNK_MS / 1000
        yield quiet, rate


async def metered(chunks, level: dict):
    """Pass microphone audio through, keeping its loudness (0..1) for the bar's wave."""
    import numpy as np

    try:
        async for pcm, rate in chunks:
            try:
                a = np.frombuffer(pcm, dtype="<i2").astype("float32")
                rms = float(np.sqrt(np.mean(a * a))) / 32768 if a.size else 0.0
                level["v"] = min(1.0, max(rms * 6.0, level["v"] * 0.7))
            except (ValueError, TypeError):
                pass
            yield pcm, rate
    finally:
        level["v"] = 0.0
        close = getattr(chunks, "aclose", None)
        if close:
            await close()


def run(live: bool = False, mic_device=None, start_listening: bool = True, mic_file: str | None = None,
        speak: bool = True, live_mode: bool = False, live_model: str | None = None) -> int:
    from .audio.localwhisper import LocalWhisperSTT, download_model, have_model
    from .audio.sources import mic_chunks
    from .audio.wake_cli import start_task

    if not only_one():
        print("The Ctrl+Alt+Speak icon is already open.")
        return 0
    wake = WakeWords.load()
    stt = LocalWhisperSTT(wake.model, wake.language)
    stt.hint = wake.hint()
    box: dict = {}
    import subprocess

    from . import mark

    def runner(command, marked=None):
        import tempfile

        result = Path(tempfile.gettempdir()) / f"ctrl-alt-speak-result-{time.time_ns()}.json"
        extra = task_options(result, speak)
        if marked:
            extra += ["--mark", ",".join(str(v) for v in marked)]
        task = start_task(command, live=live, extra=extra)
        task.result_file = result
        return task

    def marker():
        exe = Path(sys.executable)
        pyw = exe.with_name("pythonw.exe")
        return subprocess.Popen([str(pyw if pyw.exists() else exe), "-m", "freefall", "mark"])

    level = {"v": 0.0}
    from . import bar as glass

    if glass.available():
        icon = glass.GlassBar(on_tap=lambda: box["c"].tap(), on_close=lambda: box["c"].quit(),
                              on_double=lambda: box["c"].double_tap(), on_answer=lambda yes: box["c"].answer(yes),
                              on_stop=lambda: box["c"].stop(), on_typed=lambda text: box["c"].typed(text),
                              wake_word=(list(wake.words) or ["chotu"])[0], levels=lambda: level["v"],
                              on_settings=lambda changes: box["c"].settings_changed(changes))
    else:
        icon = Icon(on_tap=lambda: box["c"].tap(), on_close=lambda: box["c"].quit(),
                    on_double=lambda: box["c"].double_tap())
    raw_mic = (lambda: file_then_silence(mic_file)) if mic_file else (lambda: mic_chunks(device=mic_device))

    def mic():
        return metered(raw_mic(), level)
    from .instant import press_now

    control = box["c"] = Controller(wake, stt, mic, runner, icon.views.put,
                                    marker=marker, take_mark=mark.take,
                                    instant=lambda text: press_now(text, live=live))
    control.mark_pending = mark.pending
    if live_mode:
        def live_runner(text):
            import tempfile

            result = Path(tempfile.gettempdir()) / f"ctrl-alt-speak-result-{time.time_ns()}.json"
            extra = task_options(result, speak) + ["--no-instant", "--live-session", "--live-audio", "-"]
            if live_model:
                extra += ["--live-model", live_model]
            task = start_task(text or "Live session", live=live, extra=extra, stdin=subprocess.PIPE)
            task.result_file = result
            return task

        control.live_runner = live_runner

    def work() -> None:
        icon.views.put(View(ASLEEP, "Loading…"))
        if speak:
            start_voice()
            if getattr(start_voice, "service", None) is not None:
                # What a task says comes out of the bar's speakers too: not the user speaking.
                start_voice.service.on_say = control._own_words
                control.voice_quiet = getattr(start_voice.service.voice, "quiet_for", None)
            control.say = lambda line: (getattr(start_voice, "service", None) and
                                        start_voice.service.voice.Speak(line, 1))
            control.change_voice = change_voice
        problem = get_ready(wake, have_model, lambda size: download_model(size, say=lambda *_: None),
                            lambda line: icon.views.put(View(ASLEEP, line)))
        if problem:
            icon.views.put(View(ASLEEP, problem))
            return
        try:
            stt.load()
        except Exception as exc:
            icon.views.put(View(ASLEEP, f"Speech model problem: {str(exc)[:60]}"))
            return
        asyncio.run(control.run(start_listening))

    threading.Thread(target=work, daemon=True).start()
    icon.loop()
    return 0
