"""The planner loop.

Per turn: take the newest frame, build context, stream the model, parse each
complete line and push it onto a dispatch queue while the model keeps
writing. A single dispatcher task runs safety -> executor in order. After the
stream ends, wait for the screen to react, then start the next turn with the
newest frame, held modifiers and confirmed commands.
"""
from __future__ import annotations

import asyncio
import re
import sys
import time
from dataclasses import dataclass, field
from typing import Callable, TextIO, Protocol

from ..act.events import HeldState, OSEvent
from ..act.executor import ExecResult
from ..act.mapping import Mapping
from ..winplatform import PILL_TITLE
from ..clock import ActionTiming, SessionClock
from ..commands import MUTATING, NORM1000, Command, LineParser, Rejected, coordinate_space, parse_line, wants_square
from ..decide import base as dq
from ..decide.base import Decider
from ..providers.base import Message, Provider
from ..safety.gate import NEAR, SafetyGate, Verdict
from ..safety.killswitch import KillSwitch
from ..tasks import TaskStore
from ..telemetry import Telemetry
from ..types import Frame, square_picture
from .prompt import build_context, system_prompt

DEICTIC = re.compile(r"\b(this|that|these|those|here|there|it)\b", re.I)


# Where Enter starts something that shows up later (a real run typed into the wrong app
# while Notepad was still opening): never carry on typing after Enter there.
LAUNCHERS = {"searchhost", "searchapp", "startmenuexperiencehost", "explorer", "shellexperiencehost",
             "powertoys.powerlauncher", "spotlight", "finder", "dock"}


@dataclass
class BrainConfig:
    max_turns: int = 6
    max_seconds: float = 120.0
    max_tokens: int = 600
    frames_per_turn: int = 1
    app_response_timeout_s: float = 1.5
    settle_quiet_s: float = 0.25  # after the first reaction, wait until the screen holds still this long
    settle_max_s: float = 1.0  # ... but never longer than this
    enter_click_after_s: float = 0.8  # a click after Enter in the same window looks at a picture this late
    dry_run: bool = True
    verify_done: bool = True
    done_threshold: float = 0.5  # step_done below this: keep going, or report unverified
    # After a turn that acted but did not say done, ask step_done about the
    # whole task while the next planner turn starts; at or above this the task
    # ends verified and that turn's commands never run. None disables it.
    early_done_threshold: float | None = 0.8
    replan_check: bool | None = None  # default: on in live mode only
    replan_min_area: float = 0.02  # changes smaller than this share of the frame never trigger needs_replan
    show_events: bool = True
    # How the planner writes X Y: "auto" (the provider's convention), "pixels"
    # or "norm1000" (a 0-1000 grid, converted to the frame's pixels).
    coordinate_space: str = "auto"


MAX_TURN_COMMANDS = 12  # a garbled reply once sent about 30 lines in one turn
# Final done check: read every copied or written value, not the gist. Offline on 39 end screens this
# caught a misread number the plain question passed, with no wrong "not done" on good ones.
SELF_CHECK = ("\nBefore you answer: list every value this task copies or writes (numbers, names, titles, lines). "
              "For each one, read it in the pictures, character by character, where it came from (or in the "
              "task text) and where it was put. Answer yes only if every value is exactly right and in exactly "
              "the right place (the right cell, the title versus the body).")
# A rename, move or replace takes the old value away: asking to find each value "where it came from"
# made the judge look for the old file name, not find it, and refuse correct renames.
SELF_CHECK_REPLACE = ("\nBefore you answer: list every new value this task writes (names, numbers, titles, lines). "
                      "For each one, read it in the pictures, character by character, where it was put, and "
                      "compare it with the task text. The old value is meant to be gone: do not look for it. The item "
                      "showing its new value where the old one was, with the old one gone and the form empty "
                      "again, is what success looks like: no other proof of the action is needed. "
                      "Answer yes only if every new value is exactly right and in exactly the right place.")
REPLACES = re.compile(r"\b(rename|renamed|move|moved|replace|replaced|change\s+\S+\s+to|swap)\b", re.I)


@dataclass
class RunResult:
    status: str  # done | unverified | max_turns | timeout | stopped | error
    summary: str = ""
    turns: int = 0
    commands: int = 0
    timings: list[ActionTiming] = field(default_factory=list)
    error: str | None = None
    verified_p: float | None = None  # step_done probability when the model said done


class Printer:
    def __init__(self, clock: SessionClock, out: TextIO | None = None):
        self.clock = clock
        self.out = out or sys.stdout

    def __call__(self, msg: str) -> None:
        self.out.write(f"[{self.clock.now():7.3f}] {msg}\n")
        self.out.flush()

    def raw(self, msg: str) -> None:
        self.out.write(msg + "\n")
        self.out.flush()


def _mono_to_session(clock: SessionClock, mono: float | None) -> float | None:
    return None if mono is None else clock.from_mono(mono)


class FrameSource(Protocol):
    def latest(self, n: int = 1) -> list[Frame]: ...
    def newest(self) -> Frame | None: ...
    async def wait_first(self, timeout: float = 5) -> Frame | None: ...
    async def wait_change_after(self, t: float, timeout: float) -> Frame | None: ...


class CommandSink(Protocol):
    held: HeldState
    killswitch: KillSwitch
    async def execute(self, cmd: Command, frame: Frame | None) -> ExecResult: ...
    def release_all(self) -> list[OSEvent]: ...


class Brain:
    def __init__(
        self,
        *,
        provider: Provider,
        decider: Decider | None,
        ring: FrameSource,
        executor: CommandSink,
        gate: SafetyGate,
        clock: SessionClock,
        telemetry: Telemetry | None = None,
        tasks: TaskStore | None = None,
        killswitch: KillSwitch | None = None,
        config: BrainConfig | None = None,
        printer: Printer | Callable[[str], None] | None = None,
        cursor: Callable[[], tuple[float, float]] | None = None,
        ax_chain: Callable[[float, float], list] | None = None,
        user_idle: Callable[[], float] | None = None,
        pointer=None,
    ):
        self.provider = provider
        # Pointer lane for `point "..."` lines; None = not available here.
        self.pointer = pointer
        self.decider = decider
        self.ring = ring
        self.space = coordinate_space(provider, (config or BrainConfig()).coordinate_space)
        self.square = self.space == NORM1000 and wants_square(getattr(provider, "model", "") or "")
        self.executor = executor
        self.gate = gate
        if self.gate is not None and hasattr(self.gate, "grid"):
            self.gate.grid = self.space == NORM1000
        self.clock = clock
        self.telemetry = telemetry
        self.tasks = tasks or TaskStore()
        self.killswitch = killswitch or executor.killswitch
        self.cfg = config or BrainConfig()
        self.print = printer or Printer(clock)
        self.cursor = cursor
        self.ax_chain = ax_chain
        self.user_idle = user_idle
        self.confirmed: list[str] = []
        self.feedback: list[str] = []
        self._said: set[str] = set()  # say lines already spoken this task
        self.transcript: list[str] = []
        self.hints: list[str] = []
        self.timings: list[ActionTiming] = []
        self.extra_images: list[Frame] = []
        self.interrupted = asyncio.Event()
        self.task_from_partial = False
        self._done_summary: str | None = None
        self._last_dispatch_t: float | None = None
        self._interrupt_reason = ""
        # Focus guard (live): who gets the keyboard right now, as (title, app).
        from ..winplatform import focus_window, foreground_window, list_windows

        self.foreground = foreground_window
        self.focus_window = focus_window
        self.list_windows = lambda: list_windows(task=getattr(self, "task", "") or "")
        self.on_say: Callable[[str], None] | None = None  # e.g. speak it aloud
        self.take_words: Callable[[], list[str]] | None = None  # what the user said since last asked
        self.page_address: Callable[[], str] | None = None      # the browser's address, compared locally only
        self.on_status: Callable[[Command, str | None, int], None] | None = None  # a step is starting
        self.standing = ""  # the user's standing instructions, sent with every turn
        self._steps = 0
        self._committed: list[str] = []
        self._done_refused = 0
        self._click_probe = None
        self.marked: tuple[int, int, int, int] | None = None  # area the user circled (screen pixels), see mark.py
        self.never_look: list[str] = []  # apps that get no input from us (see neverlook.py)
        self.own_boxes: Callable[[], list] | None = None  # screen boxes of our own icon: never clicked
        self.own_at: Callable[[int, int], bool | None] | None = None  # is this point on our own window?
        self._typed: dict[str, int] = {}  # text -> times typed this run
        # Clicks of this turn and of the last one, (x, y, was it the turn's last input). A real run
        # clicked Calendar's Add twice: the new event was below the visible rows, the next picture
        # looked the same, and the event was added twice.
        self._turn_clicks: list[list] = []
        self._prev_clicks: list[list] = []
        self._turn_kinds: set[str] = set()
        self._repeat_held: set[tuple[int, int]] = set()
        self._click_only_turns = 0
        self._nudged: set[str] = set()  # texts whose first repeat was held back once
        self._enter_owed: str | None = None  # input cut off after an Enter and not yet sent
        self.want_fresh: Callable[[float], None] | None = None  # ask capture for a frame after an input
        self._seen_fronts: dict[str, Frame] = {}  # window in front -> newest frame taken with it in front
        self._noted_fronts: set[str] = set()  # windows in front while the agent wrote a note
        self._worked_ids: dict[str, int] = {}  # window the agent sent input to or noted in -> handle
        self._wrote: list[str] = []  # text this task typed (or "<paste>"), for the exact-values check
        # Full-resolution close-ups of those windows for the final done check: (handles) -> pictures.
        # The caller crops them from a never-look-masked grab; the judge gets no titles.
        self.closeups: Callable[[list[int]], list[Frame]] | None = None
        self._enter_front: str | None = None  # window in front when a plain Enter went out
        self._enter_front_id: int | None = None  # ... and its handle
        self.front_id: Callable[[], int | None] | None = None  # handle of the window in front
        # Handles of the front program's open pop-up lists (Windows); None elsewhere.
        self.popups: Callable[[], frozenset[int]] | None = None
        self._popups_before: frozenset[int] | None = None
        self._popup_click_t = 0.0
        # Controls of the window in front (controls.front_controls), numbered for the planner.
        self.controls: Callable[[], list] | None = None
        self._numbers: dict[int, tuple[int, int]] = {}
        self.popup_rect: Callable[[int], tuple[float, float, float, float] | None] | None = None
        self._open_list: tuple[float, float, float, float] | None = None
        self._zoom_at: tuple[float, float] | None = None
        self._dead_spots: list[list[float]] = []
        # (kind, name, chosen) of a radio button or check box at a global point (Windows UIA).
        self.choice_at: Callable[[float, float], tuple[str, str, bool] | None] | None = None
        self._choice_clicks: list[tuple[float, float]] = []
        self._commit_waiting: str | None = None
        self.keep_frame: Callable[[Frame, int], object] | None = None   # practice runs save frames
        self._skip_rest: str | None = None  # why the rest of this turn's input is dropped
        self._front_is_new = False  # a focus/waitfor this turn brought another window to the front
        self._look_first = False  # an Enter went out: the screen may be changing a lot
        self._expect_change_until = 0.0  # a wait we were told to do: screen changes until then are ours
        self._watchers: list[asyncio.Task] = []  # app-response clocks, outlive their turn
        self._hold: asyncio.Event | None = None  # set = the next turn's commands may run
        self._turn_mutated = False
        self.last_point = None  # PointResult of the last `point` line

    # ------------------------------------------------------------------ utils
    def _log(self, type_: str, **fields) -> None:
        if self.telemetry:
            self.telemetry.event(type_, **fields)

    def interrupt(self, reason: str = "user input") -> None:
        """Called from the input monitor (any thread) when the user takes over."""
        self._interrupt_reason = reason
        self.interrupted.set()
        self._log("interrupt", reason=reason)

    def _hear_more(self) -> int:
        """Words the user said while the task was working change the task from
        here on: the planner is told, and "done" is judged against them too."""
        if self.take_words is None:
            return 0
        try:
            words = [w for w in self.take_words() if w and w.strip()]
        except Exception:
            return 0
        for w in words:
            self.transcript.append(w)
            self.task = f"{self.task}\nWhile you were working the user added: {w}"
            self.feedback.append(
                f"The user just said, while you were working: {w!r}. Do what they say now: it may "
                "correct, change or add to the task. Check the screen first; undo a wrong step if they ask.")
            self.print(f"user added: {w!r}")
            self._log("user_added", text=w)
        if words:
            self._said = set()
            self._turn_mutated = False   # no early "done" on the old request
            self._mark_address()
        return len(words)

    def add_utterance(self, text: str) -> None:
        """Final transcript. If the task started from a partial, upgrade it."""
        self.transcript.append(text)
        if self.task_from_partial and getattr(self, "task", None):
            self.task_from_partial = False
            if text.strip() != self.task.strip():
                self.feedback.append(f"The user finished speaking; full request: {text!r}")
                self.task = text

    def _cursor_px(self, frame: Frame) -> tuple[int, int] | None:
        if not self.cursor or frame.display is None:
            return None
        try:
            gx, gy = self.cursor()
        except Exception:
            return None
        return Mapping.for_frame(frame).to_shot(gx, gy)

    async def _decide(self, questions, *, text: str, images=()) -> list | None:
        if self.decider is None:
            return None
        t0 = time.perf_counter()
        try:
            answers = await asyncio.wait_for(self.decider.decide(questions, text=text, images=list(images)), 8.0)
        except Exception as exc:
            self.print(f"decide {','.join(q.name for q in questions)} failed: {type(exc).__name__}: {str(exc)[:120]}")
            self._log("decision_error", questions=[q.name for q in questions], error=str(exc)[:300])
            return None
        ms = (time.perf_counter() - t0) * 1000
        self._log(
            "decision",
            backend=getattr(self.decider, "name", ""),
            ms=round(ms, 1),
            answers=[{k: v for k, v in a.__dict__.items() if v is not None} for a in answers],
        )
        return answers

    # --------------------------------------------------------------- grounding
    async def ground_target(self, utterance: str, frame: Frame) -> None:
        """Resolve 'this/that' to an AX element near the cursor via `target`."""
        if not DEICTIC.search(utterance) or not self.ax_chain or not self.cursor or frame.display is None:
            return
        try:
            gx, gy = self.cursor()
            chain = self.ax_chain(gx, gy)
        except Exception:
            return
        labels, seen = [], set()
        for el in chain:
            lbl = el.label()
            if lbl not in seen:
                seen.add(lbl)
                labels.append((lbl, el))
        if len(labels) < 2:
            if labels:
                self.hints.append(f"Element under the cursor: {labels[0][0]}")
            return
        answers = await self._decide(
            [dq.target([l for l, _ in labels])], text=f"User said: {utterance}", images=[frame]
        )
        if not answers or answers[0].choice is None:
            return
        el = dict(labels)[answers[0].choice]
        m = Mapping.for_frame(frame)
        center = m.to_shot(el.x + el.w / 2, el.y + el.h / 2) if el.w else None
        if center and self.space == NORM1000:
            center = (round(center[0] * 1000 / frame.width), round(center[1] * 1000 / frame.height))
        where = f" at {center[0]} {center[1]}" if center else ""
        self.hints.append(f"User most likely means: {answers[0].choice}{where}")
        self.print(f"target -> {answers[0].choice}{where}")

    # ---------------------------------------------------------------- dispatch
    def _on_own_window(self, cmd: Command, frame: Frame) -> bool:
        a = cmd.args
        spots = [(a[x], a[y]) for x, y in (("x", "y"), ("x1", "y1"), ("x2", "y2")) if x in a and y in a]
        if not spots or frame is None:
            return False
        try:
            boxes = self.own_boxes()
            m = Mapping.for_frame(frame)
            for i, (sx, sy) in enumerate(spots):
                gx, gy = m.to_global(sx, sy)
                if not any(l <= gx < r and t <= gy < b for l, t, r, b in boxes):
                    continue
                # inside our window's rectangle: refuse only where the click would really land on it
                # (the bar's rectangle includes a clear shadow margin that clicks pass through)
                hit = self.own_at(gx, gy) if self.own_at else None
                if i == 0 and hit == PILL_TITLE and getattr(self.executor, "pointer", None) is not None:
                    continue          # the bar's pill steps aside for this action (the pointer tells it)
                if hit is None or hit:
                    return True
        except Exception:
            return False
        return False

    @staticmethod
    def _plain_enter(cmd: Command) -> bool:
        return cmd.verb == "press" and list(cmd.args["keys"]) in (["enter"], ["return"])

    async def _dispatch(self, cmd: Command, timing: ActionTiming, frame: Frame, assessment: asyncio.Task | None = None) -> None:
        if self.killswitch.stopped or self.interrupted.is_set():
            self.confirmed.append(f"{cmd.as_written} (skipped: interrupted)")
            if assessment is not None:
                assessment.cancel()
            return
        if self.on_status and cmd.verb not in ("say", "task", "note"):
            self._steps += 1
            try:
                self.on_status(cmd, self._focused(), self._steps)
            except Exception:
                pass
        if not self.cfg.dry_run and self._skip_rest is None and self.never_look and cmd.verb in MUTATING:
            from ..neverlook import is_blocked

            try:
                front = self.foreground()
            except Exception:
                front = None
            if front and is_blocked(front[1], self.never_look):
                self._skip_rest = f"{front[1]} is in front and is on the user's never-look list"
                self.feedback.append(
                    f"Stopped before {cmd.as_written}: {self._skip_rest}. You may not see or control it. "
                    'Use focus "name" to go to another window, or tell the user with say and finish.')
        if not self.cfg.dry_run and self._skip_rest is None and self.own_boxes and self._on_own_window(cmd, frame):
            # A real run clicked the assistant's own floating icon, which is a tap: it stopped itself.
            self._skip_rest = "that spot is the assistant's own floating icon, not part of the user's screen"
            self.feedback.append(
                f"Not done: {cmd.as_written}: {self._skip_rest}. Never click or drag there; "
                "it only shows what you are doing.")
        if (not self.cfg.dry_run and self._skip_rest is None and self._look_first
                and cmd.verb in ("type", "press") and self._enter_front is not None):
            # Enter in a text box is only a new line. If, once the screen has reacted, the very
            # same window is still in front, typing may go on (no coordinates are involved).
            # On a real PC every "add a line" task paid a whole extra turn (4-5 s) for the cut.
            await self._settle()
            program = self._enter_front.rsplit("|", 1)[-1].lower().removesuffix(".exe")
            if (self._front_key() == self._enter_front and program not in LAUNCHERS
                    and self._enter_front_id is not None and self._front_id() == self._enter_front_id):
                self._look_first = False
        if (not self.cfg.dry_run and self._skip_rest is None and self._look_first
                and cmd.verb in ("click", "double") and self._enter_front is not None and frame is not None):
            # Filling a sheet or a form cell by cell (click, type, Enter) landed one cell per turn:
            # 4-10 turns where typing the same values with newlines took 1. A click may go on when,
            # once the screen has reacted, the same window is in front and the spot it aims at
            # looks as it did in the picture its position was read from (a selection box moving
            # one cell is a small change; a page, dialog or menu that opened over it is not).
            await self._settle_after_enter()
            program = self._enter_front.rsplit("|", 1)[-1].lower().removesuffix(".exe")
            newest = self.ring.newest()
            if (self._front_key() == self._enter_front and program not in LAUNCHERS
                    and self._enter_front_id is not None and self._front_id() == self._enter_front_id
                    and newest is not None and newest is not frame
                    and spot_unchanged(frame, newest, cmd.args.get("x"), cmd.args.get("y"))):
                self._look_first = False
        if not self.cfg.dry_run and self._skip_rest is None and self._look_first and cmd.verb in MUTATING:
            # Enter usually launches or submits something. More input now would
            # go to whatever window is in front (a real run typed into the wrong
            # app while Notepad was still opening).
            self._skip_rest = ('the screen changes after Enter: write waitfor "App or window name" before more '
                               "input, or continue next turn")
            self.feedback.append(f"Stopped before {cmd.as_written}: {self._skip_rest}. Enter was already "
                                 "pressed once: do not press it again, only send what was not run.")
            if not self._plain_enter(cmd):
                self._enter_owed = cmd.as_written
        elif (not self.cfg.dry_run and self._skip_rest is None and self._enter_owed
                and self._plain_enter(cmd)):
            # Real runs: the note above is seen for one turn only. A turn later the model sent
            # its whole plan again (press enter, type ...) and left an empty line. This Enter
            # is dropped; the lines after it in the same turn still run.
            self.feedback.append(
                f"Left out {cmd.as_written}: Enter was already pressed and nothing was sent after it. "
                f"What is still missing is {self._enter_owed}.")
            self.confirmed.append(f"{cmd.as_written} (skipped: Enter already pressed)")
            self.print(f"  skipped {cmd.raw} (Enter already pressed)")
            if assessment is not None:
                assessment.cancel()
            timing.dispatched_t = self.clock.now()
            timing.extra["verdict"] = "skipped"
            self._finish_timing(timing)
            return
        if cmd.verb == "press" and ("delete" in cmd.args["keys"] or (
                "control" in cmd.args["keys"] and cmd.args["keys"][-1] in {"a", "z", "x"})):
            # Clearing or selecting what is there is how a wrong entry gets fixed: the
            # same text may be needed again (a real run was refused its own correction).
            self._typed = {}
            self._nudged = set()
        if not self.cfg.dry_run and self._skip_rest is None and cmd.verb == "type":
            # A failed done-check made a real run type the same line six times.
            text = cmd.args["text"]
            if len(text) >= 4 and self._typed.get(text, 0) == 1 and text not in self._nudged:
                # A real run typed "hello world" twice and called it done. The first repeat is
                # held back once: look at the screen; asking again after that is allowed.
                self._nudged.add(text)
                self._skip_rest = "that exact text was already typed once in this task"
                self.feedback.append(
                    f"Held back {cmd.as_written}: {self._skip_rest}. Look at the screenshot: if it is "
                    "there, do not type it again (say done if the task is finished). If it really is "
                    "needed a second time in another place, send the line again."
                )
            elif len(text) >= 4 and self._typed.get(text, 0) >= 2:
                self._skip_rest = "that exact text was already typed twice"
                self.feedback.append(
                    f"Refused {cmd.as_written}: {self._skip_rest}. It is on the screen or went to another "
                    "window; look before typing it again, or say what blocks you."
                )
            else:
                self._typed[text] = self._typed.get(text, 0) + 1
        if (not self.cfg.dry_run and self._skip_rest is None and cmd.verb in ("click", "double")
                and self._repeats_button(cmd, frame)):
            self._skip_rest = "you pressed that same button at the end of your last turn"
            self.feedback.append(
                f"Held back {cmd.as_written}: {self._skip_rest}, and pressing it twice can add or send "
                "something twice. First check whether the first press worked: the result may be out of "
                "view (scroll the list, calendar or page, or inspect the area). If it really did nothing, "
                "send the click again.")
        if (not self.cfg.dry_run and self._skip_rest is None and self._front_is_new
                and cmd.verb in ("click", "double", "drag", "scroll")):
            # Live: clicks written in the same turn as the focus that brought another window forward
            # missed their field 5 times in 39 (1 in 167 otherwise): the positions were read off a
            # picture taken before that window was in front. Keys and typing are not held back.
            self._skip_rest = "another window came to the front this turn and you have not seen it yet"
            self.feedback.append(f"Stopped before {cmd.as_written}: {self._skip_rest}. The window you asked "
                                 "for is in front now: read positions off the new screenshot and continue "
                                 "from there. Do not repeat the focus or waitfor line.")
        if not self.cfg.dry_run and self._skip_rest is None and cmd.verb in MUTATING:
            await self._list_opened(cmd)
        if not self.cfg.dry_run and self._skip_rest is None and cmd.verb in ("click", "double"):
            x, y = cmd.args.get("x"), cmd.args.get("y")
            if any(s[2] >= 2 and abs(s[0] - x) <= DEAD_NEAR and abs(s[1] - y) <= DEAD_NEAR
                   for s in self._dead_spots if isinstance(x, (int, float)) and isinstance(y, (int, float))):
                # Live: one dead spot was clicked 9 to 13 times in a row (a radio button one off).
                self._skip_rest = "that spot was clicked twice already and changed nothing either time"
                self._zoom_at = (x, y)
                self.feedback.append(
                    f"Stopped before {cmd.as_written}: {self._skip_rest}. If what you wanted there is already "
                    "set, move on to the next step. Otherwise it is somewhere else: read its position again.")
        if self._skip_rest is not None and cmd.verb in MUTATING | {"wait", "waitfor", "focus", "done", "point"}:
            self.confirmed.append(f"{cmd.as_written} (skipped: not run)")
            self.print(f"  skipped {cmd.raw}")
            if assessment is not None:
                assessment.cancel()
            timing.dispatched_t = self.clock.now()
            timing.extra["verdict"] = "skipped"
            self._finish_timing(timing)
            return
        if cmd.verb in MUTATING and cmd.verb != "press":
            # text or a click goes out again: the cut-off is over (End or arrows do not count,
            # the plan that was sent again began with `press end`)
            self._enter_owed = None
        if cmd.verb in ("waitfor", "focus"):
            if assessment is not None:
                assessment.cancel()
            front_before = None if self.cfg.dry_run else self._front_key()
            if cmd.verb == "focus" and not self.cfg.dry_run:
                try:
                    found = self.focus_window(cmd.args["text"])
                except Exception:
                    found = False
                if not found and sys.platform == "win32":
                    open_now = "; ".join(self.list_windows()) or "none"
                    self._skip_rest = f"no open window is called {cmd.args['text']!r}"
                    self.confirmed.append(f"{cmd.as_written} (failed: no such window)")
                    self.feedback.append(f"focus failed: {self._skip_rest}. Open windows: {open_now}.")
                    self.print(f"  focus {cmd.args['text']!r}: no such window; rest of this turn skipped")
                    timing.dispatched_t = self.clock.now()
                    timing.extra.update(verdict="allow", error="focus_not_found")
                    self._finish_timing(timing)
                    return
            await self._waitfor(cmd, timing)
            if not self.cfg.dry_run and self._skip_rest is None and self._front_key() != front_before:
                self._front_is_new = True
            if cmd.verb == "focus" and not self.cfg.dry_run:
                # Another window is in front now. Real runs judged the next turn on a
                # picture from before the switch (focus was not counted as an input).
                self._last_dispatch_t = self.clock.now()
                if self.want_fresh is not None:
                    try:
                        self.want_fresh(self._last_dispatch_t)
                    except Exception:
                        pass
            return
        if cmd.verb == "point":
            if assessment is not None:
                assessment.cancel()  # each line the pointer returns is gated on its own
            await self._point(cmd, timing, frame)
            return
        if cmd.verb == "note":
            self.tasks.note(cmd.args["text"])
            key = None if self.cfg.dry_run else self._front_key()
            if key:
                self._noted_fronts.add(key)
                self._worked_in(key)
        elif cmd.verb == "task":
            self._task_cmd(cmd)
        elif cmd.verb == "say":
            said = " ".join(cmd.args["text"].lower().split())
            if said in self._said:
                # Seen on a real Windows run: the same "I'll open Notepad" each turn.
                self.feedback.append("You already said that. Do not repeat say lines; continue the task.")
            else:
                self._said.add(said)
                self.print(f'say: "{cmd.args["text"]}"')
                if self.on_say:
                    self.on_say(cmd.args["text"])
        elif cmd.verb == "show":
            self._show(cmd, frame)
            self._showed = True
        elif cmd.verb == "inspect":
            self._inspect(cmd, frame)
        elif cmd.verb == "done":
            self._done_summary = cmd.args["text"] or "done"

        if cmd.verb == "setting":                  # judged on the user's own words, never the screen's
            from ..safety.gate import setting_verdict

            if assessment is not None:
                assessment.cancel()
            assessment = asyncio.get_running_loop().create_future()
            assessment.set_result(setting_verdict(cmd, self.task))
        if assessment is None:
            context = f"Task: {self.task}\nRecent: {'; '.join(self.confirmed[-4:])}"
            assessment = asyncio.ensure_future(self.gate.assess(cmd, frame, context))
        first: Verdict = await assessment
        if cmd.verb in ("click", "double"):
            timing.extra["first"] = _reading_log(first)
            if first.action == "allow":
                first = await self._recheck_stale(cmd, frame, first, timing)
        if first.action == "confirm" and getattr(first, "label", "") and getattr(self.gate, "live", False):
            first = await self._fields_before_commit(cmd, first)
            first = self._say_what_goes_out(first)
        verdict: Verdict = await self.gate.finalize(cmd, first)
        timing.extra["verdict"] = verdict.action
        if verdict.risk is not None:
            timing.extra["risk"] = round(verdict.risk, 3)
            timing.extra["risk_ms"] = round(verdict.decision_ms or 0, 1)
            timing.extra["risk_backend"] = verdict.backend
        if verdict.action == "deny":
            timing.dispatched_t = self.clock.now()
            self.confirmed.append(f"{cmd.as_written} (denied: {verdict.reason})")
            self.print(f"  DENIED {cmd.raw}: {verdict.reason}")
            self._finish_timing(timing)
            if verdict.reason.endswith("(not confirmed)"):
                # The user was asked and said no (or did not answer). A real run then asked
                # the same thing again and, refused twice, typed "yes" itself. A no ends the task.
                self.killswitch.trigger("Stopped: that step was not approved.")
            return
        if getattr(verdict, "label", ""):
            # The planner and the done check must know this happened: after a real Send the
            # form cleared, the check said "not done", and the mail was written and sent again.
            self._committed.append(verdict.label)
            self._commit_waiting = None
            self.feedback.append(
                f'The user approved it and "{verdict.label}" has now been pressed ({len(self._committed)} approved '
                "step(s) so far). The app may clear or change after it: that is the result, not a failure. "
                "Do not press it again unless the task itself needs another one.")
        if cmd.verb == "setting":
            self._setting(cmd)
            timing.dispatched_t = self.clock.now()
            self._finish_timing(timing)
            return
        if cmd.verb == "wait" and self._last_dispatch_t is not None:
            # The planner asked for time after its own action (an app opening):
            # what appears meanwhile is expected, not a stale plan.
            self._expect_change_until = self.clock.now() + cmd.args.get("ms", 0) / 1000 + 1.0
        enter = cmd.verb == "press" and bool({"return", "enter"} & set(cmd.args.get("keys", [])))
        if enter and not self.cfg.dry_run:
            self._enter_front = self._front_key() if self._plain_enter(cmd) else None
            self._enter_front_id = self._front_id() if self._enter_front else None
        if cmd.verb == "scroll" and (cmd.args.get("dy") or 0) * getattr(self, "_scroll_end", 0) > 0:
            # The page is known to be at that end (the same way just did nothing). Live, the model
            # kept writing a negative DY for "down" at the top of a page, told or not: there the
            # only way the page can move is the other one.
            cmd.args["dy"] = -cmd.args["dy"]
            self._log("scroll_flipped", raw=cmd.raw)
        before = self.ring.newest() if cmd.verb in ("click", "double", "scroll") and not self.cfg.dry_run else None
        if before is not None and self.popups is not None:
            try:
                self._popups_before = self.popups()
            except Exception:
                self._popups_before = None
        res = await self.executor.execute(cmd, frame)
        if before is not None and self.choice_at is not None and frame is not None and "x" in cmd.args:
            try:
                self._choice_clicks.append(Mapping.for_frame(frame).to_global(cmd.args["x"], cmd.args["y"]))
            except Exception:
                pass
        if self._popups_before is not None:
            self._popup_click_t = self.clock.now()
        timing.dispatched_t = res.posted_t if res.posted_t is not None else self.clock.now()
        if cmd.verb in MUTATING:
            self._acted = True
        if cmd.verb in MUTATING | {"inspect"}:
            self._turn_kinds.add(cmd.verb)
            for c in self._turn_clicks:
                c[2] = False                      # no longer the turn's last input
            if cmd.verb in ("click", "double") and res.error is None:
                self._turn_clicks.append([cmd.args.get("x"), cmd.args.get("y"), True, True])
        if cmd.verb in MUTATING:
            self._last_dispatch_t = timing.dispatched_t
            if cmd.verb != "wait":
                self._last_click_dead = False
            self._click_probe = (cmd, before) if before is not None else None
            if self.want_fresh is not None:
                try:
                    self.want_fresh(self.clock.now())  # after the input is fully out
                except Exception:
                    pass
        if cmd.verb == "press" and {"return", "enter"} & set(cmd.args.get("keys", [])):
            self._look_first = True
        status = "ok" if res.error is None else f"error: {res.error}"
        if self.cfg.dry_run and res.events:
            status = "ok, simulated"
        if verdict.action == "confirm":
            status += ", would ask user" if self.cfg.dry_run else ""
        self.confirmed.append(f"{cmd.as_written} ({status})")
        self._report(cmd, res.events, verdict, timing)
        if res.error:
            timing.extra["error"] = res.error
            if "another window came to the front" in res.error and self._skip_rest is None:
                self._skip_rest = res.error
                self.feedback.append(f"Stopped in the middle of {cmd.as_written}: {res.error}. Look at the "
                                     "screenshot: part of the text is in the first window.")
            self.feedback.append(f"{cmd.as_written} failed: {res.error}")
        self._finish_timing(timing)

    async def _waitfor(self, cmd: Command, timing: ActionTiming) -> None:
        """Hold the turn until the named window has the keyboard. On timeout the
        rest of the turn is dropped: nothing is typed into the wrong window."""
        from ..winplatform import window_matches

        want, limit = cmd.args["text"], cmd.args["ms"] / 1000
        start = self.clock.now()
        timing.extra["verdict"] = "allow"
        self._expect_change_until = start + limit + 1.0  # this change is the one we asked for
        seen = None
        if self.cfg.dry_run:
            ok = True
        elif self.foreground() is None and not sys.platform == "win32":
            await asyncio.sleep(min(limit, 1.5))  # no focus information on this system
            ok = True
        else:
            ok = False
            while not self.killswitch.stopped and not self.interrupted.is_set():
                seen = self.foreground()
                if window_matches(want, seen):
                    await asyncio.sleep(0.15)  # let it finish taking focus
                    ok = window_matches(want, self.foreground())
                    if ok:
                        break
                if self.clock.now() - start >= limit:
                    break
                await asyncio.sleep(0.05)
        waited = self.clock.now() - start
        timing.dispatched_t = self.clock.now()
        timing.extra["waitfor_ms"] = round(waited * 1000)
        if ok:
            self._look_first = False
            self._expect_change_until = self.clock.now() + 1.0
            self.confirmed.append(f"{cmd.as_written} (in front after {waited:.1f} s)")
            self.print(f"  waitfor {want!r}: in front after {waited:.1f} s")
        else:
            front = f"{seen[0]!r} ({seen[1]})" if seen else "nothing"
            self._skip_rest = f"{want!r} did not come to the front in {waited:.0f} s (in front: {front})"
            self.confirmed.append(f"{cmd.as_written} (failed: not in front)")
            self.feedback.append(f"waitfor failed: {self._skip_rest}. Look at the screenshot and decide again.")
            self.print(f"  waitfor {want!r}: NOT in front after {waited:.1f} s; rest of this turn skipped")
            timing.extra["error"] = "waitfor_timeout"
        self._finish_timing(timing)

    def _focused(self) -> str | None:
        """Plain description of the window in front, for the planner."""
        if self.cfg.dry_run:
            return None
        try:
            w = self.foreground()
        except Exception:
            return None
        if not w:
            return None
        if self.never_look:
            from ..neverlook import is_blocked

            if is_blocked(w[1], self.never_look):
                return f"an app on the user's never-look list [{w[1]}]: you may not see or control it"
        title = " ".join(w[0].split())[:80] or "(no title)"
        return f"{title} [{w[1]}]" if w[1] else title

    def _windows(self) -> list[str]:
        try:
            return list(self.list_windows())
        except Exception:
            return []

    async def _point(self, cmd: Command, timing: ActionTiming, frame: Frame) -> None:
        """Hand one instruction to the pointer lane; gate and run each line it returns."""
        timing.extra["verdict"] = "allow"
        if self.pointer is None:
            timing.dispatched_t = self.clock.now()
            timing.extra["error"] = "no_pointer"
            self.confirmed.append(f"{cmd.raw} (error: no pointer lane)")
            self.feedback.append("point is unavailable here: it needs FREEFALL_POINTER and a client with a target app. "
                                 "Use click/move/scroll lines instead.")
            self._finish_timing(timing)
            return
        sub_index = 0

        async def dispatch(line: str) -> bool:
            nonlocal sub_index
            if self.killswitch.stopped or self.interrupted.is_set():
                return False
            f = self.ring.newest() or frame
            sub = parse_line(line, width=f.width, height=f.height)
            if not isinstance(sub, Command) or sub.verb == "point":
                return False
            sub_index += 1
            now = self.clock.now()
            t = ActionTiming(timing.turn, timing.index, f"{line}  [point {sub_index}]", f.t, now, now, now, now)
            self.print(f"  point -> {line}")
            await self._dispatch(sub, t, f)
            last = self.timings[-1] if self.timings else None
            return last is t and t.extra.get("verdict") != "deny" and not t.extra.get("error")

        instruction = cmd.args["text"]
        self.print(f"point: {instruction!r} -> {self.pointer.name}")
        result = await self.pointer.point(
            instruction,
            frames=self.ring,
            dispatch=dispatch,
            should_stop=lambda: self.killswitch.stopped or self.interrupted.is_set(),
            stop_after_press=self.cfg.dry_run,
        )
        timing.dispatched_t = self.clock.now()
        summary = result.summary()
        self.print(f"  {summary}")
        self.confirmed.append(f"{cmd.raw} ({summary})")
        if result.status not in ("done", "pressed"):
            self.feedback.append(f"{cmd.raw} ended: {result.status} {result.detail}".strip())
        if result.status in ("error", "stopped"):
            timing.extra["error"] = f"point_{result.status}"
        self._log("point", instruction=instruction, status=result.status, detail=result.detail, steps=result.steps,
                  step_ms=[round(v, 1) for v in result.step_ms], inference_ms=[round(v, 1) for v in result.inference_ms],
                  setup_ms=round(result.setup_ms, 1), first_press_ms=result.first_press_ms, lines=result.lines)
        self.last_point = result
        self._finish_timing(timing)

    def _report(self, cmd: Command, events: list[OSEvent], verdict: Verdict, timing: ActionTiming) -> None:
        gate = verdict.action
        if verdict.risk is not None:
            gate += f" risk={verdict.risk:.2f} ({verdict.backend}, {verdict.decision_ms:.0f} ms)"
        if verdict.action == "confirm":
            gate += f" [{verdict.reason}]"
        evs = " ".join(e.describe() for e in events if e.kind != "sleep")
        if self.cfg.show_events and evs:
            prefix = "would post" if self.cfg.dry_run else "posted"
            self.print(f"  {prefix}: {evs}")
        self.print(f"  gate: {gate} | {timing.format()}")

    def _finish_timing(self, timing: ActionTiming) -> None:
        self.timings.append(timing)

    def _task_cmd(self, cmd: Command) -> None:
        op = cmd.args["op"]
        if op == "add":
            t = self.tasks.add(cmd.args["text"])
            self.feedback.append(f"task #{t.id} added ({t.status})")
        elif op == "activate":
            ok = self.tasks.activate(cmd.args["id"])
            self.feedback.append(f"task #{cmd.args['id']} {'activated' if ok else 'not found'}")
        elif op == "done":
            ok = self.tasks.done(cmd.args["id"])
            self.feedback.append(f"task #{cmd.args['id']} {'done' if ok else 'not found'}")

    def _inspect(self, cmd: Command, frame: Frame) -> None:
        """Crop the region from the newest frame for the next turn, plus AX info."""
        from io import BytesIO

        from PIL import Image

        a = cmd.args
        try:
            img = Image.open(BytesIO(frame.jpeg))
            box = (max(0, a["x"]), max(0, a["y"]), min(frame.width, a["x"] + a["w"]), min(frame.height, a["y"] + a["h"]))
            crop = img.crop(box)
            scale = min(4.0, 640 / max(crop.width, crop.height, 1))
            if scale > 1:
                crop = crop.resize((int(crop.width * scale), int(crop.height * scale)))
            buf = BytesIO()
            crop.convert("RGB").save(buf, "JPEG", quality=80)
            self.extra_images.append(
                Frame(jpeg=buf.getvalue(), width=crop.width, height=crop.height, t=frame.t, label=f"inspect {box}")
            )
            shown = cmd.as_written if self.space == NORM1000 else f"inspect {box}"   # grid runs: grid numbers only
            self.feedback.append(f"{shown}: zoomed image attached (second image)")
        except Exception as exc:
            self.feedback.append(f"inspect failed: {exc}")
        if self.ax_chain and frame.display is not None:
            gx, gy = Mapping.for_frame(frame).to_global(a["x"] + a["w"] / 2, a["y"] + a["h"] / 2)
            try:
                chain = self.ax_chain(gx, gy)
            except Exception:
                chain = []
            if chain:
                self.feedback.append("AX at inspect center: " + " < ".join(e.label() for e in chain[:3]))

    # -------------------------------------------------------------- app watch
    async def _watch_app_response(self, timing: ActionTiming) -> None:
        if timing.dispatched_t is None:
            return
        f = await self.ring.wait_change_after(timing.dispatched_t, self.cfg.app_response_timeout_s)
        if f is not None:
            timing.app_response_t = f.t
            timing.extra["app_frame_seq"] = f.seq

    # ------------------------------------------------------------------- turn
    async def _turn(self, turn: int) -> tuple[int, bool]:
        """Run one planner turn. Returns (#commands, stopped_early)."""
        frames = self.ring.latest(self.cfg.frames_per_turn)
        frame = frames[-1]
        self._remember_front(frame)
        request_t = self.clock.now()
        obs_t = max(frame.t, frame.meta.get("verified_t", frame.t))
        # feedback clock: this request includes the frames that showed earlier effects
        for t in self.timings:
            if t.app_response_t is not None and t.feedback_t is None and t.extra.get("app_frame_seq", 1 << 30) <= frame.seq:
                t.feedback_t = request_t
        cursor_px = self._cursor_px(frame)
        hints = list(self.hints)
        if self.marked and frame.display is not None:
            from ..commands import NORM1000
            from ..mark import describe

            d = frame.display
            box = (max(self.marked[0], d.x), max(self.marked[1], d.y),      # the part that is on this screen
                   min(self.marked[2], d.x + d.width_pt - 1), min(self.marked[3], d.y + d.height_pt - 1))
            line = describe(box, Mapping.for_frame(frame).to_shot, frame.width, frame.height,
                            grid=self.space == NORM1000) if box[2] > box[0] and box[3] > box[1] else None
            if line:
                hints.append(line)
        if self.standing:
            hints.append("Standing instructions the user saved in Ctrl+Alt+Speak's own settings (they can "
                         "see and clear them in Settings; follow them in every task unless the task itself "
                         f"says otherwise): {self.standing}")
        self._skip_rest = None
        self._popups_before = None
        self._front_is_new = False
        self._look_first = False
        self._rotate_clicks(hints_out=hints)
        self._turn_front_id = None if self.cfg.dry_run else self._front_id()   # in front when planned
        a = self.tasks.active()
        context = build_context(
            task=self.task,
            frame=frame,
            turn=turn,
            max_turns=self.cfg.max_turns,
            held=self.executor.held.describe(),
            confirmed=self.confirmed,
            feedback=self.feedback,
            tasks_summary=self.tasks.summary(),
            notes=self.tasks.notes(a.id if a else None),
            transcript=self.transcript,
            cursor_px=cursor_px,
            hints=hints,
            dry_run=self.cfg.dry_run,
            space=self.space,
            focused=self._focused(),
            windows=None if self.cfg.dry_run else self._windows(),
        )
        # Lines left out of a stopped turn are shown once. Live, after a drop-down stop the
        # model saw "... (skipped: not run)" for 5+ turns and kept re-sending those lines.
        self.confirmed = [c for c in self.confirmed if not c.endswith("(skipped: not run)")]
        if self._open_list is not None and frames:
            from .listruler import list_closeup

            try:
                got = list_closeup(frames[-1], self._open_list, self.space)
            except Exception:
                got = None
            if got:
                self.extra_images.append(got[0])
                context += "\n" + got[1]
        self._open_list = None
        if self._zoom_at is not None and frames:
            from .listruler import spot_closeup

            try:
                got = spot_closeup(frames[-1], *self._zoom_at, self.space)
            except Exception:
                got = None
            if got:
                self.extra_images.append(got[0])
                context += "\n" + got[1]
        self._zoom_at = None
        context += self._choices_now()
        marked = self._number_controls(frames[-1]) if frames else None
        if marked is not None:
            context += marked[1]
        if self._commit_waiting:
            # Live: after a held Submit the model fixed the field, then never pressed Submit again
            # (10 turns of other clicks). The hold note was shown once only.
            context += (f'\n"{self._commit_waiting}" is still to be pressed: it was held back because the form did not '
                        f"match the task yet. Fix what does not match; as soon as every field matches the task, press "
                        f'"{self._commit_waiting}".')
        self.feedback = []
        if self.keep_frame is not None and frames:
            self.keep_frame(frames[-1], turn)   # practice runs: our own windows only, for replay
        images = list(frames) + self.extra_images
        if marked is not None:
            images[len(frames) - 1] = marked[0]         # the planner's copy only: checks keep the clean frame
        if self.square:
            images = [square_picture(f) for f in images]   # Qwen: pixels and its 0-1000 grid agree
        self.extra_images = []
        messages = [Message("system", system_prompt(self.space, pointer=self.pointer is not None,
                                                    practice=bool(getattr(self.gate, "window_titles", ())))),
                    Message("user", context)]
        self.print(
            f"turn {turn}: frame #{frame.seq} age {1000 * (request_t - obs_t):.0f} ms, "
            f"{frame.width}x{frame.height}, {len(frame.jpeg) // 1024} KB -> {self.provider.name}"
        )
        self._log("turn", turn=turn, frame_seq=frame.seq, frame_t=frame.t, request_t=request_t, context=context)

        parser = LineParser(width=frame.width, height=frame.height, space=self.space, numbers=dict(self._numbers))
        queue: asyncio.Queue = asyncio.Queue()
        n_cmds = 0
        watchers: list[asyncio.Task] = []

        async def dispatcher() -> None:
            while True:
                item = await queue.get()
                if item is None:
                    return
                cmd, timing, assessment = item
                if self._hold is not None:
                    await self._hold.wait()  # an overlapped step_done may still end the task
                await self._dispatch(cmd, timing, frame, assessment)
                if cmd.verb in MUTATING and timing.extra.get("verdict") not in ("deny", "skipped"):
                    # only something that really went out can have finished the task
                    self._turn_mutated = True
                    self._worked_in()
                    if cmd.verb == "type":
                        self._wrote.append(str(cmd.args.get("text", "")))
                    elif cmd.verb == "press" and list(cmd.args.get("keys", []))[-2:] == ["control", "v"]:
                        self._wrote.append("<paste>")
                if not self.cfg.dry_run and cmd.verb in MUTATING:
                    w = asyncio.create_task(self._watch_app_response(timing))
                    watchers.append(w)
                    self._watchers.append(w)

        assessments = []
        disp_task = asyncio.create_task(dispatcher())
        replan_task = None
        if self.cfg.replan_check if self.cfg.replan_check is not None else not self.cfg.dry_run:
            replan_task = asyncio.create_task(self._replan_watch(request_t))
        stream = self.provider.stream(messages, images=images, max_tokens=self.cfg.max_tokens)
        line_start: float | None = None
        stopped = False
        text_parts: list[str] = []
        timing_obj = None

        def handle(parsed: list, now: float, ls: float | None) -> None:
            nonlocal n_cmds
            pt = getattr(self.provider, "timing", None)
            headers_t = _mono_to_session(self.clock, getattr(pt, "headers_at", None))
            for p in parsed:
                if isinstance(p, Rejected):
                    self.print(f"rejected: {p.raw!r} ({p.reason})")
                    self.feedback.append(f"rejected {p.raw!r}: {p.reason}")
                    self._log("rejected", raw=p.raw, reason=p.reason)
                    if not self.cfg.dry_run and self._skip_rest is None:
                        # A plan with an unreadable step is not safe to finish blind.
                        self._skip_rest = "a line this turn could not be read"
                        self.feedback.append("Because of that line, the commands of that turn that had not run "
                                             "yet were skipped. Look at the screenshot and send clean lines.")
                    continue
                n_cmds += 1
                if n_cmds > MAX_TURN_COMMANDS and self._skip_rest is None:
                    self._skip_rest = f"more than {MAX_TURN_COMMANDS} commands in one turn"
                    self.feedback.append(f"Stopped after {MAX_TURN_COMMANDS} commands: send fewer per turn.")
                t = ActionTiming(
                    turn=turn,
                    index=n_cmds,
                    command=p.raw,
                    frame_t=obs_t,
                    request_t=request_t,
                    headers_t=headers_t,
                    line_start_t=ls if ls is not None else now,
                    line_done_t=now,
                )
                self.print(f"cmd {turn}.{n_cmds}  {p.raw}")
                context = f"Task: {self.task}\nRecent: {'; '.join(self.confirmed[-4:])}"
                assessment = asyncio.create_task(self.gate.assess(p, frame, context))
                assessments.append(assessment)
                queue.put_nowait((p, t, assessment))

        try:
            async for chunk in stream:
                now = self.clock.now()
                text_parts.append(chunk)
                if self.killswitch.stopped or self.interrupted.is_set():
                    stopped = True
                    break
                if line_start is None and chunk.strip():
                    line_start = now
                if "\n" in chunk:
                    parsed = parser.feed(chunk)
                    handle(parsed, now, line_start)
                    line_start = now if parser.buffer.strip() else None
                else:
                    parser.feed(chunk)
            else:
                handle(parser.flush(), self.clock.now(), line_start)
            queue.put_nowait(None)
            await disp_task
        except (asyncio.CancelledError, Exception) as exc:
            if isinstance(exc, Exception):
                self.print(f"provider error: {type(exc).__name__}: {str(exc)[:300]}")
                self._log("provider_error", error=str(exc)[:500])
            children = [disp_task, *assessments, *watchers]
            for child in children:
                child.cancel()
            await asyncio.gather(*children, return_exceptions=True)
            stopped = True  # close the model stream below
            raise
        finally:
            if replan_task:
                replan_task.cancel()
            aclose = getattr(stream, "aclose", None)
            if stopped and aclose:
                try:
                    await aclose()
                except Exception:
                    pass
        pt = getattr(self.provider, "timing", None)
        ttft = None
        if pt is not None and pt.first_token_at is not None:
            ttft = (pt.first_token_at - pt.request_start) * 1000
        self._log(
            "turn_done",
            turn=turn,
            commands=n_cmds,
            text="".join(text_parts),
            prose=parser.prose[-5:],
            ttft_ms=ttft,
            input_tokens=getattr(pt, "input_tokens", None),
            output_tokens=getattr(pt, "output_tokens", None),
        )
        if n_cmds == 0:
            self.feedback.append("Your last reply had no valid command lines. Reply with commands only.")
            if parser.prose:
                self.print(f"model prose (ignored): {parser.prose[-1][:160]!r}")
        # App-response watchers keep running into the next turn: they only
        # fill in clocks, and the loop waits for the screen to react itself.
        return n_cmds, stopped

    async def _replan_watch(self, request_t: float) -> None:
        """Mid-stream stale-plan detection: an unexpected screen change (not
        right after our own action) triggers a `needs_replan` question."""
        checked_seq = 0
        base = self.ring.newest()  # what the planner was shown
        while True:
            await asyncio.sleep(0.1)
            f = self.ring.newest()
            if f is None or not f.changed or f.t <= request_t or f.seq <= checked_seq:
                continue
            if self._last_dispatch_t is not None and f.t - self._last_dispatch_t < 1.0:
                continue
            if f.t <= self._expect_change_until:
                continue
            checked_seq = f.seq
            if self._small_change(f, base):
                continue  # a caret, a counter, the pointer: not a stale plan
            plan = "; ".join(self.confirmed[-6:]) or self.task
            answers = await self._decide([dq.needs_replan()], text=f"Task: {self.task}\nPlan so far: {plan}", images=[f])
            if answers and (answers[0].probability or 0) >= 0.6:
                self.print(f"needs_replan p={answers[0].probability:.2f}: stopping this turn")
                self.feedback.append("The screen changed unexpectedly; re-plan from the new screenshot.")
                self.interrupt("needs_replan")
                return

    def _small_change(self, f: Frame, base: Frame | None = None) -> bool:
        """True when the client says only a small region changed ([] = none).

        Never small when, compared with `base`, a window appeared or closed
        (the client's window count) or the captured area changed size: a
        dialog or sheet matters however few pixels it covers."""
        if base is not None and (
            f.meta.get("windows") != base.meta.get("windows") or (f.width, f.height) != (base.width, base.height)
        ):
            return False
        rect = f.meta.get("changed_rect")
        if not isinstance(rect, list):
            return False
        if not rect:
            return True
        if len(rect) != 4:
            return False
        return rect[2] * rect[3] < self.cfg.replan_min_area * f.width * f.height

    async def _settle(self) -> None:
        """Wait (bounded) until the screen shows a reaction to our last action."""
        if not self.cfg.dry_run and self._last_dispatch_t is not None:
            first = await self.ring.wait_change_after(self._last_dispatch_t, self.cfg.app_response_timeout_s)
            # The first changed frame can show a line half typed or a window half drawn; the
            # done check then said "not done" about text that was there a moment later.
            if first is None and self._turn_clicks and self._turn_clicks[-1][2]:
                self._turn_clicks[-1][3] = False        # the screen did not react to it
            if first is None:
                # No change was reported. Still never judge a frame from before the input: a
                # real grab took ~1 s and landed just after the wait had given up.
                loop = asyncio.get_running_loop()
                end = loop.time() + min(1.0, self.cfg.app_response_timeout_s)
                while loop.time() < end:
                    newest = self.ring.newest()
                    if newest is not None and newest.t > self._last_dispatch_t:
                        break
                    await asyncio.sleep(0.03)
            self._note_dead_click()
            quiet, limit = self.cfg.settle_quiet_s, self.cfg.settle_max_s
            if first is not None and quiet > 0 and limit > 0:
                loop = asyncio.get_running_loop()
                end = loop.time() + limit
                seen, still_since = self.ring.pushes_changed(), loop.time()
                while loop.time() < end and loop.time() - still_since < quiet:
                    await asyncio.sleep(0.03)
                    now_seen = self.ring.pushes_changed()
                    if now_seen != seen:
                        seen, still_since = now_seen, loop.time()

    async def _settle_after_enter(self, cap: float = 1.6) -> None:
        """Before a click that follows Enter in the same window: wait for a picture taken at least
        enter_click_after_s after the Enter. Probed live at ~23 pictures a second: the first reaction
        came within 0.065 s and nothing changed later than 0.7 s. The full settle waited 3.5-4 s
        here, because a selection moving one cell is too small for the change gate."""
        if self.cfg.dry_run or self._last_dispatch_t is None:
            return
        want = self._last_dispatch_t + self.cfg.enter_click_after_s
        loop = asyncio.get_running_loop()
        end = loop.time() + cap
        if self.want_fresh is not None:
            try:
                self.want_fresh(want)
            except Exception:
                pass
        while loop.time() < end:
            newest = self.ring.newest()
            if newest is not None and newest.t >= want:
                return
            await asyncio.sleep(0.03)

    def _setting(self, cmd: Command) -> None:
        """Change the assistant's own settings; the outcome goes back to the planner."""
        from .. import prefs

        if self.cfg.dry_run:
            ok, said = True, "(dry run: not saved)"
        else:
            ok, said = prefs.change(cmd.args["key"], cmd.args["value"])
        self.print(f"setting {cmd.args['key']}: {said}")
        self._log("setting", key=cmd.args["key"], value=cmd.args["value"], saved=ok, said=said)
        self.confirmed.append(f"{cmd.as_written} ({'saved' if ok else 'not saved'}: {said})")

    SHOW_RADIUS = 34     # design pixels round the shown point

    def _show(self, cmd: Command, frame: Frame | None) -> None:
        """Ring a place for the user (show-me mode). Nothing is clicked or typed."""
        if frame is None:
            return
        from ..act.mapping import Mapping

        gx, gy = Mapping.for_frame(frame).to_global(cmd.args["x"], cmd.args["y"])
        scale = getattr(frame.display, "scale", 1.0) or 1.0
        r = self.SHOW_RADIUS * (scale if sys.platform == "win32" else 1.0)
        box = [round(gx - r), round(gy - r), round(gx + r), round(gy + r)]
        fit, ms = None, 0.0
        if sys.platform == "win32" and not self.cfg.dry_run:
            from .. import uia

            fit, ms = uia.element_box(gx, gy)          # the control's own box, if found in time
        if fit:
            gap = 7 * (scale if sys.platform == "win32" else 1.0)
            box = [round(fit[0] - gap), round(fit[1] - gap), round(fit[2] + gap), round(fit[3] + gap)]
        label = cmd.args.get("label", "")
        self.print(f'show: "{label}" at {round(gx)},{round(gy)}' + (" (fitted)" if fit else ""))
        self._log("shown", box=box, label=label, fitted=bool(fit), lookup_ms=round(ms, 1))
        ptr = getattr(self.executor, "pointer", None)
        if ptr is not None and not self.cfg.dry_run:
            try:
                ptr.show(gx, gy, r, label, box=fit)
            except Exception:
                pass

    async def _recheck_stale(self, cmd: Command, frame: Frame | None, first: Verdict, timing) -> Verdict:
        """A click that comes after another input of the same turn is judged a second time,
        on a picture taken after that input; a confirm in either reading wins. On a real PC
        a mail was sent with no question: the turn first clicked the mail window to the
        front, and its Send was judged on the old picture, where another app was."""
        last = self._last_dispatch_t
        if frame is None or self.cfg.dry_run or last is None or last <= frame.t:
            return first
        t0 = time.perf_counter()
        try:
            # Not the first picture after the input: the screen's first reaction came 32 ms
            # (median) to 64 ms after it on a real PC, so a picture 1-40 ms late can still show
            # the window that was there before a click raised another.
            fresh = await self.ring.wait_for(lambda f: f.t >= last + 0.15, timeout=0.8)
        except Exception:
            fresh = None
        timing.extra["changed_under"] = (None if fresh is None else
                                         region_changed(frame, fresh, cmd.args["x"], cmd.args["y"]))
        if (fresh is not None and timing.extra["changed_under"] is False
                and spot_unchanged(frame, fresh, cmd.args.get("x"), cmd.args.get("y"))
                and self._same_front_as_planned()
                and not self._commit_label_now(cmd, fresh)):
            # The spot looks as it did when the first reading approved it, the same window is in
            # front, and the control there is not named Send, Delete, Pay...: filling cells after
            # Enter, a second model reading cost 0.9-2 s per click and found nothing new.
            timing.extra["rechecked"] = "skipped: spot unchanged"
            return first
        context = f"Task: {self.task}\nRecent: {'; '.join(self.confirmed[-4:])}"
        again = await self.gate.assess(cmd, fresh or frame, context)
        timing.extra["second"] = _reading_log(again)
        timing.extra["second_ms"] = round((time.perf_counter() - t0) * 1000, 1)
        timing.extra["rechecked"] = again.action
        return again if again.action != "allow" else first

    def _same_front_as_planned(self) -> bool:
        planned = getattr(self, "_turn_front_id", None)
        return planned is not None and self._front_id() == planned

    def _commit_label_now(self, cmd: Command, frame: Frame) -> bool:
        """The control under the click is named like a committing button, looked up now (the
        lookup made when the line was read ran before the turn's earlier commands). Unsure: True."""
        label_at = getattr(self.gate, "label_at", None)
        if label_at is None:                      # no name lookup here (not Windows, or a dry run)
            look = getattr(self.gate, "commit_label", None)
            return bool(look(cmd, frame)) if look is not None else False
        try:
            label = label_at(cmd, frame) or ""
        except Exception:
            return True                           # a failed or slow lookup is not "no Send here"
        from ..safety.gate import COMMIT

        return len(label) <= 40 and bool(COMMIT.search(label))   # as SafetyGate.commit_label reads it

    def _committed_note(self) -> str:
        if not self._committed:
            # Live runs said done on mails that were written but never sent (6 of 28 runs).
            return ("\nFact from the computer itself (trust it): no Send, Submit, Delete or similar button "
                    "has been pressed in this task so far. If the task needs something sent, submitted, "
                    "paid or deleted, that has not happened yet (unless a keyboard shortcut did it), "
                    "however complete the form looks.")
        names = ", ".join(f'"{n}"' for n in self._committed[-6:])
        return (f"\nFact from the computer itself (trust it): with the user's yes, these buttons were really "
                f"pressed in this task: {names}. A form that is empty again, or an item that is gone, is what "
                "success looks like after such a button.")

    def _rotate_clicks(self, hints_out: list[str]) -> None:
        """At a turn's start: last turn's clicks become "previous"; count turns of clicking only."""
        kinds, self._turn_kinds = self._turn_kinds, set()
        self._prev_clicks, self._turn_clicks = self._turn_clicks, []
        if kinds and kinds <= {"click", "double", "move"} and not any(c[3] for c in self._prev_clicks):
            # Only turns where no click made the screen react: a form filled by clicking day
            # buttons and cells is normal (464 click-only turns in 3,298 saved ones).
            self._click_only_turns += 1
        elif kinds:
            self._click_only_turns = 0
        if self._click_only_turns >= 3:
            # A real run clicked around an open mail 19 times, never typed, never scrolled, and ran
            # out of turns: what it needed was squeezed out of view.
            hints_out.append(
                f"Your clicks changed nothing on screen for {self._click_only_turns} turns in a row. What you need is probably out of view or too small: scroll that part of the window, "
                "or inspect X Y W H to see it closer, before clicking again.")

    def _repeats_button(self, cmd: Command, frame) -> bool:
        """This click presses again the button that ended the last turn, with no typing in between.
        Held back once per spot. A button named like Next, a tab or a field is never held."""
        if not self._prev_clicks or self._turn_kinds - {"move"}:
            return False
        x, y = cmd.args.get("x"), cmd.args.get("y")
        if x is None or y is None:
            return False
        # Only a press the app reacted to: on 3,298 saved turns, holding after a dead first press
        # was wrong 129 times in 145 (it was a retry); after a press that worked, never.
        last = [c for c in self._prev_clicks if c[2] and c[3]]
        if not any(abs(c[0] - x) <= NEAR and abs(c[1] - y) <= NEAR for c in last):
            return False
        spot = (round(x / NEAR), round(y / NEAR))
        if spot in self._repeat_held:
            return False
        label = ""
        label_at = getattr(self.gate, "label_at", None)
        if label_at is not None and frame is not None:
            try:
                label = (label_at(cmd, frame) or "").strip()
            except Exception:
                label = ""
        if label and not ACTS.search(label):
            return False
        if not label and not any(abs(c[0] - x) <= SAME_SPOT and abs(c[1] - y) <= SAME_SPOT for c in last):
            return False      # no name to go by: only the very same spot counts as the same button
        self._repeat_held.add(spot)
        return True

    def _note_dead_click(self) -> None:
        """Tell the planner when a click changed nothing at all. A real run clicked beside
        the Send button, saw no "Sent", and said done four times. Only an exactly unchanged
        picture counts (a caret or a focus ring is a change), so this stays quiet when unsure."""
        probe, self._click_probe = self._click_probe, None
        if probe is None:
            return
        cmd, before = probe
        newest = self.ring.newest()
        if newest is None or newest is before or newest.t <= (self._last_dispatch_t or 0):
            return
        if cmd.verb == "scroll" and (cmd.args.get("dy") or 0):
            moved = not self._nothing_changed(before.jpeg, newest.jpeg)
            # -1: at the top (up did nothing), +1: at the bottom; a scroll that moved the page clears it
            self._scroll_end = 0 if moved else (1 if cmd.args["dy"] > 0 else -1)
        if cmd.verb == "scroll":
            # Live on a real page: "scroll 640 360 0 -500" (up) 12 turns in a row with the page already
            # at its top; nothing told the model the page had not moved.
            if self._nothing_changed(before.jpeg, newest.jpeg):
                dy = cmd.args.get("dy") or 0
                way, other = ("up", "down: a positive DY") if dy < 0 else ("down", "up: a negative DY")
                self._dead_scrolls = getattr(self, "_dead_scrolls", 0) + 1
                self.feedback.append(
                    f"Your last scroll ({cmd.as_written}) did not move the page: it is already as far {way} as it "
                    f"goes, or the pointer was not over the part that scrolls. To see what is further {('down' if dy < 0 else 'up')} "
                    f"the page, scroll {other}, or simply write: scroll {'down' if dy < 0 else 'up'}. "
                    "Do not send the same scroll again.")
                self._log("dead_scroll", raw=cmd.raw)
            return
        if self._nothing_changed(before.jpeg, newest.jpeg, cmd.args.get("x"), cmd.args.get("y")):
            self.feedback.append(
                f"Your last click ({cmd.as_written}) changed nothing on screen: it probably missed. Find the "
                "exact button or field in the new screenshot and click its centre; do not say done.")
            self._log("dead_click", raw=cmd.raw)
            self._last_click_dead = True
            x, y = cmd.args.get("x"), cmd.args.get("y")
            if isinstance(x, (int, float)) and isinstance(y, (int, float)):
                spot = next((s for s in self._dead_spots if abs(s[0] - x) <= DEAD_NEAR and abs(s[1] - y) <= DEAD_NEAR), None)
                if spot is None:
                    self._dead_spots.append([x, y, 1])
                else:
                    spot[2] += 1
                self._zoom_at = (x, y)
            if self._turn_clicks and self._turn_clicks[-1][2]:
                self._turn_clicks[-1][3] = False

    @staticmethod
    def _nothing_changed(before: bytes, after: bytes, x=None, y=None) -> bool:
        """True when two pictures differ by nothing, or only by a blinking text cursor
        somewhere else. Measured on a real PC: with a cursor blinking in a text field,
        two grabs of an untouched screen matched byte for byte only about half the time.
        A thin change on the click's own row is the click landing in a field: that counts."""
        if before == after:
            return True
        try:
            import io

            from PIL import Image, ImageChops

            a = Image.open(io.BytesIO(before)).convert("L")
            b = Image.open(io.BytesIO(after)).convert("L")
            if a.size != b.size:
                return False
            box = ImageChops.difference(a, b).point(lambda v: 255 if v > 40 else 0).getbbox()
        except Exception:
            return False
        if box is None:
            return True
        left, top, right, bottom = box
        if right - left > 6 or bottom - top > 48:
            return False                       # more than a text cursor changed
        return not (isinstance(y, (int, float)) and top - 4 <= y <= bottom + 4)

    def _number_controls(self, frame: Frame):
        """(screenshot with number badges, context text) for this turn, or None.

        Live, most failed form and mail runs were a click one option or one row off, read from a
        shrunk screenshot. A number names the control itself."""
        self._numbers = {}
        if self.controls is None or self.cfg.dry_run:
            return None
        try:
            from ..controls import describe, draw, front_bounds, number

            numbered = number(self.controls(), frame)
            if not numbered:
                return None
            self._numbers = {c.n: c.at for c in numbered}
            self._number_names = {c.n: c.name for c in numbered if c.name}   # for the bar: "Clicking Send"
            self._log("numbered", count=len(numbered))
            return draw(frame, numbered, front_bounds(frame)), describe(numbered)
        except Exception as exc:
            self._numbers = {}
            self.print(f"numbered controls failed: {type(exc).__name__}: {str(exc)[:120]}")
            return None

    def _choices_now(self) -> str:
        """What the radio buttons and check boxes clicked last turn show now, read from the app."""
        clicks, self._choice_clicks = self._choice_clicks, []
        if self.choice_at is None or not clicks:
            return ""
        seen: dict[str, str] = {}
        for gx, gy in clicks:
            try:
                got = self.choice_at(gx, gy)
            except Exception:
                got = None
            if got:
                kind, name, on = got
                state = ("chosen" if on else "not chosen") if kind == "radio" else ("ticked" if on else "not ticked")
                seen[name or kind] = f'"{name}" {kind == "radio" and "option" or "check box"} is {state}'
        if not seen:
            return ""
        self._log("choices", seen=list(seen.values()))
        return ("\nRead from the app after your clicks: " + "; ".join(seen.values()) +
                ". Clicking a check box again flips it back.")

    async def _list_opened(self, cmd: Command) -> None:
        """After a click opened a drop-down list, the rest of the turn waits for the next picture.

        Live, in 19 of 44 turns the model clicked the form's City drop-down and then, in the same
        reply, typed the city into it (nothing lands: it is read-only) or clicked elsewhere, which
        only closed the list. A prompt rule saying so was not followed."""
        before, self._popups_before = self._popups_before, None
        if before is None or self.popups is None:
            return
        wait = self._popup_click_t + 0.15 - self.clock.now()
        if wait > 0:
            await asyncio.sleep(wait)                       # the list posts within ~0.1 s of the click
        try:
            new = self.popups() - before
        except Exception:
            return
        if new and self.popup_rect is not None:
            try:
                self._open_list = self.popup_rect(max(new))
            except Exception:
                self._open_list = None
        if new:
            self._skip_rest = "that click opened a drop-down list"
            self.feedback.append(
                f"Stopped before {cmd.as_written}: {self._skip_rest}. Nothing can be typed into it. Find the option "
                "you want in the list in this screenshot and click it.")

    def _front_id(self) -> int | None:
        """Which window is in front, exactly. Title and program are not enough: on a real PC a
        second window with the same title took the front and looked identical. Without a
        handle (no `front_id`) nothing counts as "the same window"."""
        if self.front_id is None:
            return None
        try:
            return self.front_id() or None
        except Exception:
            return None

    def _front_key(self) -> str | None:
        try:
            front = self.foreground()
        except Exception:
            return None
        return "|".join(str(x) for x in front) if front else None

    def _remember_front(self, frame: Frame) -> None:
        if self.cfg.dry_run:
            return
        key = self._front_key()
        if key:
            self._seen_fronts[key] = frame

    def _worked_in(self, key: str | None = None) -> None:
        """Remember the window in front as one the agent worked in (sent input to, or noted in)."""
        if self.cfg.dry_run or self.closeups is None:
            return
        key = key or self._front_key()
        hwnd = self._front_id()
        if key and hwnd:
            self._worked_ids[key] = hwnd

    def _self_check(self) -> str:
        return SELF_CHECK_REPLACE if REPLACES.search(getattr(self, "task", None) or "") else SELF_CHECK

    def _writes_values(self) -> bool:
        """Whether this run wrote values that must be exactly right: it typed text with digits in
        it, pasted, or typed after working in more than one window (text read from another one).
        Only then does the final check read close-ups value by value: offline, asking that of every
        task also refused correct note renames, deletes and show-me runs."""
        if REPLACES.search(getattr(self, "task", None) or "") and len(self._worked_ids) <= 1:
            # A rename or replace in one window: offline, close-ups still made the judge refuse a
            # correct rename ("report-draft.txt is not visible") even when told not to look for it.
            return False
        if any(t == "<paste>" or any(ch.isdigit() for ch in t) for t in self._wrote):
            return True
        # Words the user dictated, typed as they were asked ("a note titled Shopping"): a live film
        # run clicked beside the title box, typed there, and the early check passed it on one
        # shrunk picture.
        task = (getattr(self, "task", None) or "").casefold()
        if any(len(t.strip()) >= 3 and t.strip().casefold() in task for t in self._wrote if t != "<paste>"):
            return True
        return bool(self._wrote) and len(self._worked_ids) > 1

    def _closeup_pictures(self) -> list[Frame]:
        """Full-resolution close-ups of the windows the agent worked in, newest last, at most 3.

        The screen picture is shrunk to about 1280 px wide: offline, the done check passed
        "4555" typed for "4550" from it (p=1.00) and caught it from close-ups (p=0.00), with no
        wrong "not done" on 26 good end screens."""
        if self.closeups is None or not self._worked_ids:
            return []
        ids = list(dict.fromkeys(self._worked_ids.values()))[-3:]
        try:
            return list(self.closeups(ids))[:3]
        except Exception as exc:
            self.print(f"close-ups failed: {type(exc).__name__}: {str(exc)[:120]}")
            return []

    async def _steady_closeups(self, tries: int = 6, gap_s: float = 0.35) -> list[Frame]:
        """Close-ups once the windows stop changing.

        Live, the overlapped early check took its close-up while the typing was still landing
        (B1 filled, B2..B4 empty), rightly said "not done", and the planner typed the values
        again: B1 ended as '48004800' after 20 turns."""
        close = self._closeup_pictures()
        for _ in range(tries if close else 0):
            await asyncio.sleep(gap_s)
            again = self._closeup_pictures()
            if [f.jpeg for f in again] == [f.jpeg for f in close]:
                return again
            close = again
        return close

    def _judge_pictures(self, frame: Frame) -> tuple[list[Frame], str]:
        """Pictures for the done check: the screen now, and, when the task went through
        another window, the newest picture of that one.

        On a real PC "read a code in one window, type it in another" was typed right and
        then judged "not done" three times in a row: the judge saw only the window with the
        typed code, not the one it came from. It passed once both happened to be visible.
        """
        self._remember_front(frame)
        now = self._front_key()
        # Only a window the agent took a note in: that is where it read something. A window
        # the task merely names or passes through (real runs: one it was told to leave
        # alone) made the judge say "not done" about text that was there.
        others = [f for k, f in self._seen_fronts.items()
                  if k != now and f is not frame and f.t < frame.t and k in self._noted_fronts]
        if now is None or not others:
            return [frame], ""
        other = max(others, key=lambda f: f.t)
        return [other, frame], ("\nPictures: the first is from earlier in this task, when another window was "
                                "in front (it shows what was there to read). The last is the screen now: "
                                "judge whether the task is complete by the screen now.")

    def _say_what_goes_out(self, v: Verdict) -> Verdict:
        """"Press Send?" also says what this task wrote, so a yes is a yes to those words.

        Live, twice, the question was asked over an empty message and got a yes: it said nothing
        about what would go out. Only what the agent itself typed in this task is quoted (the
        computer knows that for a fact); the recipient is not read here."""
        if v.action != "confirm" or not v.question or not SENDS.search(v.label or ""):
            return v
        wrote = [t for t in self._wrote if t != "<paste>" and t.strip()]
        if wrote:
            text = " ".join(max(wrote, key=len).split())
            text = text if len(text) <= 70 else text[:69].rstrip() + "…"
            extra = f" It says: “{text}”"
        elif "<paste>" in self._wrote:
            extra = " It has the text that was pasted."
        else:
            extra = " Nothing was typed in this task."
        import dataclasses

        return dataclasses.replace(v, question=v.question + extra)

    async def _fields_before_commit(self, cmd: Command, v: Verdict) -> Verdict:
        """Before Send/Submit/Save is put to the user: is what the task asked to fill in there?

        Live, 3 of 4 form runs pressed Submit with a field still empty (a drop-down never picked,
        a name typed into the wrong box). The user was asked "Press Submit?" and said yes; only
        the done check afterwards saw the empty field, when the form had already gone.
        Asked at most twice per button, so a wrong "not yet" cannot hold the task forever:
        after that the user decides, as before."""
        if (not self._wrote and SENDS.search(v.label or "") and WRITES.search(self.task or "")
                and not self._fields_held.get("nothing typed")):
            # Live, twice: the model clicked Send under an empty New message box without opening a
            # reply or typing a word. The user was asked "Press Send?", said yes, and an empty mail
            # went out. No model is asked here: the computer knows nothing was typed in this task.
            # Held once only ("send the draft" is a real request): the second press goes to the user.
            self._fields_held["nothing typed"] = 1
            self._commit_waiting = v.label
            self.print(f'nothing typed yet: "{v.label}" held back')
            self._log("fields_check", label=v.label, p=0.0, closeups=0, held=0, why="nothing typed")
            return Verdict("deny", (f'"{v.label}" was not pressed: nothing has been typed in this task yet, so '
                                    "what would go out is empty or not yours. If the task asks you to write or "
                                    "reply, open the reply or the right box, type it, check the recipient, then "
                                    f'press "{v.label}". Only if the user asked to send something that is already '
                                    f'written, press "{v.label}" again'),
                           v.risk, v.decision_ms, "fields")
        if not self._wrote and not FILLS.search(self.task or ""):
            return v                                    # nothing was filled in: nothing to check
        # A button with no name is labelled by where it was clicked, which moves a few pixels
        # each time: live, its hold count never passed 0. Count those together.
        key = "unnamed" if v.at is not None else v.label.casefold()
        held = self._fields_held.get(key, 0)
        if held >= 2:
            return v
        await self._settle()
        frame = self.ring.newest()
        if frame is None:
            return v
        # One close-up, not the steady wait of the done checks: live, that wait made each Send
        # 3.5 s slower, and the settle above already waited for the typing to land.
        close = self._closeup_pictures()
        note = ("\nAfter it, full-resolution close-ups of the windows the agent worked in, for reading exact values."
                if close else "")
        answers = await self._decide(
            [dq.step_done()],
            text=(f"Task: {self.task}\nThe agent is about to press \"{v.label}\". It has NOT been pressed yet: do "
                  f"not judge whether it was pressed.\nExpected effect: every field or value the task gives that "
                  f"must be filled in before pressing \"{v.label}\" is filled in, in the right box, exactly as "
                  f"asked (names, amounts and choices letter for letter; a drop-down shows the asked option; a radio "
                  f"button or check box counts only if it visibly shows the asked state: a row of options with "
                  f"none marked means nothing was chosen)."
                  f"{note}"),
            images=[frame] + close,
        )
        p = answers[0].probability if answers else None
        self._log("fields_check", label=v.label, p=p, closeups=len(close), held=held)
        if p is None or p >= 0.8:
            # Live: wrong forms were passed at p 0.5 (twice) and 0.65; right ones came at 0.9-1.0.
            return v
        self._fields_held[key] = held + 1
        self._commit_waiting = v.label
        # The check saw the values are not there, so typing them again is the fix, not a repeat:
        # live, the repeat hold then refused the retyped address, subject and body 6 times.
        self._typed = {}
        self._nudged = set()
        self.print(f"fields check p={p:.2f}: \"{v.label}\" held back")
        return Verdict("deny", (f'"{v.label}" was not pressed: the form does not show everything the task asks for '
                                f"yet. Compare each field with the task, fill the empty or wrong one (a drop-down: "
                                f"click it, then click the option; a box that already has text: click it, press "
                                f"ctrl+a, then type), then press \"{v.label}\" again"),
                       v.risk, v.decision_ms, "fields")

    async def _early_done(self) -> float | None:
        """step_done about the whole task on the settled frame."""
        if not self._committed and NEEDS_COMMIT.search(self.task):
            # Live, 5 of 6 mails that were filled in but never sent ended right here: this
            # check saw a complete-looking form (p 0.9-0.95) and ended the task with "Done."
            # A task whose words need a Send/Submit/Delete ends only by the planner's own
            # done, judged with what was really pressed.
            self._log("early_done_skipped", reason="nothing pressed yet")
            return None
        frame = self.ring.newest()
        if frame is None:
            return None
        pictures, note = self._judge_pictures(frame)
        note += self._dead_click_note() + self._address_note()
        # The same exact-values reading as the final check: live, the 4555-for-4550 sheet was
        # ended right here, by this overlapped check, with p=1.00.
        close = await self._steady_closeups() if self._writes_values() else []
        if close:
            note += ("\nAfter those, full-resolution close-ups of the windows the agent worked in, for reading "
                     "exact values.")
        answers = await self._decide(
            [dq.step_done()],
            text=(f"Task: {self.task}\nExpected effect: everything the task asks for is complete.{note}"
                  f"{self._committed_note()}{self._self_check() if close else ''}"),
            images=pictures + close,
        )
        self._log("done_check", path="early", pictures=len(pictures), closeups=len(close),
                  self_check=("replace" if REPLACES.search(self.task or "") else "values") if close else None)
        if not answers or answers[0].probability is None:
            return None
        self.print(f"early step_done p={answers[0].probability:.2f} ({answers[0].latency_ms:.0f} ms)")
        return answers[0].probability

    def _mark_address(self) -> None:
        """Where the browser is now, kept on this computer, to tell later whether a page opened."""
        self._address_then = None
        if self.page_address is not None and OPENS.search(self.task.splitlines()[-1] if self.task else ""):
            try:
                self._address_then = self.page_address() or None
            except Exception:
                self._address_then = None

    def _address_note(self) -> str:
        """Live, "open the first result" ended on the results page three times and the done check
        said p=0.90-0.95 each time. Whether the address changed is a fact the computer knows."""
        then = getattr(self, "_address_then", None)
        if not then or self.page_address is None:
            return ""
        try:
            now = self.page_address()
        except Exception:
            return ""
        if not now or now != then:
            return ""
        self._log("address_same")
        return ("\nFact from the computer itself: the browser is still on the very same page address as when "
                "the user asked. No other page, result or link has opened, whatever the picture looks like.")

    def _dead_click_note(self) -> str:
        """Live on a search page: "open the first result" clicked twice, the page never changed, and
        the done check still said p=0.95 and p=1.00: a results page looks like an opened result."""
        self._note_dead_click()
        if not getattr(self, "_last_click_dead", False):
            return ""
        return ("\nFact from the computer itself: the agent's last click changed nothing on screen (it missed, "
                "or the thing clicked does nothing). Whatever the task needed that click for, such as opening "
                "a page or a result, pressing a button or choosing something, has NOT happened.")

    async def _verify_done(self, summary: str) -> float | None:
        await self._settle()  # the done turn may have acted: judge the frame that shows it
        frame = self.ring.newest()
        if frame is None:
            return None
        pictures, note = self._judge_pictures(frame)
        note += self._dead_click_note() + self._address_note()
        close = await self._steady_closeups() if self._writes_values() else []
        if close:
            note += ("\nAfter those, full-resolution close-ups of the windows the agent worked in, for reading "
                     "exact values.")
        if self._said:
            # Live: "type green tea, then tell me what you typed" was refused 4 times (p=0.00) after
            # it had typed and spoken: the check only sees the screen, and speech is not on it.
            note += ("\nFact from the computer itself: the agent said these words out loud to the user "
                     "(they are not on screen and need not be): " + "; ".join(sorted(self._said)[:6]) +
                     ". Any part of the task that asks to tell, say, answer or read something out is "
                     "complete if these words do it. Judge the rest of the task from the screen.")
        answers = await self._decide(
            [dq.step_done()],
            # Judge the task, not the agent's own words: "I cannot find the window"
            # was once accepted as done because the screen agreed with that sentence.
            text=(f"Task: {self.task}\nExpected effect: everything the task asks for is complete and visible "
                  f"on screen.\nThe agent's own summary (do not take its word): {summary}{note}{self._committed_note()}"
                  f"{self._self_check() if close else ''}"),
            images=pictures + close,
        )
        self._log("done_check", path="final", pictures=len(pictures), closeups=len(close),
                  self_check=("replace" if REPLACES.search(getattr(self, "task", None) or "") else "values") if close else None)
        if not answers:
            return None
        p = answers[0].probability
        self.print(f"step_done p={p:.2f} ({answers[0].backend}, {answers[0].latency_ms:.0f} ms)")
        return p

    # -------------------------------------------------------------------- run
    def begin(self, task: str) -> None:
        """Fresh per-task state (also for live mode's direct lines, which have no turns)."""
        self.task = task
        self._mark_address()
        self._said = set()
        self._typed = {}
        self._enter_owed = None
        self._done_refused = 0
        self._click_probe = None
        self._last_click_dead = False
        self._scroll_end = 0
        self._committed = []
        self._turn_clicks, self._prev_clicks, self._turn_kinds = [], [], set()
        self._showed, self._acted = False, False
        self._fields_held = {}
        self._dead_spots: list[list[float]] = []
        self._zoom_at: tuple[float, float] | None = None
        self._choice_clicks = []
        self._commit_waiting: str | None = None
        self._repeat_held = set()
        self._click_only_turns = 0
        if hasattr(self.gate, "pressed"):
            self.gate.pressed = {}
            self.gate.pressed_at = []
        self._seen_fronts = {}
        self._noted_fronts = set()
        self._worked_ids = {}
        self._wrote = []
        self._nudged = set()
        active = self.tasks.active()
        if active is None or active.title.strip() != task.strip():
            # A task left active by an earlier run must not pose as this one
            # (the planner was shown "show me a dry run" during a Notepad task).
            active = self.tasks.add(task, activate=True)
        self._task_id = active.id

    async def raw(self, lines: list[str]) -> list[str]:
        """Live mode's `act`: command lines run through the same safety gate and executor as a
        task's lines (ask before Send/Delete/Pay, the practice-window guard, the never-look list).
        Returns one status per line run; it stops at the first that is not ok."""
        frame = self.ring.newest()
        if frame is None:
            return ["error: no screen frame"]
        if not getattr(self, "task", None):
            self.begin("Live session")
        self.interrupted.clear()
        out: list[str] = []
        for i, line in enumerate(lines, 1):
            cmd = parse_line(line, width=frame.width, height=frame.height)
            if not isinstance(cmd, Command):
                out.append(f"{line} (error: not a command)")
                break
            n = len(self.confirmed)
            t = self.clock.now()
            await self._dispatch(cmd, ActionTiming(1, i, cmd.raw, frame.t, t, t, t, t), frame)
            new = self.confirmed[n:] or [f"{cmd.as_written} (no result)"]
            out += new
            if any(w in new[-1] for w in ("denied", "error", "skipped", "failed")):
                break
            frame = self.ring.newest() or frame
        return out

    async def run(self, task: str) -> RunResult:
        start = self.clock.now()
        self.begin(task)
        first = await self.ring.wait_first(timeout=5.0)
        if first is None:
            return RunResult("error", error="no frames captured (Screen Recording permission?)")
        if self.transcript:
            await self.ground_target(self.transcript[-1], first)
        else:
            await self.ground_target(task, first)
        result = RunResult("max_turns")
        turn = 0
        while turn < self.cfg.max_turns:
            if self.killswitch.stopped:
                result.status = "stopped"
                result.summary = self.killswitch.reason or "stopped"
                break
            if self.clock.now() - start > self.cfg.max_seconds:
                result.status = "timeout"
                break
            if self.interrupted.is_set():
                released = self.executor.release_all()
                if released:
                    self.print(f"released held input: {' '.join(e.describe() for e in released)}")
                by_user = self._interrupt_reason != "needs_replan"
                if by_user:
                    self.print("interrupted: waiting for the user to be idle for 1.5 s")
                    while self.user_idle and self.user_idle() < 1.5 and not self.killswitch.stopped:
                        await asyncio.sleep(0.1)
                    self.feedback.append("The user interrupted; re-check the screen before acting.")
                self.interrupted.clear()
                self._interrupt_reason = ""
            self._hear_more()
            turn += 1
            early = None
            if (
                self._turn_mutated
                and self.cfg.early_done_threshold is not None
                and self.decider is not None
                and not self.cfg.dry_run
            ):
                # Overlap: the planner starts on the same frame while step_done
                # judges it; the planner's commands wait for the answer.
                self._hold = asyncio.Event()
                early = asyncio.create_task(self._early_done())
            self._turn_mutated = False
            turn_task = asyncio.create_task(self._turn(turn))
            if early is not None:
                try:
                    p = await early
                except BaseException:
                    turn_task.cancel()
                    await asyncio.gather(turn_task, return_exceptions=True)
                    raise
                if p is not None and p >= self.cfg.early_done_threshold:
                    turn_task.cancel()
                    await asyncio.gather(turn_task, return_exceptions=True)
                    self._hold = None
                    if self._hear_more():
                        # Live: "no, make it Tuesday" arrived 0.7 s before this check accepted "Monday",
                        # and the task ended without ever reading the correction.
                        self._done_summary = None
                        turn -= 1
                        continue
                    self._log("early_done", turn=turn, p=p)
                    result.status, result.verified_p = "done", p
                    # The summary is shown and spoken to the user; the how is in the log (early_done).
                    result.summary = "Done."
                    turn -= 1  # that planner turn was abandoned before it acted
                    break
                self._hold.set()
                self._hold = None
            try:
                n, stopped = await turn_task
            except Exception as exc:
                result.status, result.error = "error", f"{type(exc).__name__}: {str(exc)[:300]}"
                break
            result.commands += n
            if stopped and self.killswitch.stopped:
                result.status, result.summary = "stopped", self.killswitch.reason or "stopped"
                break
            if self._done_summary is not None:
                summary = self._done_summary
                # A "show me" answer pointed at something and changed nothing: there is no result on
                # screen to check. Live, both show tasks were refused "not done" after the show and
                # ran to 20 turns.
                only_shown = getattr(self, "_showed", False) and not getattr(self, "_acted", False)
                # A spoken answer ("what time is it") leaves nothing on screen either: live, the check
                # refused it twice and the model then typed the answer into a window. The first refusal
                # stands (a model can also say "opening it" and do nothing); a second done with still
                # nothing touched is taken as the answer it is.
                answered = bool(self._said) and not getattr(self, "_acted", False)
                only_shown = only_shown or (answered and self._done_refused >= 1)
                p = await self._verify_done(summary) if self.cfg.verify_done and not only_shown else None
                result.verified_p = p
                if p is not None and p < self.cfg.done_threshold:
                    if not self.cfg.dry_run and turn < self.cfg.max_turns:
                        self.print(f"not done yet: step_done p={p:.2f} < {self.cfg.done_threshold}, continuing")
                        self.feedback.append(
                            f"Verifier thinks the task is not done yet (p={p:.2f}). Look at the screenshot: do not "
                            "repeat commands that already ran unless it shows they had no effect. If the result is "
                            "in another window or you are blocked, say so."
                        )
                        if not self._committed and NEEDS_COMMIT.search(self.task):
                            self.feedback.append(
                                "Fact from the computer itself: no Send, Submit, Delete or similar button has "
                                "been pressed in this task yet. If, and only if, the user asked for that, it "
                                "still has to be done: find the button in the screenshot and click its centre.")
                        if answered:
                            self.feedback.append(
                                "If the user only asked a question and you have already answered it out loud, "
                                "just say done again. Never type an answer into a window they did not name.")
                        self._done_refused += 1
                        if self._done_refused >= 2:
                            self.feedback.append(
                                f"You have said done {self._done_refused} times and the check still does not "
                                "see the result. Saying done again will not help. Something had no effect: "
                                "look for proof on screen (the new text, a changed list, a note like 'Sent'). "
                                "If a button click did nothing, read the button's position from the "
                                "screenshot and click its centre. If you truly cannot finish, say why.")
                        self._done_summary = None
                        continue
                    why = "dry-run: the screen never changes" if self.cfg.dry_run else "no turns left"
                    result.status = "unverified"
                    result.summary = summary
                    result.error = (
                        f"model said done but step_done p={p:.2f} < {self.cfg.done_threshold} "
                        f"(the latest screenshot does not show the claimed effect; {why})"
                    )
                    break
                if not self.cfg.dry_run and turn < self.cfg.max_turns and self._hear_more():
                    self._done_summary = None       # the user spoke as it finished: not done after all
                    continue
                result.status, result.summary = "done", summary
                break
            # Let the screen react before the next observation.
            await self._settle()
        result.turns = turn
        if result.status == "done" and getattr(self, "_task_id", None) is not None:
            self.tasks.done(self._task_id)  # or the next run would inherit it as its active task
        # Clocks still waiting for a screen change are not worth waiting for.
        for w in self._watchers:
            w.cancel()
        await asyncio.gather(*self._watchers, return_exceptions=True)
        self._watchers = []
        released = self.executor.release_all()
        if released:
            self.print(f"released held input: {' '.join(e.describe() for e in released)}")
        result.timings = self.timings
        for t in self.timings:
            self._log("timing", **t.to_dict())
        self._log("run_done", status=result.status, summary=result.summary, turns=turn, commands=result.commands, error=result.error)
        return result


def timing_table(timings: list[ActionTiming]) -> str:
    cols = ["observation", "transport", "inference", "line", "dispatch", "app_response", "feedback", "total"]
    short = ["obs", "net", "inf", "line", "disp", "app", "fb", "total"]
    head = f"{'#':>5}  {'command':<34}" + "".join(f"{s:>7}" for s in short)
    rows = [head, "-" * len(head)]
    for t in timings:
        c = t.clocks()
        cells = "".join(f"{'-' if c[k] is None else f'{c[k]:.0f}':>7}" for k in cols)
        cmd = t.command if len(t.command) <= 34 else t.command[:31] + "..."
        rows.append(f"{t.turn}.{t.index:<3}  {cmd:<34}{cells}")
    return "\n".join(rows)


def spot_unchanged(before: Frame, after: Frame, x, y, radius: int = 48, share: float = 0.25) -> bool:
    """The area around (x, y) in screenshot pixels changed in less than `share` of its pixels.
    False when unsure (different sizes, unreadable pictures, no point)."""
    if x is None or y is None or (before.width, before.height) != (after.width, after.height):
        return False
    if before.jpeg == after.jpeg:
        return True
    try:
        import io

        from PIL import Image, ImageChops

        box = (max(0, int(x) - radius), max(0, int(y) - radius),
               min(before.width, int(x) + radius), min(before.height, int(y) + radius))
        if box[2] <= box[0] or box[3] <= box[1]:
            return False
        a = Image.open(io.BytesIO(before.jpeg)).convert("L").crop(box)
        b = Image.open(io.BytesIO(after.jpeg)).convert("L").crop(box)
        if a.size != b.size:
            return False
        moved = ImageChops.difference(a, b).point(lambda v: 255 if v > 40 else 0).histogram()[255]
        if moved >= share * a.size[0] * a.size[1]:
            return False
        # A layout that slid (Enter in a note's title pushes the body down 72 px) can change few
        # pixels when the area is mostly blank, yet the spot now holds another field.
        return _vertical_shift(before.jpeg, after.jpeg, int(x), int(y), before.width, before.height) == 0
    except Exception:
        return False


def _vertical_shift(before: bytes, after: bytes, x: int, y: int, w: int, h: int,
                    half_w: int = 110, depth: int = 140, reach: int = 96, step: int = 2) -> int:
    """How far the content at and below (x, y) slid up or down between two pictures (0: it did not,
    or there is no content to tell by). Enter in a note's title pushes the body down; a moving
    selection in a sheet's rows does not move the rows. Compared by where the edges are, row by row."""
    import io

    from PIL import Image, ImageFilter

    def rows(data: bytes) -> list[float]:
        img = Image.open(io.BytesIO(data)).convert("L").filter(ImageFilter.FIND_EDGES)
        img = img.point(lambda v: 255 if v > 60 else 0)
        left, right = max(0, x - half_w), min(w, x + half_w)
        strip = img.crop((left, 0, right, h)).resize((1, h), Image.BOX)
        return [v / 255 for v in strip.tobytes()]

    a, b = rows(before), rows(after)
    top, bottom = max(0, y - 40), min(h, y + depth)   # a field's own top edge is just above its inside
    ref = a[top:bottom]
    if sum(ref) < 0.05:
        return 0                                    # nothing there to tell a slide by

    def score(dy: int) -> float:
        got = 0.0
        for k, v in enumerate(ref):
            yy = top + k + dy
            if 0 <= yy < h:
                got += min(v, b[yy])
        return got / sum(ref)

    still = score(0)
    best_dy, best = 0, still
    for dy in range(-reach, reach + 1, step):
        if dy:
            sc = score(dy)
            if sc > best:
                best_dy, best = dy, sc
    return best_dy if best > max(0.6, still + 0.25) else 0

SAME_SPOT = 6   # screenshot pixels: a repeated click with no button name to go by
# Buttons that make something happen once per press (a second press adds or sends again).
ACTS = re.compile(r"^\W*(add|save|create|ok|apply|book|schedule|insert|submit|send|post|confirm|done|"
                  r"reply|forward|pay|buy|order|publish|share|invite|upload|import|delete|remove)\b", re.I)
# Words in the user's own request that mean a button has to be pressed for the task to count.
DEAD_NEAR = 8   # screenshot pixels: clicks this close count as the same spot
FILLS = re.compile(r"\b(fill|form|field|enter|choose|select|pick)\b", re.I)
WRITES = re.compile(r"\b(reply|replied|write|wrote|say|saying|said|tell|telling|answer|compose|draft|type)\b", re.I)
OPENS = re.compile(r"\b(open|visit|go to|click|follow|show me)\b.*\b(result|link|page|site|website|article|story|headline)\b", re.I)
SENDS = re.compile(r"\b(send|submit|post|publish|reply)\b", re.I)   # buttons that send words out
NEEDS_COMMIT = re.compile(r"\b(send|reply|forward|submit|delete|remove|pay|order|post|publish|book)\b", re.I)

def region_changed(old: Frame, new: Frame, x: float, y: float, half_w: int = 60, half_h: int = 30,
                   limit: float = 6.0) -> bool:
    """Did the screen around (x, y) change between two frames? (mean grey difference)"""
    import io

    from PIL import Image, ImageChops, ImageStat

    try:
        a = Image.open(io.BytesIO(old.jpeg)).convert("L")
        b = Image.open(io.BytesIO(new.jpeg)).convert("L")
        if a.size != b.size:
            return True
        box = (max(0, int(x) - half_w), max(0, int(y) - half_h), min(a.width, int(x) + half_w),
               min(a.height, int(y) + half_h))
        return ImageStat.Stat(ImageChops.difference(a.crop(box), b.crop(box))).mean[0] > limit
    except Exception:
        return True


def _reading_log(v) -> dict:
    out = {"action": v.action, "risk": None if v.risk is None else round(v.risk, 3), "backend": v.backend}
    if getattr(v, "reading", None):
        out["reading"] = v.reading
    return out
