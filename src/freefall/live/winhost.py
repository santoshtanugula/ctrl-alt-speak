"""Live mode on Windows: the LiveAgent (agent.py) hosted next to the bar.

The bar opens a live session only after it heard its wake word, and closes it after
`quiet_s` without speech, on "stop", or on Esc twice. Nothing is streamed to the
model before the wake word: until then all hearing is the local speech model.

    bar mic (16 kHz) ──> LiveAgent ──> live model (Gemini Live; a fake one in tests)
    front window only ─┘     │ act(lines) -> Brain.raw -> safety gate -> executor
                             │ @"target" -> Resolver -> UI Automation (front_controls)
                             └ transcripts -> the bar (taskwire status), replies -> our voice

What the model sees is only the window in front, and nothing while a never-look app
or, in practice runs (FREEFALL_ONLY_WINDOWS), any window but a practice one is in front.
"""
from __future__ import annotations

import asyncio
import json
import time
from io import BytesIO
from typing import Any, Callable

from ..types import Frame

# UI Automation control kinds (controls.ROLES) -> the AX role names the resolver matches on.
AX_ROLES = {
    "button": "AXButton", "link": "AXLink", "checkbox": "AXCheckBox", "tab": "AXTab",
    "radio": "AXRadioButton", "menu item": "AXMenuItem", "text box": "AXTextField",
    "drop-down": "AXPopUpButton", "list item": "AXCell",
}
WINDOWS_PROMPT = """You are Chotu, a voice assistant on the user's Windows PC. The user called you by name ("Chotu") and is still talking. You hear them live and see the window in front as a video (about one frame per second; the newest frame is the current window).

Act with tools as soon as the request is clear, even before the user has finished; harmless steps need no permission. If the user corrects you ("no, Demographics, not History"), follow the correction at once. Keep spoken replies to a few words and never read out coordinates.

Tools:
- act(lines): run command lines in order, one per item:
    click @"target"    double @"target"    scroll @"target" 0 5
    type "text"        press enter         press ctrl+a        wait 300
  @"target" is a short description of a visible element ("search box", "Search button", "History heading"); it is found for you. A ref from find (@t1) also works. Never write pixel coordinates.
  To fill a field: click @"the field", then type "text", then press enter if it should submit.
  Sending, deleting or paying is always asked about first by the PC itself: just do the step.
- find(target): check whether an element exists and where; returns a ref like t1.
- check(question): a yes/no question about the current window, to confirm an outcome instead of guessing.
- say(text): show a short message on the bar.

If a tool fails, fix it or tell the user in a few words. Spelled letters ("J E V") mean that exact word."""
QUIET_S = 20.0           # close the live session after this long without speech
MIC_RATE = 16000


def ax_elements(controls, frame: Frame) -> list[dict]:
    """controls.front_controls() (screen pixels) -> resolver candidates in frame pixels."""
    from ..act.mapping import Mapping

    m = Mapping.for_frame(frame)
    out = []
    for c in controls:
        a = m.to_shot(c.box[0], c.box[1])
        b = m.to_shot(c.box[2] - 1, c.box[3] - 1)
        if a is None or b is None:
            continue
        w, h = b[0] - a[0] + 1, b[1] - a[1] + 1
        if w <= 0 or h <= 0:
            continue
        out.append({"role": AX_ROLES.get(c.role, "AX" + c.role.title().replace(" ", "")),
                    "label": c.name, "x": a[0], "y": a[1], "w": w, "h": h})
    return out


class FrontRing:
    """The capture ring as the model may see it: each frame cut to the window in front, or
    withheld (None) when that window may not be seen."""

    def __init__(self, ring, front: Callable[[], tuple[str, tuple[float, float, float, float] | None] | None],
                 allowed: Callable[[str], bool]):
        self.ring = ring
        self.front = front            # () -> (title, global rect) of the window in front, or None
        self.allowed = allowed        # title -> may the model see it
        self._cache: dict[int, Frame | None] = {}
        self.withheld = 0

    def _cut(self, f: Frame | None) -> Frame | None:
        if f is None:
            return None
        if f.seq in self._cache:
            return self._cache[f.seq]
        got = None
        try:
            fr = self.front()
        except Exception:
            fr = None
        if fr is not None and self.allowed(fr[0]):
            got = crop_to(f, fr[1]) if fr[1] else None
        if got is None:
            self.withheld += 1
        self._cache = {k: v for k, v in self._cache.items() if k > f.seq - 8}
        self._cache[f.seq] = got
        return got

    def newest(self) -> Frame | None:
        return self._cut(self.ring.newest())

    async def wait_for(self, predicate, timeout: float) -> Frame | None:
        deadline = time.monotonic() + timeout
        seen = 0
        while (left := deadline - time.monotonic()) > 0:
            f = await self.ring.wait_for(lambda f: f.seq > seen and predicate(f), timeout=left)
            if f is None:
                return None
            seen = f.seq
            cut = self._cut(f)
            if cut is not None:
                return cut
        return None


def crop_to(f: Frame, rect) -> Frame | None:
    """Cut a frame to a global rectangle; None if the rectangle is not on it."""
    from PIL import Image

    from ..act.mapping import Mapping

    m = Mapping.for_frame(f)
    a = m.to_shot(max(rect[0], m.origin_x), max(rect[1], m.origin_y))
    b = m.to_shot(min(rect[2], m.origin_x + m.width_pt) - 1, min(rect[3], m.origin_y + m.height_pt) - 1)
    if a is None or b is None or b[0] <= a[0] or b[1] <= a[1]:
        return None
    with Image.open(BytesIO(f.jpeg)) as im:
        part = im.convert("RGB").crop((a[0], a[1], b[0] + 1, b[1] + 1))
    buf = BytesIO()
    part.save(buf, "JPEG", quality=80)
    return Frame(buf.getvalue(), part.width, part.height, f.t, seq=f.seq, display=None,
                 meta=dict(f.meta, window=[a[0], a[1], part.width, part.height]))


class WinLiveSession:
    """What LiveAgent needs from a session, on this PC."""

    def __init__(self, brain, ring, clock, *, send_ring=None, on_status=None, on_say=None, log=None):
        self.brain = brain
        self.ring = ring
        self.send_ring = send_ring
        self.clock = clock
        self.on_status = on_status or (lambda title, detail="": None)
        self.on_say = on_say
        self.log = log
        self.events: list[dict] = []
        self.job = None
        self.tasks = _NoTasks()
        self.acts: list[float] = []          # session-clock times of each act's first line

    async def emit(self, kind: str, **kw) -> None:
        e = {"t": round(self.clock.now(), 3), "kind": kind, **{k: v for k, v in kw.items() if k != "params"}}
        self.events.append(e)
        if self.log is not None:
            try:
                self.log.write(json.dumps(e, default=str) + "\n")
                self.log.flush()
            except (OSError, ValueError):
                pass
        if kind == "live.transcript":
            text = " ".join(str(kw.get("text") or "").split())
            if kw.get("role") == "user" and text:
                self.on_status(sentence(text)[-90:], "Listening")
            elif kw.get("role") == "agent" and kw.get("final") and text:
                self.on_status(sentence(text)[:90], "")
                if self.on_say:
                    self.on_say(text)
        elif kind == "say":
            text = str(kw.get("text") or "")
            self.on_status(text[:90], "")

    async def emit_media(self, channel: int, data: bytes) -> None:
        """The model's own audio: not played. Replies are spoken by our own voice (see README)."""

    async def live_act(self, lines: list[str]) -> list[str]:
        self.acts.append(self.clock.now())
        return await self.brain.raw(list(lines))

    async def start(self, text: str):
        raise ValueError("long jobs are not handed on from a live session yet: say it as a task")

    async def stop(self, notify: bool = True) -> None:
        pass

    async def publish_tasks(self) -> None:
        pass

    def describe(self, t) -> dict:
        return {}


class _NoTasks:
    def add(self, text):
        raise ValueError("no task list in a live session")

    def list(self):
        return []


def sentence(text: str) -> str:
    text = text.strip()
    return text[:1].upper() + text[1:] if text else text


async def pcm_source(path: str | None, rate: int = MIC_RATE, chunk_ms: int = 30):
    """Mic PCM16 chunks: a WAV file played in real time ("--live-audio FILE") then silence, or
    raw PCM16 16 kHz mono from standard input ("-", what the bar pipes)."""
    import sys

    step = rate * chunk_ms // 1000 * 2
    if path and path != "-":
        from ..audio.sources import read_wav, resample

        pcm, r = read_wav(path)
        if r != rate:
            pcm = resample(pcm, r, rate)
        for i in range(0, len(pcm), step):
            await asyncio.sleep(chunk_ms / 1000)
            yield pcm[i:i + step]
        while True:
            await asyncio.sleep(chunk_ms / 1000)
            yield b"\0" * step
    loop = asyncio.get_running_loop()
    stream = sys.stdin.buffer
    while True:
        data = await loop.run_in_executor(None, stream.read1 if hasattr(stream, "read1") else stream.read, step)
        if not data:
            return
        yield data


def latency(events: list[dict], acts: list[float], frames: list[tuple[float, bool]]) -> dict[str, Any]:
    """ms from the end of the user's speech (the model's own end of activity, else the last
    voiced audio) to the first act, and to the first changed frame after it."""
    def ends_of(who):
        return [e["t"] for e in events if e.get("kind") == "live.activity" and e.get("who") == who
                and e.get("active") is False]

    # The mic's own end of speech (heard here) when there is one, else the model's.
    ends = ends_of("mic") or ends_of("user")
    if not acts:
        return {"speech_end_to_act_ms": None, "speech_end_to_pixels_ms": None, "acted_before_end": False}
    first = acts[0]
    before = [t for t in ends if t <= first]
    end = before[-1] if before else (ends[0] if ends else None)
    changed = next((t for t, ch in frames if ch and t > first), None)
    out = {"acted_before_end": bool(ends) and first < ends[0]}
    out["speech_end_to_act_ms"] = round((first - end) * 1000) if end is not None else None
    out["speech_end_to_pixels_ms"] = (round((changed - end) * 1000) if end is not None and changed else None)
    return out
