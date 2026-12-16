"""Small files that link a running task to the bar that started it.

A task runs in its own process. The bar needs to show what it is doing right
now, and to pass on anything the user says while it works ("no, the other
window", "also make it bold"). Both go through tiny files named after the
task's id, kept on this PC only.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

MAX_WORDS_CHARS = 400


def wire_dir() -> Path:
    return Path.home() / ".freefall" / "wire"


def _path(task_id: str, kind: str, folder: Path | None) -> Path:
    safe = "".join(ch for ch in str(task_id) if ch.isalnum() or ch in "-_")[:64] or "task"
    return (folder or wire_dir()) / f"{safe}.{kind}"


# ---------------------------------------------------------------- task -> bar
def write_status(task_id: str, title: str, detail: str = "", step: int = 0,
                 folder: Path | None = None) -> None:
    """What the task is doing now, in plain words. Never raises."""
    path = _path(task_id, "status.json", folder)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"title": title[:120], "detail": detail[:120], "step": step,
                                   "t": time.time()}), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass


def read_status(task_id: str, folder: Path | None = None) -> dict | None:
    try:
        data = json.loads(_path(task_id, "status.json", folder).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


# ---------------------------------------------------------------- bar -> task
def send_words(task_id: str, text: str, folder: Path | None = None) -> bool:
    """Pass on something the user said (or typed) while the task is working."""
    text = " ".join(str(text).split())[:MAX_WORDS_CHARS]
    if not text:
        return False
    path = _path(task_id, "words.jsonl", folder)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"text": text, "t": time.time()}) + "\n")
        return True
    except OSError:
        return False


class WordsReader:
    """The task's side: each call gives only the words that are new since the last."""

    def __init__(self, task_id: str, folder: Path | None = None):
        self.path = _path(task_id, "words.jsonl", folder)
        self._seen = 0

    def __call__(self) -> list[str]:
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        fresh, self._seen = lines[self._seen:], len(lines)
        out = []
        for line in fresh:
            try:
                text = json.loads(line).get("text", "")
            except (ValueError, AttributeError):
                continue
            if isinstance(text, str) and text.strip():
                out.append(text.strip())
        return out


def clear(task_id: str, folder: Path | None = None) -> None:
    for kind in ("status.json", "words.jsonl"):
        try:
            _path(task_id, kind, folder).unlink()
        except OSError:
            pass


# ------------------------------------------------------------- plain wording
def describe(verb: str, raw: str = "", front: str | None = None) -> str:
    """One short line, for a person, about the step that is starting.
    Never includes what is being typed (it may be private)."""
    where = f" in {front[:40]}" if front else ""
    rest = raw.split(None, 1)[1].strip().strip('"') if len(raw.split(None, 1)) > 1 else ""
    if verb == "type":
        return f"Typing{where}"
    if verb in ("press", "hold"):
        nice = "+".join(k.capitalize() if len(k) > 1 else k.upper() for k in rest.replace(" ", "").split("+") if k)
        return f"Pressing {nice[:30]}" if nice else "Pressing a key"
    if verb in ("click", "double", "move"):
        return f"Clicking{where}"
    if verb == "scroll":
        return f"Scrolling{where}"
    if verb == "drag":
        return f"Dragging{where}"
    if verb == "focus":
        return f"Switching to {rest[:40]}" if rest else "Switching window"
    if verb == "waitfor":
        return f"Waiting for {rest[:40]}" if rest else "Waiting"
    if verb == "wait":
        return "Waiting"
    if verb in ("inspect", "point", "note"):
        return "Reading the screen"
    if verb == "done":
        return "Checking the result"
    return "Working"
