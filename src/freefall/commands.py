"""Line-command grammar, incremental parser and validation.

One command per line; a line is executed as soon as its newline arrives.

    move X Y            click X Y [left|right|middle] [xN]     double X Y
    drag X1 Y1 X2 Y2    scroll X Y DX DY                        type "text"
    press KEY[+KEY]     hold KEY | release KEY                  wait MS
    hold mouse [left|right|middle] | release mouse
    inspect X Y W H     say "short spoken reply"                done "summary"
    task add "..." | task activate ID | task done ID | note "..."
    point "Click the Apply button"   (hand one mouse step to the pointer lane)

Coordinates are screenshot pixels. The parser is lenient with what models
actually write: bullets, numbering, backticks, code fences, commas between
numbers, `click(10, 20)` and smart quotes are accepted. Prose lines that do
not start with a verb are ignored (kept in `LineParser.prose`).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Union

from .act.keys import MODIFIERS, normalize_key, parse_combo

VERBS = {
    "move", "click", "double", "drag", "scroll", "type", "press", "hold", "release",
    "wait", "waitfor", "focus", "inspect", "say", "done", "task", "note", "point", "show", "setting",
}
VERB_ALIASES = {
    "doubleclick": "double", "double_click": "double", "dblclick": "double",
    "rightclick": "click", "right_click": "click", "mouse_move": "move", "hover": "move",
    "key": "press", "hotkey": "press", "keypress": "press", "sleep": "wait",
    "finish": "done", "write": "type", "wait_for": "waitfor", "switch": "focus", "activate": "focus",
}
# Commands that change the outside world (used by safety and timing).
MUTATING = {"click", "double", "drag", "type", "press", "hold", "scroll"}
POINTER = {"move", "click", "double", "drag", "scroll", "inspect", "show"}
MAX_SHOW_CHARS = 60
SETTING_KEYS = {"speed", "voice", "wake", "remember"}
STRING_VERBS = {"type", "say", "done", "note", "point"}
MAX_WAIT_MS = 10_000
DEFAULT_WAITFOR_MS, MAX_WAITFOR_MS = 10_000, 30_000
MAX_TYPE_CHARS = 2_000
MAX_POINT_CHARS = 200


@dataclass
class Command:
    verb: str
    args: dict[str, Any]
    raw: str
    index: int = 0
    # The line as the model wrote it, when `raw` was rewritten (coordinates
    # converted from the model's grid). Shown back to that model.
    source: str | None = None

    def summary(self) -> str:
        return self.raw

    @property
    def as_written(self) -> str:
        return self.source or self.raw


@dataclass
class Rejected:
    raw: str
    reason: str
    index: int = 0


Parsed = Union[Command, Rejected]

_PREFIX = re.compile(r"^\s*(?:[-*•>]+\s*|\d+[.)]\s+|`+)?")
_NUM = r"-?\d+(?:\.\d+)?"
_SMART = str.maketrans({"“": '"', "”": '"', "„": '"', "‘": "'", "’": "'"})


def _unquote(text: str) -> str:
    s = text.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'":
        s = s[1:-1]
        out, i = [], 0
        while i < len(s):
            ch = s[i]
            if ch == "\\" and i + 1 < len(s):
                nxt = s[i + 1]
                out.append({"n": "\n", "t": "\t", '"': '"', "'": "'", "\\": "\\"}.get(nxt, "\\" + nxt))
                i += 2
                continue
            out.append(ch)
            i += 1
        return "".join(out)
    if re.fullmatch(r"(?:\\[nt])+", s):
        # `type \n` without quotes: a real run typed a backslash and an n into the user's
        # text and never got out of it. Text that is nothing but \n / \t means the keys.
        return s.replace("\\n", "\n").replace("\\t", "\t")
    return s


def _clean(line: str) -> str:
    s = line.translate(_SMART).strip()
    s = _PREFIX.sub("", s, count=1)
    s = s.rstrip("`").strip()
    # click(10, 20) / click 10,20 -> click 10 20
    s = re.sub(r"^([A-Za-z_]+)\((.*)\)\s*;?$", r"\1 \2", s)
    return s


def _nums(tokens: list[str], n: int) -> list[int] | None:
    if len(tokens) < n:
        return None
    out = []
    for t in tokens[:n]:
        if not re.fullmatch(_NUM, t):
            return None
        value = float(t)
        if not -(2**31) <= value <= 2**31 - 1:
            return None
        out.append(round(value))
    return out


def parse_line(line: str, *, width: int | None = None, height: int | None = None, index: int = 0) -> Parsed | None:
    """Parse one line. Returns None for blank lines and prose."""
    s = _clean(line)
    if not s or s.startswith("#") or s.startswith("//"):
        return None
    m = re.match(r"([A-Za-z_]+)\b(.*)$", s)
    if not m:
        return None
    verb = m.group(1).lower()
    rest = m.group(2).strip()
    verb_raw = verb
    verb = VERB_ALIASES.get(verb, verb)
    if verb not in VERBS:
        return None
    # A capitalised prose sentence like "Move the mouse to..." has no numbers;
    # treat verb lines that clearly aren't commands as prose, not errors.
    raw = s

    def bad(reason: str) -> Rejected:
        return Rejected(raw=raw, reason=reason, index=index)

    def in_bounds(x: int, y: int) -> bool:
        if width is None or height is None:
            return x >= 0 and y >= 0
        return 0 <= x < width and 0 <= y < height

    if verb == "show":
        # show X Y "label": ring a place on screen for the user (they asked where something is).
        mm = re.match(r"(" + _NUM + r")[\s,]+(" + _NUM + r")\s*(.*)$", rest)
        if not mm:
            return None if m.group(1)[0].isupper() else bad('show needs X Y and an optional "label"')
        x, y = int(float(mm.group(1))), int(float(mm.group(2)))
        label = _unquote(mm.group(3).strip()) if mm.group(3).strip() else ""
        if not in_bounds(x, y):
            return bad(f"point {x},{y} outside screenshot")
        if len(label) > MAX_SHOW_CHARS or not label.isprintable():
            return bad(f"show label must be short (at most {MAX_SHOW_CHARS} printable chars)")
        return Command("show", {"x": x, "y": y, "label": label}, raw, index)

    if verb == "setting":
        # setting KEY "VALUE": change the assistant's own settings (speed, voice, wake, remember)
        mm = re.match(r"([a-z]+)\s+(.+)$", rest)
        if not mm:
            return None if m.group(1)[0].isupper() else bad('setting needs a name and a "value"')
        if mm.group(1).lower() not in SETTING_KEYS:
            return None if m.group(1)[0].isupper() else bad(f"setting must be one of {', '.join(sorted(SETTING_KEYS))}")
        value = _unquote(mm.group(2).strip())
        if len(value) > 300 or not value.isprintable():
            return bad("setting value must be short and printable")
        return Command("setting", {"key": mm.group(1).lower(), "value": value}, raw, index)

    if verb in STRING_VERBS:
        quoted = len(rest) >= 2 and rest[0] in "\"'" and rest[-1] == rest[0]
        if not quoted and m.group(1)[0].isupper():
            return None  # "Type the query into..." is prose, not a command
        if rest.startswith(":"):
            rest = rest[1:].strip()
        if verb == "type" and rest[:1] in "\"'" and rest and (len(rest) < 2 or rest[-1] != rest[0]):
            # type "abc"Notepad: a garbled line once typed the stray tail too.
            return bad("type text must start and end with the same quote, with nothing after it")
        text = _unquote(rest)
        if verb in {"type"} and not text:
            return bad("type needs text")
        if verb == "type" and len(text) > MAX_TYPE_CHARS:
            return bad(f"type text longer than {MAX_TYPE_CHARS} chars")
        if verb == "point" and not (text.strip() and len(text) <= MAX_POINT_CHARS and text.isprintable()):
            return bad(f"point needs one short instruction (1-{MAX_POINT_CHARS} printable chars)")
        return Command(verb, {"text": text}, raw, index)

    tokens = [t for t in re.split(r"[\s,]+", rest) if t]

    if verb in {"move", "double"}:
        xy = _nums(tokens, 2)
        if xy is None:
            return bad(f"{verb} needs X Y") if tokens and re.match(_NUM, tokens[0]) else None
        if not in_bounds(*xy):
            return bad(f"point {xy[0]},{xy[1]} outside screenshot")
        return Command(verb, {"x": xy[0], "y": xy[1]}, raw, index)

    if verb == "click":
        xy = _nums(tokens, 2)
        if xy is None:
            return bad("click needs X Y") if tokens and re.match(_NUM, tokens[0]) else None
        if not in_bounds(*xy):
            return bad(f"point {xy[0]},{xy[1]} outside screenshot")
        button = "right" if verb_raw in {"rightclick", "right_click"} else "left"
        count = 1
        for t in tokens[2:]:
            tl = t.lower()
            if tl in {"left", "right", "middle"}:
                button = tl
            elif re.fullmatch(r"x[1-3]", tl):
                count = int(tl[1:])
            elif tl in {"1", "2"}:
                # a bare click count, as in "click 148 591 left 1" (seen from Qwen): 1 single, 2 double
                count = int(tl)
            else:
                return bad(f"unknown click option {t!r}")
        if not 1 <= count <= 3:
            return bad("click count must be 1-3")
        return Command("click", {"x": xy[0], "y": xy[1], "button": button, "count": count}, raw, index)

    if verb == "drag":
        v = _nums(tokens, 4)
        if v is None:
            return bad("drag needs X1 Y1 X2 Y2")
        if not (in_bounds(v[0], v[1]) and in_bounds(v[2], v[3])):
            return bad("drag point outside screenshot")
        return Command("drag", {"x1": v[0], "y1": v[1], "x2": v[2], "y2": v[3]}, raw, index)

    if verb == "scroll":
        v = _nums(tokens, 4)
        if v is None:
            return bad("scroll needs X Y DX DY")
        if not in_bounds(v[0], v[1]):
            return bad("scroll point outside screenshot")
        return Command("scroll", {"x": v[0], "y": v[1], "dx": v[2], "dy": v[3]}, raw, index)

    if verb == "inspect":
        v = _nums(tokens, 4)
        if v is None:
            return bad("inspect needs X Y W H")
        if v[2] <= 0 or v[3] <= 0:
            return bad("inspect needs positive W H")
        return Command("inspect", {"x": v[0], "y": v[1], "w": v[2], "h": v[3]}, raw, index)

    if verb == "press":
        if not tokens:
            return bad("press needs KEY[+KEY]")
        combo = parse_combo(rest.replace(" ", "")) if "+" in rest else parse_combo(tokens[0])
        if combo is None:
            return bad(f"unknown key in {rest!r}")
        return Command("press", {"keys": combo}, raw, index)

    if verb in {"hold", "release"}:
        if not tokens:
            return bad(f"{verb} needs KEY")
        if tokens[0].lower() == "mouse":
            # hold mouse [left|right|middle] / release mouse: press or release a
            # button at the current pointer (pair with move for drags).
            button = tokens[1].lower() if len(tokens) > 1 else "left"
            if button not in {"left", "right", "middle"}:
                return bad(f"unknown mouse button {tokens[1]!r}")
            return Command(verb, {"key": "mouse", "button": button, "modifier": False}, raw, index)
        key = normalize_key(tokens[0])
        if key is None:
            if verb == "release" and tokens[0].lower() == "all":
                return Command("release", {"key": "all"}, raw, index)
            return bad(f"unknown key {tokens[0]!r}")
        return Command(verb, {"key": key, "modifier": key in MODIFIERS}, raw, index)

    if verb == "waitfor":
        # waitfor "Notepad" [MS]: continue the moment that window is in front.
        mm = re.fullmatch(r"""(["'])(.+)\1(?:\s+(\d{1,6}))?""", rest.strip())
        if not mm or not mm.group(2).strip() or len(mm.group(2)) > 80:
            return bad('waitfor needs "window or app name" [MS]')
        ms = int(mm.group(3)) if mm.group(3) else DEFAULT_WAITFOR_MS
        if not 0 < ms <= MAX_WAITFOR_MS:
            return bad(f"waitfor time must be 1-{MAX_WAITFOR_MS} ms")
        return Command("waitfor", {"text": mm.group(2).strip(), "ms": ms}, raw, index)

    if verb == "focus":
        # focus "Window title": bring that open window to the front, then wait until it is.
        mm = re.fullmatch(r"""(["'])(.+)\1""", rest.strip())
        if not mm or not mm.group(2).strip() or len(mm.group(2)) > 80:
            return bad('focus needs "window title"')
        return Command("focus", {"text": mm.group(2).strip(), "ms": 3000}, raw, index)

    if verb == "wait":
        v = _nums(tokens, 1)
        if v is None:
            return bad("wait needs MS")
        if not 0 <= v[0] <= MAX_WAIT_MS:
            return bad(f"wait must be 0-{MAX_WAIT_MS} ms")
        return Command("wait", {"ms": v[0]}, raw, index)

    if verb == "task":
        sub, _, tail = rest.partition(" ")
        sub = sub.lower()
        if sub == "add":
            text = _unquote(tail)
            if not text:
                return bad("task add needs text")
            return Command("task", {"op": "add", "text": text}, raw, index)
        if sub in {"activate", "done"}:
            tid = tail.strip().strip('"')
            if not re.fullmatch(r"[0-9]{1,18}", tid):
                return bad(f"task {sub} needs a numeric ID")
            return Command("task", {"op": sub, "id": int(tid)}, raw, index)
        return bad("task needs add|activate|done")

    return None


# --------------------------------------------------------------- coordinates
# How a model writes X and Y. "pixels": screenshot pixels (the grammar's
# native space). "norm1000": a 0-1000 grid over the screenshot, x then y,
# which Gemini models use whatever the prompt says. Lines in "norm1000" are
# validated on the grid, then converted to the frame's pixels (the whole
# display or the app crop, whichever the frame is) and rewritten, so the
# safety gate, the logs and the client only ever see pixels.
PIXELS, NORM1000 = "pixels", "norm1000"
COORDINATE_SPACES = (PIXELS, NORM1000)
GRID = 1000


def grid_to_px(value: int, size: int) -> int:
    """0-1000 grid -> [0, size - 1] pixels (same rule as Gemini computer use)."""
    v = max(0, min(GRID - 1, value))
    return max(0, min(size - 1, int(v / GRID * size)))


def grid_len_to_px(value: int, size: int) -> int:
    """A width or height on the grid -> pixels, at least 1."""
    return max(1, round(max(0, min(GRID, value)) / GRID * size))


def format_command(cmd: Command) -> str:
    """Canonical line for a pointer command (used after a coordinate change)."""
    a = cmd.args
    if cmd.verb in {"move", "double"}:
        return f"{cmd.verb} {a['x']} {a['y']}"
    if cmd.verb == "click":
        tail = f" {a['button']}" + (f" x{a['count']}" if a["count"] > 1 else "")
        return f"click {a['x']} {a['y']}{tail}"
    if cmd.verb == "drag":
        return f"drag {a['x1']} {a['y1']} {a['x2']} {a['y2']}"
    if cmd.verb == "scroll":
        return f"scroll {a['x']} {a['y']} {a['dx']} {a['dy']}"
    if cmd.verb == "inspect":
        return f"inspect {a['x']} {a['y']} {a['w']} {a['h']}"
    if cmd.verb == "setting":
        return f'setting {a["key"]} "{a["value"]}"'
    if cmd.verb == "show":
        return f"show {a['x']} {a['y']}" + (f' "{a["label"]}"' if a.get("label") else "")
    return cmd.raw


def grid_to_frame(cmd: Command, width: int, height: int) -> Command:
    """Convert a command written on the 0-1000 grid to frame pixels.

    Points and inspect sizes are scaled; scroll amounts (DX DY) stay as they
    are, since the grammar defines them as an amount to scroll, not a place.
    """
    if cmd.verb not in POINTER:
        return cmd
    a = dict(cmd.args)
    for kx, ky in (("x", "y"), ("x1", "y1"), ("x2", "y2")):
        if kx in a:
            a[kx], a[ky] = grid_to_px(a[kx], width), grid_to_px(a[ky], height)
    if cmd.verb == "inspect":
        a["w"], a["h"] = grid_len_to_px(a["w"], width), grid_len_to_px(a["h"], height)
    out = Command(cmd.verb, a, cmd.raw, cmd.index, source=cmd.raw)
    out.raw = format_command(out)
    return out


# `click #7`: a numbered control (see controls.py) instead of coordinates.
_SCROLL_WAY = re.compile(r"^\s*(?:[-*•>]+\s*|`+)?scroll\s+(down|up)(?:\s+(\d{1,5}))?\s*`*\s*$", re.I)
_BY_NUMBER = re.compile(r"^\s*(?:[-*•>]+\s*|`+)?(click|double|doubleclick|rightclick|move|hover|show)\s+#(\d{1,3})\b(.*)$", re.I)


@dataclass
class LineParser:
    """Feed streamed text; get complete, validated commands back immediately.

    `width`/`height` are the frame's pixel size. With `space="norm1000"` the
    model's numbers are read on a 0-1000 grid and converted to that size.
    """

    width: int | None = None
    height: int | None = None
    buffer: str = ""
    count: int = 0
    in_fence: bool = False
    prose: list[str] = field(default_factory=list)
    space: str = PIXELS
    # Numbered controls of this turn: number -> the screenshot pixel a click on it lands on.
    numbers: dict[int, tuple[int, int]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.space not in COORDINATE_SPACES:
            raise ValueError(f"unknown coordinate space {self.space!r}; use one of {COORDINATE_SPACES}")
        if self.space == NORM1000 and not (self.width and self.height and self.width > 0 and self.height > 0):
            # Without the frame size, grid points cannot be converted and
            # would reach the client as if they were pixels.
            raise ValueError(f"{NORM1000} needs the frame width and height, got {self.width}x{self.height}")

    def feed(self, chunk: str) -> list[Parsed]:
        self.buffer += chunk
        out: list[Parsed] = []
        while "\n" in self.buffer:
            line, self.buffer = self.buffer.split("\n", 1)
            out.extend(self._line(line))
        return out

    def flush(self) -> list[Parsed]:
        line, self.buffer = self.buffer, ""
        return self._line(line) if line.strip() else []

    def _line(self, line: str) -> list[Parsed]:
        stripped = line.strip()
        if stripped.startswith("```"):
            self.in_fence = not self.in_fence
            rest = stripped.lstrip("`").strip()
            # ```text  -> language tag, ignore; ```click 1 2``` -> command
            if not rest or re.fullmatch(r"[A-Za-z0-9_-]+", rest) and rest.lower() not in VERBS:
                return []
            line = rest
        by_number = _BY_NUMBER.match(line)
        if by_number:
            n = int(by_number.group(2))
            if n not in self.numbers:
                self.count += 1
                return [Rejected(stripped, f"there is no control #{n} in this screenshot: use a number that is "
                                           "shown, or coordinates", self.count - 1)]
            x, y = self.numbers[n]
            if self.space == NORM1000:
                x, y = round(x * GRID / self.width), round(y * GRID / self.height)
            line = f"{by_number.group(1)} {x} {y}{by_number.group(3)}"
        by_way = _SCROLL_WAY.match(line)
        if by_way:
            # "scroll down": live on a real page the model wrote a negative DY to go down, got told
            # the page had not moved, and still flipped the sign back and forth for 12 turns.
            amount = min(int(by_way.group(2) or 600), 3000) * (1 if by_way.group(1).lower() == "down" else -1)
            mid = (GRID // 2, GRID // 2) if self.space == NORM1000 else ((self.width or 2) // 2, (self.height or 2) // 2)
            line = f"scroll {mid[0]} {mid[1]} 0 {amount}"
        if self.space == NORM1000:
            # Validate on the grid (0..1000 inclusive), then convert.
            p = parse_line(line, width=GRID + 1, height=GRID + 1, index=self.count)
            if isinstance(p, Command):
                p = grid_to_frame(p, self.width, self.height)
        else:
            p = parse_line(line, width=self.width, height=self.height, index=self.count)
        if p is None:
            if stripped:
                self.prose.append(stripped)
            return []
        self.count += 1
        return [p]


def parse_all(text: str, *, width: int | None = None, height: int | None = None, space: str = PIXELS) -> list[Parsed]:
    p = LineParser(width=width, height=height, space=space)
    return p.feed(text) + p.flush()


def coordinate_space(provider, override: str | None = None) -> str:
    """The space a planner writes coordinates in: `override` (config) when it
    names a space, else the provider's own `coordinate_space`, else pixels."""
    if override and override != "auto":
        if override not in COORDINATE_SPACES:
            raise ValueError(f"unknown coordinate space {override!r}; use auto or one of {COORDINATE_SPACES}")
        return override
    space = getattr(provider, "coordinate_space", PIXELS)
    return space if space in COORDINATE_SPACES else PIXELS


def model_space(model: str) -> str:
    """Convention by model id, for adapters that serve many vendors' models.

    Qwen: measured on frames of our practice windows (60 clicks), asked for pixels it wrote
    x on its own 0-1000 scale in about a third of answers (x = 0.78 of the true point on a
    1280 px frame: the Send button at 698 clicked at 545). Shown a square picture, where its
    pixels and that scale are the same numbers, 59 of 60 clicks landed in the target
    (see square_picture)."""
    m = model.lower()
    return NORM1000 if "gemini" in m or _grid_qwen(m) else PIXELS


def _grid_qwen(m: str) -> bool:
    """Qwen 3 and later point on a 0-1000 grid; Qwen2.5-VL used real pixels."""
    return "qwen" in m and not re.search(r"qwen[-_ ]?2(\.|vl|-vl|$)", m)


def wants_square(model: str) -> bool:
    """Models that get a square 1000 x 1000 picture, so either way of writing X Y is right."""
    return _grid_qwen(model.lower())
