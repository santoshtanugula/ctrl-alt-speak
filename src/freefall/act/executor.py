"""Executor: runs validated commands as OS input (live) or prints them (dry-run)."""
from __future__ import annotations

import asyncio
from copy import deepcopy
from dataclasses import dataclass, field

from ..clock import SessionClock
from ..commands import Command
from ..safety.killswitch import KillSwitch
from ..types import Frame
from .events import HeldState, OSEvent, plan_events, release_all
from .mapping import Mapping

INPUT_VERBS = {"move", "click", "double", "drag", "scroll", "type", "press", "hold", "release", "wait"}


WINDOW_CHANGED = "another window came to the front while typing; the rest was not typed"


@dataclass
class ExecResult:
    command: Command
    events: list[OSEvent] = field(default_factory=list)
    posted_t: float | None = None  # session time the last OS event was posted
    injected: bool = False
    error: str | None = None


class Executor:
    def __init__(self, backend, clock: SessionClock, killswitch: KillSwitch | None = None, live: bool = False):
        self.backend = backend
        self.clock = clock
        self.killswitch = killswitch or KillSwitch()
        self.live = live
        self.held = HeldState()
        # Handle of the window in front (Windows). Long text goes out in pieces: if another
        # window takes the front in between, the rest must not follow it there.
        self.front_id = None
        # The bar's own pointer (pointer.PointerClient): shown gliding to each click point
        # just before the click. None: no bar, nothing shown, nothing waits.
        self.pointer = None
        self.pointer_waits: list[float] = []

    async def execute(self, cmd: Command, frame: Frame | None) -> ExecResult:
        res = ExecResult(cmd)
        if cmd.verb not in INPUT_VERBS:
            res.posted_t = self.clock.now()
            return res
        try:
            mapping = Mapping.for_frame(frame) if frame is not None else None
            res.events = plan_events(cmd, mapping, deepcopy(self.held))
        except Exception as exc:
            res.error = str(exc)
            return res
        pointed = False
        if self.live and self.pointer is not None and cmd.verb in ("click", "double", "drag", "move", "scroll"):
            target = next(((e.x, e.y) for e in res.events if e.x is not None and e.y is not None), None)
            if target is not None:
                try:   # a move only shows the arrow; a click waits for it to arrive (GLIDE_S)
                    # the bar's pill steps aside when this point is under it; a drag needs it longer
                    hold = 2.0 if cmd.verb == "drag" else None
                    waited = await self.pointer.point(*target, wait=cmd.verb != "move", hold=hold)
                    pointed = cmd.verb != "move"
                    if waited:
                        self.pointer_waits.append(waited)
                except Exception:
                    self.pointer = None
        try:
            await self._post_events(res)
        except BaseException:
            self.release_all()
            raise
        finally:
            if pointed and self.pointer is not None:
                try:                                   # the bar's pill takes taps again at once
                    self.pointer.acted()
                except Exception:
                    pass
        if res.error:
            self.release_all()
        res.posted_t = self.clock.now()
        res.injected = self.live and res.error is None
        return res

    async def _post_events(self, res: ExecResult) -> None:
        prev: OSEvent | None = None
        typing_into = _UNSET = object()
        for ev in res.events:
            if ev.kind == "unicode" and self.live and self.front_id is not None:
                try:
                    now = self.front_id()
                except Exception:
                    now = None
                if typing_into is _UNSET:
                    typing_into = now  # may be None (nothing in front); a window showing up later is a change too
                elif now != typing_into:
                    res.error = WINDOW_CHANGED
                    break
            if self.killswitch.stopped:
                res.error = "stopped by kill switch"
                break
            if ev.kind == "sleep":
                await asyncio.sleep(ev.ms / 1000.0)
                continue
            if self.live and prev is not None and prev.kind == "mouse_move" and ev.kind == "mouse_down":
                await asyncio.sleep(0.015)  # let the target see hover before the press
            if self.killswitch.stopped:
                res.error = "stopped by kill switch"
                break
            self.backend.post(ev)
            if ev.kind == "key_down" and ev.key not in self.held.keys:
                self.held.keys.append(ev.key)
            elif ev.kind == "key_up" and ev.key in self.held.keys:
                self.held.keys.remove(ev.key)
            elif ev.kind == "mouse_down":
                self.held.button = ev.button
            elif ev.kind == "mouse_up":
                self.held.button = None
            prev = ev

    def release_all(self) -> list[OSEvent]:
        evs = release_all(self.held)
        for ev in evs:
            try:
                self.backend.post(ev)
            except Exception:
                pass
        return evs
