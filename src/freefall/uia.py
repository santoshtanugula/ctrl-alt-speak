"""The exact box of the control under a point, from Windows UI Automation.

Used by show-me mode so the ring fits the thing it rings. UI Automation lives on one worker
thread of its own (COM objects stay in the apartment that made them); warm() starts it early so
the first lookup does not pay the ~0.3 s set-up. A lookup that takes longer than its budget, or
that finds something too small, too big or not under the point, gives None and the caller falls
back to a plain ring.
"""
from __future__ import annotations

import sys
import time
from concurrent.futures import ThreadPoolExecutor

BUDGET_S = 0.05          # measured 2-15 ms warm on this PC; past 50 ms we skip it
MAX_SCREEN_SHARE = 0.25  # bigger than a quarter of the screen is a pane or a window, not a control
MIN_SIDE = 6

_pool: ThreadPoolExecutor | None = None
_state: dict = {}


def _init() -> None:
    import comtypes
    import comtypes.client

    comtypes.CoInitialize()
    comtypes.client.GetModule("UIAutomationCore.dll")
    from comtypes.gen import UIAutomationClient as U

    _state["U"] = U
    _state["uia"] = comtypes.client.CreateObject(U.CUIAutomation, interface=U.IUIAutomation)


def warm() -> None:
    global _pool
    if sys.platform != "win32" or _pool is not None:
        return
    _pool = ThreadPoolExecutor(1, thread_name_prefix="uia", initializer=_init)
    _pool.submit(lambda: None)


def _lookup(x: int, y: int) -> list[int] | None:
    if "uia" not in _state:
        return None
    el = _state["uia"].ElementFromPoint(_state["U"].tagPOINT(x, y))
    r = el.CurrentBoundingRectangle
    return [r.left, r.top, r.right, r.bottom]


def _name(x: int, y: int) -> str:
    if "uia" not in _state:
        return ""
    el = _state["uia"].ElementFromPoint(_state["U"].tagPOINT(x, y))
    return str(el.CurrentName or "")


def element_name(x: float, y: float, budget_s: float = BUDGET_S) -> str:
    """What the control under a point calls itself ("Send", "Delete"), or "" if not known
    in time. Stays on this PC: used only by the safety check, never sent to a model."""
    if sys.platform != "win32":
        return ""
    warm()
    try:
        return " ".join(_pool.submit(_name, int(x), int(y)).result(timeout=budget_s).split())[:80]
    except Exception:
        return ""


def screen_area() -> int:
    if sys.platform != "win32":
        return 1920 * 1080
    import ctypes

    m = ctypes.windll.user32.GetSystemMetrics
    return max(1, m(0) * m(1))


def plausible(box, x: float, y: float, area: int) -> bool:
    if not box:
        return False
    l, t, r, b = box
    w, h = r - l, b - t
    return (w >= MIN_SIDE and h >= MIN_SIDE and l <= x <= r and t <= y <= b
            and w * h <= MAX_SCREEN_SHARE * area)


def element_box(x: float, y: float, budget_s: float = BUDGET_S) -> tuple[list[int] | None, float]:
    """(box in physical screen pixels or None, milliseconds spent)."""
    t0 = time.perf_counter()
    if sys.platform != "win32":
        return None, 0.0
    warm()
    try:
        box = _pool.submit(_lookup, int(x), int(y)).result(timeout=budget_s)
    except Exception:
        box = None
    ms = (time.perf_counter() - t0) * 1000
    return (box if plausible(box, x, y, screen_area()) else None), ms
