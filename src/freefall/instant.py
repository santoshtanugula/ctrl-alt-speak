"""Instant commands: short spoken requests that need no model call.

"scroll down", "next tab", "go back" and the like map straight to one key
press, so they run in milliseconds, cost nothing and work with no network.
Only keys that are harmless anywhere are here: nothing that sends, deletes,
closes, pastes or submits. Anything not matched word for word goes to the
model as before.
"""
from __future__ import annotations

import re

# what the person says (after tidying) -> (key combo, what we answer)
PHRASES: dict[str, tuple[str, str]] = {}


def _add(combo: str, reply: str, *said: str) -> None:
    for s in said:
        PHRASES[s] = (combo, reply)


_add("pagedown", "Scrolled down.", "scroll down", "page down", "go down", "scroll further down")
_add("pageup", "Scrolled up.", "scroll up", "page up", "go up", "scroll back up")
_add("ctrl+home", "At the top.", "scroll to the top", "go to the top", "back to the top", "top of the page")
_add("ctrl+end", "At the bottom.", "scroll to the bottom", "go to the bottom", "bottom of the page",
     "scroll to the end", "go to the end")
_add("ctrl+tab", "Next tab.", "next tab", "go to the next tab", "switch to the next tab")
_add("ctrl+shift+tab", "Previous tab.", "previous tab", "last tab", "go to the previous tab", "tab back")
_add("ctrl+t", "New tab.", "new tab", "open a new tab")
_add("alt+left", "Went back.", "go back", "go back a page")
_add("alt+right", "Went forward.", "go forward", "go forward a page")
_add("f5", "Reloaded.", "refresh", "reload", "refresh the page", "reload the page", "refresh this page")
_add("ctrl+z", "Undone.", "undo", "undo that")
_add("ctrl+y", "Redone.", "redo", "redo that")
_add("ctrl+a", "Selected all.", "select all", "select everything")
_add("ctrl+c", "Copied.", "copy that", "copy this")
_add("ctrl+=", "Zoomed in.", "zoom in", "make it bigger")
_add("ctrl+-", "Zoomed out.", "zoom out", "make it smaller")
_add("ctrl+0", "Zoom reset.", "reset zoom", "normal size", "actual size")
_add("ctrl+f", "Find is open.", "open find", "find on this page", "find on page")
_add("f11", "Full screen.", "full screen", "fullscreen", "go full screen")
_add("escape", "Okay.", "escape", "press escape")

# keys where "three times" makes sense
REPEATABLE = {"pagedown", "pageup", "ctrl+tab", "ctrl+shift+tab", "alt+left", "alt+right", "ctrl+z", "ctrl+y",
              "ctrl+=", "ctrl+-"}
COUNTS = {"once": 1, "twice": 2, "thrice": 3, "one time": 1, "two times": 2, "three times": 3, "four times": 4,
          "five times": 5, "2 times": 2, "3 times": 3, "4 times": 4, "5 times": 5, "a bit": 1, "a little": 1,
          "a lot": 3, "again": 1}
MAX_REPEAT = 5
_POLITE = re.compile(r"^(?:please |can you |could you |just |now |and |then |ok |okay )+|(?: please| now| for me)+$")


def tidy(text: str) -> str:
    """Lower case, no punctuation, no polite filler."""
    t = re.sub(r"[^a-z0-9 ]+", " ", (text or "").lower())
    t = re.sub(r"\s+", " ", t).strip()
    prev = None
    while prev != t:
        prev, t = t, _POLITE.sub("", t).strip()
    return t


def match(text: str) -> tuple[list[str], str] | None:
    """Command lines and a short reply for an instant request, or None.

    The whole request has to be the phrase (plus a count): "scroll down and
    click Buy" is not instant, it goes to the model."""
    t = tidy(text)
    if not t or len(t) > 40:
        return None
    n = 1
    for words, count in sorted(COUNTS.items(), key=lambda kv: -len(kv[0])):
        if t.endswith(" " + words):
            t, n = t[: -len(words) - 1].strip(), count
            break
    hit = PHRASES.get(t)
    if hit is None:
        return None
    combo, reply = hit
    if n != 1 and combo not in REPEATABLE:
        return None
    n = max(1, min(n, MAX_REPEAT))
    return [f"press {combo}"] * n, reply
