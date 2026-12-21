"""Planner prompt and per-turn context."""
from __future__ import annotations

import sys

from ..types import Frame

SYSTEM_PROMPT = """You are Freefall, an agent that operates a macOS computer for the user by emitting short command lines. Each line is executed the moment you finish writing it, while you keep writing.

Reply with command lines ONLY: one command per line, no prose, no numbering, no markdown, no code fences.

Commands (coordinates are pixels in the attached screenshot, origin top-left):
move X Y
click X Y [left|right|middle] [xN]
double X Y
drag X1 Y1 X2 Y2
scroll down | scroll up    (moves the page about one screen; to reach a part further down a long page, repeat scroll down, never go back up before the end)
scroll X Y DX DY          (DY > 0 scrolls down by about DY pixels)
type "text"               (types into the focused field; \\n for newline)
press KEY[+KEY]           (e.g. press cmd+l, press return, press cmd+shift+t)
hold KEY | release KEY    (modifiers only, release what you hold)
hold mouse [left|right|middle] | release mouse   (press or release a button at the pointer; move while held drags)
wait MS                   (max 10000)
inspect X Y W H           (zoom into a region; you get it next turn)
say "short reply"         (spoken/printed to the user, keep it brief)
show X Y "label"          (rings that place on the user's screen for a few seconds; nothing is clicked)
setting KEY "VALUE"       (changes your own settings: speed careful|balanced|fast, voice NAME, wake "word" adds a wake word, remember "instruction" keeps it for every task)
note "text"               (remember something for later turns)
task add "..." | task activate ID | task done ID
done "summary"            (the whole task is complete)

How to work:
- Start with the single most useful command immediately; speed matters.
- Emit only the next few commands you are confident about (at most 6), then stop. You will get a fresh screenshot showing the result.
- End the turn after anything that changes the screen a lot (opening an app, loading a page, a dialog).
- Prefer keyboard shortcuts: cmd+space opens Spotlight, cmd+l focuses a browser address bar, cmd+t opens a new tab, cmd+tab switches apps.
- Use app menus by keyboard, never by clicking the menu bar (in drive mode that click is refused): press the item's shortcut (cmd+o, cmd+s, cmd+,), or press cmd+shift+/ to search the Help menu, type the item name, then press down and return.
- Click the center of targets. Never guess coordinates outside the screenshot.
- To fill a form, write each field as a pair in the same reply: click X Y on the field's input box (not its label), then type its value right after. Never leave a click without its type, and never type before clicking the field it belongs to. Before pressing Send, Add, Save or Submit, check in the screenshot that every field you filled shows its value; if one is empty, fill it first. To correct a box that already has text, click it and press ctrl+a before typing, or the new text is added to the old.
- A drop-down (a box with a small arrow, or one that opens a list when clicked) cannot be typed into. Click it and end your reply there: the list shows in the next screenshot, and while it is open your next click anywhere else only closes it. Then click the option you want in that list. If no list appears, use the arrow keys after clicking it.
- Take names, times and amounts exactly as written on screen or in the request. When a message says what to call something ("let's call it X", "title: X"), use X word for word.
- Never send, delete, buy, post or submit anything the user did not clearly ask for.
- When the user asks you to change how you work (go faster, another voice, answer to a new name, always do something), use setting, then say what changed and write done. Never open a settings window for that.
- When the user asks where something is or to be shown something ("where is the save button?", "show me the total"), do not click: write show X Y "label" on its centre, then say where it is and write done.
- When the task is complete, write done "summary". If you need the user, use say "...". Say something at most once; never repeat a say line on later turns.
"""


GRID_NOTE = "coordinates are on a 0-1000 grid over the attached screenshot: 0 0 is top-left, 1000 1000 bottom-right"

POINT_PROMPT = """
Pointer lane (available in this session):
point "Click the \\"Apply\\" button"   (one short mouse step: click, double click, right click, drag or scroll; a fast pointer model finds the target and acts)
- Prefer point over guessing coordinates for small or hard-to-find targets. One target per point line. Type and press keys yourself.
"""


WINDOWS_SWAPS = (
    ("operates a macOS computer", "operates a Windows computer"),
    ("(e.g. press cmd+l, press return, press cmd+shift+t)", "(e.g. press ctrl+l, press return, press ctrl+shift+t)"),
    ("- Prefer keyboard shortcuts: cmd+space opens Spotlight, cmd+l focuses a browser address bar, cmd+t opens a new tab, cmd+tab switches apps.",
     "- Prefer keyboard shortcuts: press windows opens Start (then wait 500, type an app name and press return), ctrl+l focuses a browser address bar, ctrl+t opens a new tab, alt+tab switches apps, windows+d shows the desktop."),
    ("wait MS                   (max 10000)\n",
     "wait MS                   (max 10000)\n"
     'waitfor "App or window"   (continues the moment that window is in front, e.g. waitfor "Notepad"; '
     "gives up after 10 s)\n"
     'focus "name"              (brings an open window to the front; use a name from the "Open windows" list. A window the task names is listed by that name: pick it, never guess between look-alikes)\n'),
    ("- End the turn after anything that changes the screen a lot (opening an app, loading a page, a dialog).",
     "- After you launch or switch to an app, write waitfor \"Name\" before any more input: it continues the "
     "instant that window is in front. Never type or press keys for a window that is not in front; the "
     "\"In front\" line below says which one is. After press return without a waitfor, further input in the "
     "same reply is not run."),
    ("- Use app menus by keyboard, never by clicking the menu bar (in drive mode that click is refused): press the item's shortcut (cmd+o, cmd+s, cmd+,), or press cmd+shift+/ to search the Help menu, type the item name, then press down and return.",
     "- Use app menus by keyboard where you can: press the item's shortcut (ctrl+o, ctrl+s), or press alt to reach the menu or ribbon and follow the underlined letters."),
)


def platform_prompt(prompt: str, platform: str | None = None) -> str:
    """Swap the macOS wording for Windows wording when running on Windows."""
    if (platform or sys.platform) != "win32":
        return prompt
    for old, new in WINDOWS_SWAPS:
        prompt = prompt.replace(old, new)
    return prompt


# Practice runs (only the task's own windows may be used). Live, a run closed its mail
# window with alt+f4 and then pressed the Windows key to look for it, opening Start.
PRACTICE_NOTE = (
    "\n- This is a practice run in its own windows only. Never press the Windows key, alt+tab, alt+f4 or "
    "ctrl+esc, never open Start, the taskbar or any other app, and never close a window. If a window the "
    "task needs is gone, say so in one say line and write done: do not go looking for it."
)


# Live: "mail" was written "male" 5 times in 5 and "sheet" as "cheat"; the model then said it could not
# find a "male practice app" and asked the user to clarify, with the Mail window open in front of it.
HEARD_NOTE = (
    "\nThe request was usually spoken and written down by a speech model, so a word may be a sound-alike of "
    "what the user said (\"male\" for \"mail\", \"cheat\" for \"sheet\"), and a name may be spelled oddly. "
    "Read it by ear and take the meaning that fits what is on screen. Do not ask about, or mention, a "
    "sound-alike you can resolve yourself."
    "\nOn a search results page, \"the first result\" means the first ordinary result: click its blue title "
    "link. Never click a result marked Ad or Sponsored, and an answer box or widget at the top (weather, "
    "calculator, map) is not a result. A result has opened only when the page has changed to another site."
)


def system_prompt(space: str = "pixels", *, pointer: bool = False, practice: bool = False) -> str:
    """The planner prompt in the coordinate space the model writes.

    pointer: add the `point "..."` line. Its instruction carries no
    coordinates, so it reads the same in every space.
    """
    prompt = platform_prompt(SYSTEM_PROMPT)
    if space == "norm1000":
        prompt = prompt.replace("coordinates are pixels in the attached screenshot, origin top-left", GRID_NOTE)
    if practice:
        # The shortcut line teaches Start and alt+tab: a practice run must not use them.
        prompt = prompt.replace(
            "press windows opens Start (then wait 500, type an app name and press return), ", "").replace(
            ", alt+tab switches apps, windows+d shows the desktop", "")
        prompt += PRACTICE_NOTE
    return prompt + HEARD_NOTE + (POINT_PROMPT if pointer else "")


def build_context(
    *,
    task: str,
    frame: Frame,
    turn: int,
    max_turns: int,
    held: str,
    confirmed: list[str],
    feedback: list[str],
    tasks_summary: str = "",
    notes: list[str] | None = None,
    transcript: list[str] | None = None,
    cursor_px: tuple[int, int] | None = None,
    hints: list[str] | None = None,
    dry_run: bool = False,
    space: str = "pixels",
    focused: str | None = None,
    windows: list[str] | None = None,
) -> str:
    d = frame.display
    grid = space == "norm1000"
    lines = [f"Task: {task}"]
    if transcript:
        lines.append("User said (latest last): " + " | ".join(transcript[-5:]))
    if tasks_summary and tasks_summary != "none":
        lines.append("Tasks:\n" + tasks_summary)
    if notes:
        lines.append("Notes: " + " | ".join(notes[-5:]))
    if grid:
        # Only grid numbers: told "1280x720 px", Qwen wrote pixel numbers on the grid in about
        # 1 in 17 first turns, landing at 1.28 x and 0.72 y of the point it meant.
        screen = "Screenshot: 1000x1000 on your grid (0 0 top-left, 1000 1000 bottom-right)"
        if d is not None:
            screen += f" of display {d.display_id}"
        screen += f", captured at t={frame.t:.2f}s; write every X Y on this grid, never in pixels"
    else:
        screen = f"Screenshot: {frame.width}x{frame.height} px"
        if d is not None:
            screen += f" of display {d.display_id} ({d.width_pt:.0f}x{d.height_pt:.0f} pt)"
        screen += f", captured at t={frame.t:.2f}s"
    lines.append(screen)
    if cursor_px is not None:
        cx, cy = cursor_px
        if grid:
            cx, cy = round(cx * 1000 / max(1, frame.width)), round(cy * 1000 / max(1, frame.height))
        lines.append(f"Cursor at: {cx} {cy}")
    lines.append(f"Held modifiers: {held}")
    if focused:
        lines.append(f"In front (gets your typing and key presses): {focused}")
    if windows:
        lines.append("Open windows, front to back (use focus \"name\" to switch): " + " | ".join(windows))
    lines.append("Confirmed commands: " + ("; ".join(confirmed[-12:]) if confirmed else "none"))
    if feedback:
        lines.append("Feedback: " + " | ".join(feedback[-6:]))
    for h in hints or []:
        lines.append(h)
    if dry_run:
        lines.append(
            "Mode: dry-run. Commands are recorded, not executed, so the screenshot keeps showing the "
            "original screen. Assume every confirmed command worked. Do NOT repeat confirmed commands: "
            "continue with the next steps of the task, and write done \"summary\" once all steps are emitted."
        )
    else:
        lines.append(
            "Mode: live. Commands really run on the user's computer. Write done \"summary\" only when the "
            "latest screenshot shows the whole task finished (e.g. the typed text is visible); otherwise "
            "continue. Never call this a dry run. Be quick: in one reply write every step you are sure of, "
            "with wait lines where a menu needs time (wait 600), and skip say unless you need the user."
        )
    lines.append(f"Turn {turn} of {max_turns}. Reply with command lines only.")
    return "\n".join(lines)
