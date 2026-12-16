"""Ask before a risky step, by voice.

A task runs in its own process and has no microphone: the floating icon owns
it. So the task leaves a small question file, the icon shows and hears the
answer ("yes" / "no"), and writes it back. No answer in time means no.
"""
from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path

YES = {"yes", "yeah", "yep", "yup", "ok", "okay", "sure", "confirm", "haan", "ha", "avunu", "sare", "send"}
NO = {"no", "nope", "nah", "dont", "cancel", "stop", "wait", "nahi", "nahin", "vaddu", "ruko"}
YES_PHRASES = ("do it", "go ahead", "yes send", "send it", "go on")
TIMEOUT_S = 30.0


def ask_dir() -> Path:
    return Path.home() / ".freefall" / "confirm"


def plain(raw: str, reason: str) -> str:
    """One short line a person can judge by ear or at a glance."""
    reason = reason.split(" (")[0]
    return f"{raw[:70]}  ({reason[:60]})" if reason else raw[:70]


def said(text: str) -> bool | None:
    """True = yes, False = no, None = neither (keep waiting). No wins over yes."""
    cleaned = "".join(ch if ch.isalnum() else " " for ch in text.casefold().replace("'", ""))
    words = cleaned.split()
    if not words or len(words) > 6:
        return None
    if any(w in NO for w in words):
        return False
    if any(w in YES for w in words) or any(p in " ".join(words) for p in YES_PHRASES):
        return True
    return None


ID_ENV = "CTRL_ALT_SPEAK_CONFIRM_ID"


def my_id() -> str:
    """The name the icon gave this task. Not the process number: on Windows a
    program started from a virtual environment runs under a different number
    than the one its starter sees."""
    return os.environ.get(ID_ENV) or str(os.getpid())


async def file_confirm(cmd, verdict, timeout: float = TIMEOUT_S, folder: Path | None = None, poll_s: float = 0.1) -> bool:
    """The task's side: leave the question, wait for the answer."""
    folder = folder or ask_dir()
    folder.mkdir(parents=True, exist_ok=True)
    ask = folder / f"{my_id()}.ask"
    reply = folder / f"{my_id()}.answer"
    reply.unlink(missing_ok=True)
    ask.write_text(json.dumps({"pid": os.getpid(), "question": getattr(verdict, "question", "") or plain(cmd.raw, verdict.reason), "t": time.time()}),
                   encoding="utf-8")
    try:
        until = time.monotonic() + timeout
        while time.monotonic() < until:
            if reply.exists():
                try:
                    said_ = reply.read_text(encoding="utf-8").strip()
                except OSError:
                    said_ = ""                  # being written or replaced right now: look again
                if said_ in ("yes", "no"):
                    return said_ == "yes"
            await asyncio.sleep(poll_s)
        return False
    finally:
        ask.unlink(missing_ok=True)
        reply.unlink(missing_ok=True)


def pending(pid: int | str | None, folder: Path | None = None) -> str | None:
    """The icon's side: is this task waiting for an answer? Returns its question."""
    if pid is None:
        return None
    folder = folder or ask_dir()
    ask = folder / f"{pid}.ask"
    try:
        if (folder / f"{pid}.answer").exists():
            return None
        return str(json.loads(ask.read_text(encoding="utf-8")).get("question") or "this step")
    except (OSError, ValueError):
        return None


def answer(pid: int | str, yes: bool, folder: Path | None = None) -> None:
    """Written whole or not at all: the task polls this file, and a read that met it half written
    (empty) once turned a yes into a no (1 of 85 first questions in a day of live runs)."""
    folder = folder or ask_dir()
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / f"{pid}.answer.tmp"
    tmp.write_text("yes" if yes else "no", encoding="utf-8")
    os.replace(tmp, folder / f"{pid}.answer")
