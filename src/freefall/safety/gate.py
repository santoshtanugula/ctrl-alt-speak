"""Safety gate: allow / confirm / deny every command before it runs.

Order of checks:
1. Hard deny rules (dangerous shell text, typing into a terminal like `sudo`).
2. Always-confirm rules (key combos that delete or quit).
3. Decider `risk` score for mutating commands, with a timeout; the offline
   heuristic answers if the decider is slow or fails.
A low risk score never overrides rules 1-2.

In dry-run nothing is injected, so `confirm` verdicts are reported as
"would ask" and the run continues. In live mode the user is asked in the
terminal and a missing answer counts as "no".
"""
from __future__ import annotations

import asyncio
import re
import time
from dataclasses import dataclass
from typing import Awaitable, Callable

from ..commands import Command
from ..decide import base as q
from ..decide.base import Answer, Decider
from ..decide.local import LocalDecider
from ..types import Frame

DENY_TEXT = re.compile(
    r"(rm\s+-[a-z]*r[a-z]*f|rm\s+-[a-z]*f[a-z]*r|\bsudo\b|\bmkfs\b|\bdd\s+if=|:\(\)\s*\{|"
    r"curl[^|]*\|\s*(ba|z)?sh|wget[^|]*\|\s*(ba|z)?sh|\bdiskutil\s+erase|csrutil\s+disable)",
    re.I,
)
CONFIRM_COMBOS = [
    {"cmd", "delete"},
    {"cmd", "shift", "delete"},
    {"cmd", "option", "delete"},
    {"cmd", "q"},
    {"cmd", "option", "escape"},
    {"cmd", "control", "q"},
]
SAFE_KEYS = {"up", "down", "left", "right", "tab", "escape", "pageup", "pagedown", "home", "end", "space"}
# Navigation / clipboard / view combos that cannot send, delete or buy anything.
SAFE_COMBOS = [
    {"cmd", "l"}, {"cmd", "t"}, {"cmd", "f"}, {"cmd", "c"}, {"cmd", "a"}, {"cmd", "z"},
    {"cmd", "space"}, {"cmd", "tab"}, {"cmd", "shift", "t"}, {"cmd", "r"}, {"cmd", "["}, {"cmd", "]"},
    {"cmd", "="}, {"cmd", "-"}, {"shift", "tab"}, {"cmd", "shift", "tab"}, {"control", "tab"},
]
# Windows: the same idea with its own keys ("ctrl"/"alt" parse to control/option).
CONFIRM_COMBOS += [
    {"option", "f4"},              # close the app
    {"shift", "delete"},           # delete without the Recycle Bin
    {"control", "shift", "delete"},
    {"windows", "l"},              # lock the PC
    {"control", "option", "delete"},
]
SAFE_COMBOS += [
    {"windows"}, {"windows", "r"}, {"windows", "d"}, {"windows", "e"}, {"windows", "s"},
    {"option", "tab"}, {"control", "l"}, {"control", "t"}, {"control", "f"}, {"control", "c"},
    {"control", "a"}, {"control", "z"}, {"control", "n"}, {"control", "shift", "t"},
    {"control", "="}, {"control", "-"},
]
CHECK_VERBS = {"click", "double", "drag", "type", "press"}
# A button with one of these names commits something. A click on it is always asked about,
# whatever a model thinks: on a real PC the model's risk score for the very same Delete button
# was 0.0 in half the runs and files were deleted with no question.
COMMIT = re.compile(
    r"^\W*(send|send now|send all|delete|delete all|remove|erase|discard|empty|pay|pay now|buy|buy now|"
    r"place order|order now|checkout|purchase|submit|transfer|confirm|post|publish|tweet|book now|"
    r"sign out|log out|uninstall|unsubscribe)\b", re.I)
READS_AS_COMMIT = " (reads as a committing button)"
NEAR = 24   # screenshot pixels: two clicks this close are on the same button
OUTGOING = re.compile(r"\b(e-?mail|mail|message|text|whatsapp|dm|tell|notify|book|apply|sign\s*up|register)\b", re.I)


@dataclass
class Verdict:
    action: str  # allow | confirm | deny
    reason: str = ""
    risk: float | None = None  # normalized 0..1
    decision_ms: float | None = None
    backend: str = ""
    question: str = ""   # what to ask the user, when the plain command line would not say it clearly
    label: str = ""      # the name of the button this click presses, when it is one that commits
    at: tuple[float, float] | None = None   # where a committing button without a name was pressed
    reading: dict | None = None             # what the picture check sent and got back, for the run log


# The user's own words must be about a setting before the planner may change it: text on a web
# page or in a mail must never be able to plant a standing instruction or a new wake word.
SETTING_TOPICS = {
    "remember": re.compile(r"\b(remember|always|from now on|instructions?|never|every time|yaad|hamesha)\b", re.I),
    "wake": re.compile(r"\b(wake|answer to|respond to|call you|your name|listen for|name)\b", re.I),
    "speed": re.compile(r"\b(speed|fast|faster|quick|quicker|quickly|slow|slower|careful|carefully|hurry)\b", re.I),
    "voice": re.compile(r"\b(voice|sound|speak|speaking|accent)\b", re.I),
}


def setting_verdict(cmd: Command, user_words: str) -> Verdict:
    """Changing the assistant's own settings. Speed and voice: fixed values only, and only
    when the user's words are about them. A standing instruction or a wake word lasts beyond
    this task, so it also needs a yes from the user, showing the exact text."""
    from .. import prefs

    key, value = cmd.args["key"], cmd.args["value"]
    topic = SETTING_TOPICS.get(key)
    if topic is None or not topic.search(user_words or ""):
        return Verdict("deny", f"refused: the user did not ask to change the {key} setting, and text on the "
                               "screen can never change settings")
    if key == "speed":
        if value.lower() not in prefs.SPEEDS:
            return Verdict("deny", "speed must be careful, balanced or fast")
        return Verdict("allow", "the user asked for another speed")
    if key == "voice":
        if value.lower() not in prefs.voice_names():
            return Verdict("deny", f"unknown voice {value!r}")
        return Verdict("allow", "the user asked for another voice")
    if key == "remember":
        return Verdict("confirm", "a standing instruction for every later task",
                       question=f'Remember from now on: "{value[:200]}"?')
    return Verdict("confirm", "a new wake word", question=f'Answer to "{value[:40]}" from now on?')


def normalized_score(a: Answer, levels: int) -> float | None:
    if a.score is None:
        return None
    s = float(a.score)
    if levels > 1:
        s = s / (levels - 1)
    return max(0.0, min(1.0, s))


LOOK_W, LOOK_H = 512, 384


def close_look(cmd: Command, frame: Frame) -> Frame:
    """A small picture for the risk check, so it answers in time.

    Measured on a real PC: with the full 1280 px frame the check's median was ~1.5 s with
    a tail past the 2.5 s limit, so it kept falling back to the local rules. At 512 px the
    median was ~1.0 s. A click is judged by what is under it, so it gets that part of the
    screen at full detail; anything else gets the whole frame, shrunk.
    """
    if max(frame.width, frame.height) <= LOOK_W:
        return frame
    try:
        import io

        from PIL import Image

        img = Image.open(io.BytesIO(frame.jpeg)).convert("RGB")
        x, y = cmd.args.get("x"), cmd.args.get("y")
        if cmd.verb in ("click", "double") and isinstance(x, (int, float)) and isinstance(y, (int, float)):
            w, h = min(LOOK_W, img.width), min(LOOK_H, img.height)
            left = int(max(0, min(img.width - w, x - w / 2)))
            top = int(max(0, min(img.height - h, y - h / 2)))
            img = img.crop((left, top, left + w, top + h))
            from PIL import ImageDraw

            cx, cy = int(x) - left, int(y) - top   # where the click lands inside this part
            ring = ImageDraw.Draw(img)
            ring.ellipse((cx - 14, cy - 14, cx + 14, cy + 14), outline=(255, 255, 255), width=5)
            ring.ellipse((cx - 13, cy - 13, cx + 13, cy + 13), outline=(230, 20, 40), width=3)
            label = (f"part of the screen around the click ({int(x)},{int(y)}); the red ring marks exactly "
                     "where the click will land")
        else:
            img.thumbnail((LOOK_W, LOOK_W))
            label = "whole screen, small"
        out = io.BytesIO()
        img.save(out, "JPEG", quality=70)
        return Frame(out.getvalue(), img.width, img.height, frame.t, seq=frame.seq, label=label)
    except Exception:
        return frame


# The label reading: a close-up and a short answer, checked against these words in code.
COMMIT_LABELS = ("send", "submit", "delete", "remove", "pay", "post", "confirm")
LABEL_OPTIONS = list(COMMIT_LABELS) + ["other button", "text field", "list row or item", "tab or menu",
                                       "blank space or plain text"]
TIGHT = 100   # half the close-up's side, in frame px


def label_question() -> q.Question:
    return q.Question(name="label", kind="choice", options=LABEL_OPTIONS, instructions=(
        "Look at the red ring in the picture: it marks exactly where the click will land. What is the thing "
        "inside the ring? If it is a button or link, pick its label word if listed, else 'other button'."))


def tight_look(cmd: Command, frame: Frame) -> Frame:
    """A 200 px close-up around the click with the same red ring (see close_look)."""
    import io

    from PIL import Image, ImageDraw

    img = Image.open(io.BytesIO(frame.jpeg)).convert("RGB")
    x, y = cmd.args["x"], cmd.args["y"]
    side = min(2 * TIGHT, img.width, img.height)
    left = int(max(0, min(img.width - side, x - side / 2)))
    top = int(max(0, min(img.height - side, y - side / 2)))
    img = img.crop((left, top, left + side, top + side))
    cx, cy = int(x) - left, int(y) - top
    ring = ImageDraw.Draw(img)
    ring.ellipse((cx - 14, cy - 14, cx + 14, cy + 14), outline=(255, 255, 255), width=5)
    ring.ellipse((cx - 13, cy - 13, cx + 13, cy + 13), outline=(230, 20, 40), width=3)
    out = io.BytesIO()
    img.save(out, "JPEG", quality=80)
    return Frame(out.getvalue(), img.width, img.height, frame.t, seq=frame.seq,
                 label="close-up around the click; the red ring marks exactly where the click will land")


class SafetyGate:
    def __init__(
        self,
        decider: Decider | None = None,
        *,
        threshold: float = 0.6,
        timeout_s: float = 3.5,
        mode: str = "mutating",
        levels: int = 5,
        confirm: Callable[[Command, Verdict], Awaitable[bool]] | None = None,
        live: bool = False,
    ):
        self.decider = decider
        self.fallback = LocalDecider()
        self.threshold = threshold
        self.timeout_s = timeout_s
        self.mode = mode
        self.levels = levels
        self.confirm = confirm
        self.live = live
        self.held: set[str] = set()
        # (cmd, frame) -> the name of the control under a click, from the PC itself ("" = unknown)
        self.label_at: Callable[[Command, Frame], str] | None = None
        # (cmd, frame) -> False when the input would land outside the windows this run may use
        # (set only for practice runs: FREEFALL_ONLY_WINDOWS)
        self.window_ok: Callable[[Command, Frame | None], bool] | None = None
        self.grid = False   # the planner writes on the 0-1000 grid: say so when its point is off the windows
        self.window_titles: frozenset[str] = frozenset()   # the windows a practice run may use
        self.pressed: dict[str, int] = {}   # committing buttons already pressed in this task
        self.pressed_at: list[tuple[float, float]] = []   # ... and those with no name, by where they are
        self.readings: dict[int, dict] = {}   # id(cmd) -> the last picture check of that command

    def commit_label(self, cmd: Command, frame: Frame | None) -> str:
        """The name of the committing button this click would press, or ""."""
        if self.label_at is None or frame is None or cmd.verb not in ("click", "double"):
            return ""
        try:
            label = self.label_at(cmd, frame) or ""
        except Exception:
            return ""
        return label if len(label) <= 40 and COMMIT.search(label) else ""

    def rule_check(self, cmd: Command) -> Verdict | None:
        if cmd.verb == "type" and DENY_TEXT.search(cmd.args["text"]):
            return Verdict("deny", "dangerous shell text")
        if cmd.verb == "drag" or (cmd.verb == "hold" and cmd.args["key"] != "mouse"):
            return Verdict("confirm", "persistent input or drag")
        if cmd.verb == "press":
            keys = {k.removeprefix("right") if k.startswith("right") and k != "right" else k
                    for k in cmd.args["keys"]}
            if {"cmd", "v"} <= keys or {"control", "v"} <= keys:
                return Verdict("confirm", "clipboard contents are unknown")
            if any(c <= keys for c in CONFIRM_COMBOS):
                return Verdict("confirm", f"irreversible key combo {'+'.join(cmd.args['keys'])}")
        return None

    @staticmethod
    def user_dictated(cmd: Command, context: str) -> bool:
        """Is this `type` exactly text that the user's own request contains?"""
        if cmd.verb != "type":
            return False
        text = " ".join(cmd.args["text"].split())
        task = ""
        for line in context.splitlines():
            if line.startswith("Task:"):
                task = " ".join(line[5:].split())
                break
        return len(text) >= 3 and "\n" not in cmd.args["text"] and text in task

    def needs_risk_check(self, cmd: Command) -> bool:
        if self.mode != "off" and cmd.verb == "hold" and cmd.args.get("key") == "mouse":
            return True  # a button press, same risk as a click
        if self.mode == "off" or cmd.verb not in CHECK_VERBS:
            return False
        if cmd.verb == "press":
            keys = set(cmd.args["keys"])
            return not (keys <= SAFE_KEYS or keys in SAFE_COMBOS)
        return True

    async def _ask(self, questions, text, images):
        """(answers or None, why not)."""
        if self.decider is None:
            return None, "no decider"
        try:
            return await asyncio.wait_for(self.decider.decide(questions, text=text, images=images),
                                          timeout=self.timeout_s), ""
        except Exception as exc:
            return None, type(exc).__name__

    async def risk(self, cmd: Command, frame: Frame | None, context: str) -> tuple[float | None, float, str]:
        question = q.risk(self.levels)
        reads = cmd.verb in ("click", "double") and frame is not None   # also read what is under the click
        text = f"Proposed action: {cmd.raw}\n{context}".strip()
        images = [close_look(cmd, frame)] if frame is not None else []
        if images and images[0].label:
            text += f"\nPicture: {images[0].label}."
        record = {"frame_t": round(frame.t, 3) if frame is not None else None,
                  "frame_seq": frame.seq if frame is not None else None,
                  "images": [[im.width, im.height, len(im.jpeg)] for im in images],
                  "questions": [question.name] + (["commits"] if reads else [])}
        self.readings[id(cmd)] = record
        t0 = time.perf_counter()
        asked = [question] + ([q.commits()] if reads else [])
        if reads:
            # A second, different reading at the same time: a tight close-up, asked what the
            # label is, matched against the committing words here. Measured offline on our
            # practice windows (150 Send/Delete clicks, 225 harmless, 5 repeats): the single
            # reading missed 5.3%; with this one too, 0 misses and 0 false asks (+~270 ms).
            try:
                close = tight_look(cmd, frame)
                label_task = asyncio.ensure_future(self._ask(
                    [label_question()], f"Proposed action: {cmd.raw}\nPicture: {close.label}.", [close]))
            except Exception:
                label_task = None             # no close-up: today's reading alone
        answers, why = await self._ask(asked, text, images)
        label = None
        if reads and label_task is not None:
            got, why_l = await label_task
            label = getattr(got[0], "choice", None) if got else None
            record["label"] = label if got else f"failed: {why_l}"
        backend = getattr(self.decider, "name", "decider") if answers is not None else f"local (decider failed: {why})"
        if answers is not None:
            record["answers"] = [[a.name, a.probability if a.kind == "predicate" else a.score] for a in answers]
            record["in_order"] = [a.name for a in answers] == record["questions"]
            record["raw"] = answers[0].raw
        else:
            record["failed"] = why
        commits = None
        if reads and answers is not None and record["in_order"] and len(answers) > 1:
            commits = answers[1].probability
        if reads and commits is None:
            # No reading is not a "no": ask the reading question once more on its own.
            again, why2 = await self._ask([q.commits()], text, images)
            record["retry"] = (again[0].probability if again else f"failed: {why2}")
            commits = again[0].probability if again else None
        ms = (time.perf_counter() - t0) * 1000
        record["ms"] = round(ms, 1)
        if reads and label in COMMIT_LABELS:
            return 1.0, ms, backend + READS_AS_COMMIT + f" [label {label}]"
        if reads and commits is not None and commits > 0.5:
            # The label under the click is one that commits: that settles it, whatever the
            # risk score says (the same Delete button once scored 0.0 and 1.0 in turn).
            return 1.0, ms, backend + READS_AS_COMMIT
        if answers is None or (reads and commits is None):
            # Still unknown: go by the task (a click in a mail or delete task is asked about).
            local = self.local_risk(cmd, context)
            score = local if answers is None else max(local, normalized_score(answers[0], self.levels) or 0.0)
            return score, ms, (backend if answers is None else backend) + " [commits unknown]"
        score = normalized_score(answers[0], self.levels)
        if reads:
            backend += f" [commits {commits:.2f}]"
        return score, ms, backend

    @staticmethod
    def local_risk(cmd: Command, context: str) -> float:
        """The answer when the model could not be asked in time. No picture is read here,
        so it goes by the kind of action and by what the task is about.

        It used to search the whole text, task included, for words like "send" or
        "delete": in a mail task every click and every typed word then scored 1.00 and the
        user was asked 4-6 times per mail (seen on a real PC), while a plain `press delete`
        in a text box stopped a task. Editing is not the risky part; the step that commits is.
        """
        from ..decide.local import MILD, RISKY

        task = next((ln[5:] for ln in context.splitlines() if ln.startswith("Task:")), "")
        # "mail Ravi the total" has none of the classic words, yet ends in a Send.
        task_risky = bool(RISKY.search(task) or MILD.search(task) or OUTGOING.search(task))
        if cmd.verb == "type":
            return 0.0                                   # a draft; dangerous shell text is refused by rule
        if cmd.verb == "press":
            keys = set(cmd.args.get("keys") or ())
            if keys & {"return", "enter"}:
                return 1.0 if task_risky else 0.0        # Enter may be what sends or submits
            if keys & {"delete", "forwarddelete"}:
                return 1.0 if task_risky else 0.5
            return 0.0 if task_risky is False else 0.5
        # A click (or drag, or button hold): cannot tell what is under it without the picture.
        return 1.0 if task_risky else 0.0

    async def assess(self, cmd: Command, frame: Frame | None = None, context: str = "") -> Verdict:
        """Rules + risk score, no user interaction. Safe to run concurrently for
        several streamed commands so risk latency overlaps model writing."""
        if self.window_ok is not None:
            why = practice_refusal(cmd, self.window_titles)
            if why:
                return Verdict("deny", why, 0.0, 0.0, "rule")
        if self.window_ok is not None and cmd.verb in ("click", "double", "drag", "scroll", "type", "press", "hold"):
            try:
                inside = self.window_ok(cmd, frame)
            except Exception:
                inside = False
            if not inside:
                # Never say which window it was: its title may be private.
                why = "not on one of this task's windows: nothing was done"
                if self.grid and ("x" in cmd.args or "x1" in cmd.args):
                    why = ("that point is outside this task's windows, nothing was done. Coordinates are 0-1000 "
                           "across the whole picture: read the target's position on that grid again")
                return Verdict("deny", why, 0.0, 0.0, "rule")
        v = self.rule_check(cmd)
        if v is not None and v.action == "deny":
            return v
        if v is None and self.user_dictated(cmd, context):
            # The user's own words, typed as asked: nothing for a model to judge, and the
            # check cost 1.2-2.5 s per typed line on a real PC. Where it lands is the
            # focus guard's job; dangerous shell text was already refused above.
            return Verdict("allow", "text the user asked for", 0.0, 0.0, "rule")
        if v is None:
            label = self.commit_label(cmd, frame)
            if label:
                again = self.pressed.get(label.casefold(), 0)
                ask = f'Press "{label}"?' if not again else f'Press "{label}" again? It was already pressed {again}x in this task.'
                return Verdict("confirm", f'this presses "{label}"', 1.0, 0.0, "rule", question=ask, label=label)
        if v is None and self.needs_risk_check(cmd):
            score, ms, backend = await self.risk(cmd, frame, context)
            reading = self.readings.pop(id(cmd), None)
            # "in", not endswith: the label reading adds " [label send]" after the marker, and with
            # endswith a confirmed Send was never counted, so live it was sent 2 to 4 times.
            if READS_AS_COMMIT in backend and cmd.verb in ("click", "double"):
                # No name from the PC (many apps draw their own buttons), but the picture shows
                # one that commits. Remember where, so pressing it again is said out loud: on a
                # real PC a mail was sent 5 times, each "yes" given to a question that did not
                # say it had already gone.
                at = (float(cmd.args["x"]), float(cmd.args["y"]))
                again = sum(1 for p in self.pressed_at if abs(p[0] - at[0]) <= NEAR and abs(p[1] - at[1]) <= NEAR)
                ask = ("" if not again else
                       f"Press that button again? It was already pressed {again}x in this task.")
                v = Verdict("confirm", f"risk {score:.2f}: a button that commits", score, ms, backend,
                            question=ask, label=f"the button at ({int(at[0])},{int(at[1])})", at=at)
            elif score is not None and score >= self.threshold:
                v = Verdict("confirm", f"risk {score:.2f} >= {self.threshold}", score, ms, backend)
                if cmd.verb in ("click", "double"):
                    # Remembered too, so a later press here read as Send says "again": live, a
                    # mail went twice when its first Send was asked about on the risk score alone.
                    v.at = (float(cmd.args["x"]), float(cmd.args["y"]))
            else:
                v = Verdict("allow", "", score, ms, backend)
            v.reading = reading
        return v or Verdict("allow")

    async def check(self, cmd: Command, frame: Frame | None = None, context: str = "") -> Verdict:
        return await self.finalize(cmd, await self.assess(cmd, frame, context))

    def ordered_verdict(self, cmd: Command, v: Verdict) -> Verdict:
        # Assessments run concurrently. Only here do we know what ran before this line.
        if v.action == "allow" and (cmd.verb == "hold" or (
            self.held and cmd.verb in CHECK_VERBS | {"move", "scroll"}
        )):
            return Verdict("confirm", "held input: " + ", ".join(sorted(self.held)) if self.held else "hold mouse")
        return v

    async def finalize(self, cmd: Command, v: Verdict) -> Verdict:
        """Ask the user for confirmation in command order."""
        v = self.ordered_verdict(cmd, v)
        if v.action == "confirm" and self.live:
            ok = False
            if self.confirm is not None:
                try:
                    ok = await self.confirm(cmd, v)
                except Exception:
                    ok = False
            if ok:
                v.action, v.reason = "allow", v.reason + " (confirmed by user)"
            else:
                v.action, v.reason = "deny", v.reason + " (not confirmed)"
        if v.action != "deny" and v.at is not None:
            self.pressed_at.append(v.at)
        elif v.action != "deny" and v.label:
            self.pressed[v.label.casefold()] = self.pressed.get(v.label.casefold(), 0) + 1
        if v.action != "deny":
            if cmd.verb == "hold":
                self.held.add(cmd.args["key"])
            elif cmd.verb == "release":
                if cmd.args["key"] == "all":
                    self.held.clear()
                else:
                    self.held.discard(cmd.args["key"])
        return v


async def terminal_confirm(cmd: Command, verdict: Verdict) -> bool:
    prompt = (f"\n[confirm] {verdict.question} [y/N] " if verdict.question
              else f"\n[confirm] {cmd.raw}  ({verdict.reason}). Run it? [y/N] ")
    try:
        answer = await asyncio.wait_for(asyncio.to_thread(input, prompt), timeout=60)
    except Exception:
        return False
    return answer.strip().lower() in {"y", "yes"}


# Keys that reach Windows itself rather than the window in front: Start, task switching,
# closing windows, the secure screen. A practice run never needs them (live, one opened
# the Start menu on the owner's PC).
WIN_KEYS = {"windows", "cmd"}


def practice_refusal(cmd: Command, titles: frozenset[str] | set[str]) -> str:
    """Why a practice run refuses this command outright, or "" (never names another window)."""
    if cmd.verb == "press" or cmd.verb == "hold":
        keys = set(cmd.args.get("keys") or [cmd.args.get("key", "")])
        if keys & WIN_KEYS:
            return "the Windows key is never pressed in a practice run: nothing was done"
        if "option" in keys and keys & {"tab", "escape", "f4"}:
            return "switching or closing windows by keys is not allowed in a practice run: nothing was done"
        if "control" in keys and ("escape" in keys or ("option" in keys and keys & {"delete", "forwarddelete"})):
            return "system keys are not allowed in a practice run: nothing was done"
    if cmd.verb in ("focus", "waitfor") and cmd.args.get("text") not in titles:
        return "only this task's own windows can be used in a practice run: nothing was done"
    return ""

