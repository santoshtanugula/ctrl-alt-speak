"""Numbered controls: the buttons, links and boxes of the window in front, each with a number.

The planner clicks `#7` instead of guessing pixels. Live, most failed runs were a click one
option or one row off, read from a shrunk screenshot. The approach is OpenSky's `show numbers`
(github.com/saadkamal/opensky, MIT: app/controls/windows.js): walk the front window's UI
Automation tree with a cache request, keep enabled on-screen controls that have a role we know,
never passwords, within a time budget. Ours differs: the numbers are drawn on the planner's
screenshot, and form boxes are kept (by their label only, never their contents).
"""
from __future__ import annotations

import sys
from dataclasses import dataclass
from io import BytesIO

ROLES = {50000: "button", 50031: "button", 50005: "link", 50002: "checkbox", 50019: "tab",
         50013: "radio", 50011: "menu item", 50004: "text box", 50003: "drop-down", 50007: "list item"}
P_RECT, P_TYPE, P_NAME, P_ENABLED, P_PASSWORD, P_OFFSCREEN = 30001, 30003, 30005, 30010, 30019, 30022
MAX_WALK, MAX_DEPTH, MAX_SHOWN, BUDGET_S = 600, 32, 60, 1.5
MIN_SIDE, MAX_SHARE = 8, 0.35


@dataclass(frozen=True)
class Control:
    role: str
    name: str
    box: tuple[float, float, float, float]      # screen pixels: left, top, right, bottom
    in_page: bool = False                       # inside a document (a web page), not the browser's own bar


DOCUMENT, TITLE_BAR = 50030, 50037


@dataclass(frozen=True)
class Numbered:
    n: int
    role: str
    name: str
    box: tuple[int, int, int, int]              # screenshot pixels
    at: tuple[int, int]                         # screenshot pixels: where a click on it lands


def _walk(hwnd: int, deadline: float) -> list[Control]:
    import time

    from . import uia

    st = uia._state
    if "uia" not in st:
        return []
    a = st["uia"]
    req = a.CreateCacheRequest()
    for p in (P_RECT, P_TYPE, P_NAME, P_ENABLED, P_PASSWORD, P_OFFSCREEN):
        req.AddProperty(p)
    root = a.ElementFromHandleBuildCache(hwnd, req)
    walker = a.ControlViewWalker
    found: list[Control] = []
    stack, seen = [(root, 0, False)], 0
    while stack and seen < MAX_WALK and time.perf_counter() < deadline:
        el, depth, in_page = stack.pop()
        seen += 1
        try:
            kind = el.CachedControlType
            if kind == TITLE_BAR:
                continue                               # Minimize / Maximize / Close: never the planner's to press
            in_page = in_page or kind == DOCUMENT
            if (kind in ROLES and el.CachedIsEnabled and not el.CachedIsOffscreen and not el.CachedIsPassword):
                r = el.CachedBoundingRectangle
                found.append(Control(ROLES[kind], " ".join(str(el.CachedName or "").split())[:60],
                                     (r.left, r.top, r.right, r.bottom), in_page))
            if depth >= MAX_DEPTH:
                continue
            kids = []
            child = walker.GetFirstChildElementBuildCache(el, req)
            # comtypes gives a NULL pointer (falsy, not None) after the last child: passing
            # that back raises "Invalid pointer" and the whole walk came back empty on Windows.
            while child and len(kids) < 200:
                kids.append(child)
                child = walker.GetNextSiblingElementBuildCache(child, req)
        except Exception:
            continue                                   # an element that went away mid-walk
        stack.extend((k, depth + 1, in_page) for k in reversed(kids))
    # A browser: only the page's controls get numbers. Probed live, Chrome's own tabs, address bar
    # and Close buttons took numbers 1-13, and "click #7" would have closed the window.
    page = [c for c in found if c.in_page]
    return page or found


def front_controls(budget_s: float = BUDGET_S) -> list[Control]:
    """Controls of the window in front, or [] when not known in time (never raises)."""
    if sys.platform != "win32":
        return []
    import time

    from . import uia
    from .winplatform import foreground_hwnd

    hwnd = foreground_hwnd()
    if not hwnd:
        return []
    uia.warm()
    try:
        return uia._pool.submit(_walk, hwnd, time.perf_counter() + budget_s).result(timeout=budget_s + 0.5)
    except Exception:
        return []


def number(controls: list[Control], frame) -> list[Numbered]:
    """The controls that are on this screenshot, in reading order, numbered from 1."""
    from .act.mapping import Mapping

    m = Mapping.for_frame(frame)
    kept: list[tuple[str, str, tuple[int, int, int, int]]] = []
    for c in controls:
        a, b = m.to_shot(c.box[0], c.box[1]), m.to_shot(c.box[2] - 1, c.box[3] - 1)
        if a is None or b is None:
            continue
        w, h = b[0] - a[0], b[1] - a[1]
        if w < MIN_SIDE or h < MIN_SIDE or w * h > MAX_SHARE * frame.width * frame.height:
            continue
        if not c.name and c.role in ("list item", "link"):
            continue                                   # nothing to call it by: the picture is enough
        box = (a[0], a[1], b[0], b[1])
        cx, cy = (box[0] + box[2]) // 2, (box[1] + box[3]) // 2
        # One number per spot: apps often wrap a button in a button (the inner one comes later).
        kept = [k for k in kept if not (k[2][0] <= cx <= k[2][2] and k[2][1] <= cy <= k[2][3]
                                        and abs((k[2][0] + k[2][2]) // 2 - cx) <= 4
                                        and abs((k[2][1] + k[2][3]) // 2 - cy) <= 4)]
        kept.append((c.role, c.name, box))
    # Reading order: rows by the controls' middles (within 8 px is one row), then left to right.
    kept.sort(key=lambda k: (k[2][1] + k[2][3], k[2][0]))
    rows: list[list] = []
    for k in kept:
        mid = (k[2][1] + k[2][3]) / 2
        if rows and abs(mid - rows[-1][0]) <= 8:
            rows[-1][1].append(k)
        else:
            rows.append([mid, [k]])
    kept = [k for _mid, row in rows for k in sorted(row, key=lambda k: k[2][0])]
    return [Numbered(i + 1, role, name, box, ((box[0] + box[2]) // 2, (box[1] + box[3]) // 2))
            for i, (role, name, box) in enumerate(kept[:MAX_SHOWN])]


BADGE_H = 17


def _hits(a, b) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _badge_spot(box, w, h, width, height, others, placed, bounds=None, busy=None, role=""):
    """Where a control's badge goes: beside it when that spot is free, so the badge never hides the
    control's own first letters. Left of it first, then above, then below; inside only as a last resort."""
    left, top, right, bottom = box
    bl, bt, br, bb = bounds or (0, 0, width, height)
    bl, bt, br, bb = max(0, bl), max(0, bt), min(width, br), min(height, bb)
    tries = [(left - w - 1, top), (left, top - h - 1), (left, bottom + 1), (right + 1, top),
             (right - w, top - h - 1), (right - w, bottom + 1), (left - w - 1, bottom - h), (right + 1, bottom - h)]
    if role not in ("text box", "drop-down") and right - left >= 6 * w and bottom - top >= 2.5 * h:
        # A big row or card: its own top-left corner is padding, and every row then reads the same way
        # (beside the row, a badge looked like it belonged to the neighbour).
        corner = (left + 1, top + 1, left + 1 + w, top + 1 + h)
        # The corner of a row's round picture under the badge is fine; its words are not.
        if not (busy is not None and busy(corner, 0.15)) and not any(_hits(corner, p) for p in placed):
            return corner
    inside_end = (right - w - 1, top + 1)
    if role in ("text box", "drop-down") and right - left >= 4 * w:
        # A box you type in has its label on the left and its words at the left: the far end is free.
        if not any(_hits((*inside_end, inside_end[0] + w, inside_end[1] + h), p) for p in placed):
            return (*inside_end, inside_end[0] + w, inside_end[1] + h)
    for x, y in tries:
        spot = (x, y, x + w, y + h)
        if x < bl or y < bt or x + w > br or y + h > bb:
            continue                                    # off the window: it would be cut off
        if busy is not None and busy(spot):
            continue                                    # words or a picture there (a field's label)
        # A few pixels over a neighbour's edge hide nothing of it.
        if any(_hits(spot, (o[0] + 4, o[1] + 4, o[2] - 4, o[3] - 4)) for o in others):
            continue
        if any(_hits(spot, p) for p in placed):
            continue
        return spot
    x = max(0, min(left, width - w))
    y = max(0, min(top, height - h))
    return (x, y, x + w, y + h)


def front_bounds(frame):
    """The window in front as a rectangle on this screenshot, a little inside its frame, or None."""
    if sys.platform != "win32":
        return None
    try:
        from .act.mapping import Mapping
        from .winplatform import foreground_hwnd, window_rect

        r = window_rect(foreground_hwnd())
        if not r:
            return None
        m = Mapping.for_frame(frame)
        a, b = m.to_shot(int(r[0]) + 8, int(r[1]) + 8), m.to_shot(int(r[2]) - 9, int(r[3]) - 9)
        if a is None or b is None:
            return None
        return (a[0], a[1], b[0], b[1])
    except Exception:
        return None


def draw(frame, numbered: list[Numbered], bounds=None):
    """The same screenshot with a small numbered badge at each control's top-left corner."""
    from PIL import Image, ImageDraw, ImageFont

    if not numbered:
        return frame
    img = Image.open(BytesIO(frame.jpeg)).convert("RGB")
    d = ImageDraw.Draw(img)
    try:
        font = ImageFont.load_default(size=13)
    except TypeError:                                   # Pillow < 10.1
        font = ImageFont.load_default()
    from PIL import ImageStat

    clean = img.convert("L")

    def busy(spot, most: float = 0.02) -> bool:
        # Flat background only: a badge on a field's label hid its letters. A thin grey line (a divider,
        # a button's own soft edge) is not words: the spot's outer pixel is left out and only strong
        # contrast counts.
        hist = clean.crop((spot[0] + 1, spot[1] + 1, spot[2] - 1, spot[3] - 1)).histogram()
        total = sum(hist) or 1
        mode = max(range(256), key=hist.__getitem__)
        off = sum(n for v, n in enumerate(hist) if abs(v - mode) > 70)
        return off / total > most

    placed: list[tuple[int, int, int, int]] = []
    for c in numbered:
        d.rectangle(c.box, outline=(107, 77, 255), width=1)
    for c in numbered:
        label = str(c.n)
        w = int(d.textlength(label, font=font)) + 8
        spot = _badge_spot(c.box, w, BADGE_H, frame.width, frame.height,
                           [o.box for o in numbered if o is not c], placed, bounds=bounds, busy=busy, role=c.role)
        placed.append(spot)
        d.rounded_rectangle(spot, radius=5, fill=(107, 77, 255))
        d.text((spot[0] + 4, spot[1] + 1), label, fill=(255, 255, 255), font=font)
    buf = BytesIO()
    img.save(buf, "JPEG", quality=88)
    import dataclasses

    return dataclasses.replace(frame, jpeg=buf.getvalue())


def describe(numbered: list[Numbered]) -> str:
    """One line per control for the planner. Names are what the app calls them, never contents."""
    if not numbered:
        return ""
    rows = "; ".join(f'#{c.n} {c.role}' + (f' "{c.name}"' if c.name else "") for c in numbered)
    return ("\nNumbered controls in the window in front (violet badges in the screenshot): " + rows +
            ".\nClick one by its number, e.g. `click #3`: that lands exactly on it. Use coordinates only for "
            "things that have no number.")


# ---- the page itself: jump to a named part, hand it the keyboard, read its address ----
# Freefall's live `find` looks in the accessibility tree before any model, and Opensky scrolls
# without a model call (both MIT). Probed on a real PC in Chrome: a heading that is off screen
# is found by name in ~350 ms and ScrollItemPattern.ScrollIntoView brings it up in 1-3 ms; with
# a model, "scroll down to the History section" took 9-60 s and ended at the wrong place 2 of 3.
P_ARIA_ROLE, P_LOCALIZED = 30101, 30004
EDIT, SCROLL_ITEM, VALUE = 50004, 10017, 10002
DESCENDANTS, IGNORE_CASE = 4, 1


def _document(a, hwnd):
    root = a.ElementFromHandle(hwnd)
    return root, root.FindFirst(DESCENDANTS, a.CreatePropertyCondition(P_TYPE, DOCUMENT))


last_box: tuple[int, int, int, int] | None = None   # screen pixels of the last part brought up


def _note_box(e) -> None:
    """Where the part is once on screen, for the brief glow round it (pointer overlay)."""
    import time

    global last_box
    last_box = None
    for _ in range(6):                       # Chrome reports the new place a few ms after the scroll
        try:
            r = e.CurrentBoundingRectangle
            box = (int(r.left), int(r.top), int(r.right), int(r.bottom))
        except Exception:
            return
        if box[2] > box[0] and box[3] > box[1] and not e.CurrentIsOffscreen:
            last_box = box
            return
        time.sleep(0.02)


def _reveal(hwnd: int, name: str) -> str:
    from . import uia

    a, U = uia._state["uia"], uia._state["U"]
    _root, doc = _document(a, hwnd)
    if not doc:
        return ""
    try:
        cond = a.CreatePropertyConditionEx(P_NAME, name, IGNORE_CASE)
    except Exception:
        cond = a.CreatePropertyCondition(P_NAME, name)
    hits = doc.FindAll(DESCENDANTS, cond)
    picks = [hits.GetElement(i) for i in range(min(hits.Length, 40))]

    def rank(e) -> int:                      # a heading first, then a link, then anything with that name
        try:
            if str(e.GetCurrentPropertyValue(P_ARIA_ROLE) or "") == "heading" or e.CurrentLocalizedControlType == "heading":
                return 0
            return 1 if e.CurrentControlType == 50005 else 2
        except Exception:
            return 3

    for e in sorted(picks, key=rank):
        try:
            if e.CurrentIsPassword:
                continue
            pattern = e.GetCurrentPattern(SCROLL_ITEM)
            if not pattern:
                continue
            pattern.QueryInterface(U.IUIAutomationScrollItemPattern).ScrollIntoView()
            _note_box(e)
            return " ".join(str(e.CurrentName or name).split())[:60]
        except Exception:
            continue
    return ""


def _focus_page(hwnd: int) -> bool:
    """Hand the keyboard to the page when it is in the browser's own bar. Live: Chrome opens
    with the keyboard in the address bar, 21 spoken "scroll down" pressed Page Down there,
    nothing moved, and the bar said "Scrolled down." each time."""
    from . import uia

    a = uia._state["uia"]
    _root, doc = _document(a, hwnd)
    if not doc:
        return False
    walker = a.RawViewWalker
    el = a.GetFocusedElement()
    for _ in range(MAX_DEPTH * 2):
        if not el:
            break
        if el.CurrentControlType == DOCUMENT:
            return False                      # already in the page (maybe in one of its boxes): leave it
        el = walker.GetParentElement(el)
    doc.SetFocus()
    return True


def _address(hwnd: int) -> str:
    from . import uia

    a, U = uia._state["uia"], uia._state["U"]
    root, doc = _document(a, hwnd)
    if not doc:
        return ""
    edits = root.FindAll(DESCENDANTS, a.CreatePropertyCondition(P_TYPE, EDIT))
    walker = a.RawViewWalker
    for i in range(min(edits.Length, 30)):
        e = edits.GetElement(i)
        try:
            up, inside = e, False
            for _ in range(MAX_DEPTH * 2):
                up = walker.GetParentElement(up)
                if not up:
                    break
                if up.CurrentControlType == DOCUMENT:
                    inside = True
                    break
            if inside or e.CurrentIsPassword:
                continue                      # a box of the page, not the browser's address bar
            return str(e.GetCurrentPattern(VALUE).QueryInterface(U.IUIAutomationValuePattern).CurrentValue or "")
        except Exception:
            continue
    return ""


def _on_front(fn, *args, budget_s: float = 2.0, default=None):
    if sys.platform != "win32":
        return default
    from . import uia
    from .winplatform import foreground_hwnd

    try:
        hwnd = foreground_hwnd()
        if not hwnd:
            return default
        uia.warm()
        return uia._pool.submit(fn, hwnd, *args).result(timeout=budget_s)
    except Exception:
        return default


def reveal(name: str) -> str:
    """Scroll the named heading, link or control of the page in front into view, with no model.
    Returns its name as the page has it, or "" when there is no such thing (never raises)."""
    name = " ".join(name.split())
    return _on_front(_reveal, name, budget_s=4.0, default="") if name else ""


def focus_page() -> bool:
    return bool(_on_front(_focus_page, budget_s=1.0, default=False))


def page_address() -> str:
    """The address of the page in front ("" when not a browser or not known). It stays on this
    computer: callers only compare it with an earlier one."""
    return _on_front(_address, budget_s=0.6, default="") or ""
