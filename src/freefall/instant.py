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
_add("alt+left", "Went back.", "go back", "go back a page", "back", "go back one page", "take me back",
     "go to the previous page", "previous page")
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
_POLITE = re.compile(r"^(?:please |can you |could you |just |now |and |then |ok |okay )+|(?: please| now| for me| here| there)+$")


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
    if n > 1:
        reply = f"{reply[:-1]} {n} times."
    return [f"press {combo}"] * n, reply


BLOCKED_REPLY = "That window is on your never-look list, so I left it alone."


def blocked_front(never_look: list[str] | None = None) -> bool:
    """The window in front belongs to an app on the user's never-look list. A task never acts
    there; an instant key press must not either. Unsure (no window, not Windows): False."""
    from .neverlook import is_blocked, load
    from .winplatform import foreground_window, is_windows

    if not is_windows():
        return False
    try:
        front = foreground_window()
    except Exception:
        return False
    return bool(front) and is_blocked(front[1], load() if never_look is None else never_look)


_JUMP = re.compile(r"^(?:scroll(?:ed)?|go|jump(?:ed|s)?|take me|move|skip(?:ped)?)(?: (?:down|up|over|straight))? to (?:the |a )?(.+?)"
                   r"(?: (?:section|part|heading|bit|chapter))?$")
_NOT_A_NAME = {"top", "bottom", "end", "start", "beginning", "it", "that", "this", "there", "here"}


def jump_name(text: str) -> str | None:
    """"scroll down to the history section" -> "history": a named part of the page to bring up."""
    t = tidy(text)
    if not t or len(t) > 60 or t in PHRASES:
        return None
    m = _JUMP.match(t)
    if not m:
        return None
    name = m.group(1).strip()
    # live, the test voice's "jump to Demographics" came back "jumped to demographics" 3 of 3 times
    if not t.startswith(("scroll", "jump", "skip")) and not re.search(r" (?:section|part|heading|bit|chapter)$", t):
        return None                           # "go to youtube" is a place to open, not a part of this page
    if not name or name in _NOT_A_NAME or len(name.split()) > 5:
        return None
    return name


ON_REVEAL = None   # set by the bar: called with the screen box of a part a jump brought up


def jump_now(text: str, live: bool = True, never_look: list[str] | None = None) -> str | None:
    """Bring a named part of the page into view through the page's own accessibility names, no
    model: ~0.4 s where the model took 9-60 s. None when the page has nothing by that name
    (then a normal task takes it)."""
    name = jump_name(text)
    if name is None or not live:
        return None
    if blocked_front(never_look):
        return BLOCKED_REPLY
    from . import controls

    found = controls.reveal(name)
    if found and ON_REVEAL is not None and controls.last_box:
        try:
            ON_REVEAL(controls.last_box)          # the bar's brief mint glow round what came up
        except Exception:
            pass
    return f"Here is {found}." if found else None


def press_now(text: str, live: bool = True, never_look: list[str] | None = None) -> str | None:
    """Run an instant request right here, in the calling process (the bar), with no new process:
    that saved about 0.6 s of a 2.2 s spoken "scroll down" on a real PC. Returns the reply to
    show, or None when the request is not instant (then start a normal task)."""
    quick = match(text)
    if quick is None:
        return jump_now(text, live, never_look)
    import asyncio

    from .act.executor import Executor
    from .act.quartz import DryRunBackend
    from .clock import SessionClock
    from .commands import Command, parse_line
    from .safety import KillSwitch

    lines, reply = quick
    if live and blocked_front(never_look):
        return BLOCKED_REPLY
    if live and any(k in line for line in lines for k in ("pagedown", "pageup", "ctrl+home", "ctrl+end")):
        try:
            from .controls import focus_page

            focus_page()                      # the keyboard may be in the browser's address bar
        except Exception:
            pass
    if live:
        from .winplatform import make_live_backend

        backend = make_live_backend()
    else:
        backend = DryRunBackend()
    executor = Executor(backend, SessionClock(), KillSwitch(), live=live)

    async def go() -> str:
        try:
            for i, line in enumerate(lines):
                cmd = parse_line(line, index=i)
                if not isinstance(cmd, Command):
                    return "That did not work."
                res = await executor.execute(cmd, None)
                if res.error:
                    return "That did not work."
                if i + 1 < len(lines):
                    await asyncio.sleep(0.12)
            return reply
        finally:
            executor.release_all()

    return asyncio.run(go())
