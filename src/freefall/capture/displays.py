"""Display enumeration and cursor position: Quartz on macOS, user32 on Windows."""
from __future__ import annotations

import sys

from ..types import DisplayGeometry


def _quartz():
    import Quartz  # noqa: N813

    return Quartz


def list_displays() -> list[DisplayGeometry]:
    if sys.platform == "win32":
        from ..winplatform import list_displays as _win_list

        return _win_list()
    Q = _quartz()
    err, ids, count = Q.CGGetActiveDisplayList(16, None, None)
    if err:
        return []
    main = Q.CGMainDisplayID()
    out = []
    for did in list(ids)[:count]:
        b = Q.CGDisplayBounds(did)
        mode = Q.CGDisplayCopyDisplayMode(did)
        scale = 1.0
        if mode is not None and Q.CGDisplayModeGetWidth(mode):
            scale = Q.CGDisplayModeGetPixelWidth(mode) / Q.CGDisplayModeGetWidth(mode)
        out.append(
            DisplayGeometry(
                display_id=int(did),
                x=float(b.origin.x),
                y=float(b.origin.y),
                width_pt=float(b.size.width),
                height_pt=float(b.size.height),
                scale=float(scale),
                is_main=int(did) == int(main),
            )
        )
    out.sort(key=lambda d: (not d.is_main, d.x, d.y))
    return out


def cursor_position() -> tuple[float, float]:
    if sys.platform == "win32":
        from ..winplatform import cursor_position as _win_cursor

        return _win_cursor()
    Q = _quartz()
    p = Q.CGEventGetLocation(Q.CGEventCreate(None))
    return float(p.x), float(p.y)


def display_at(x: float, y: float, displays: list[DisplayGeometry] | None = None) -> DisplayGeometry | None:
    for d in displays or list_displays():
        if d.x <= x < d.x + d.width_pt and d.y <= y < d.y + d.height_pt:
            return d
    return None


def pick_display(index: int = 0) -> DisplayGeometry:
    """index 0 = the display the user is on (Windows: the window in front; else under the
    cursor); 1..N = sorted list (main first)."""
    displays = list_displays()
    if not displays:
        raise RuntimeError("no active display: the screen is asleep or locked, wake it and retry")
    if index > 0:
        return displays[min(index, len(displays)) - 1]
    if sys.platform == "win32":
        # The screen the user is working on is the one with the window in
        # front, not wherever the mouse was left (a real run watched an empty
        # second screen while the app sat on the main one).
        from ..winplatform import foreground_center

        centre = foreground_center()
        if centre and (d := display_at(centre[0], centre[1], displays)):
            return d
    x, y = cursor_position()
    return display_at(x, y, displays) or displays[0]
