"""Live input injection on Windows with SendInput. Only used with --live.

Every event we send carries OUR_TAG in dwExtraInfo, so the low-level hooks in
`interrupt_win.py` can tell agent input from the user's own input (the same
trick the macOS backend plays with kCGEventSourceUserData).

Coordinates: the process is per-monitor DPI aware (see `winplatform.py`), so
the global space is physical pixels of the virtual desktop. Absolute mouse
moves are normalised to 0..65535 over the whole virtual desktop.

The pure parts (key table, coordinate maths, building INPUT records) take no
Windows API, so they are unit tested on any OS.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Callable

from .events import OSEvent

OUR_TAG = 0x05C7D1FE  # same marker value as the macOS backend

# --- Win32 constants -------------------------------------------------------
INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x1000
MOUSEEVENTF_VIRTUALDESK = 0x4000
MOUSEEVENTF_ABSOLUTE = 0x8000

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

WHEEL_DELTA = 120

BUTTON_FLAGS = {
    "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
    "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
    "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
}

# Canonical key names (see keys.py) -> Windows virtual-key codes.
# Mac names map to their Windows counterparts: cmd -> Ctrl is the usual
# expectation for shortcuts (cmd+c means copy), and win is reachable as "super".
VK: dict[str, int] = {
    **{chr(c): c - 32 for c in range(ord("a"), ord("z") + 1)},  # 'a' -> 0x41
    **{str(d): 0x30 + d for d in range(10)},
    "=": 0xBB, "-": 0xBD, "]": 0xDD, "[": 0xDB, "'": 0xDE, ";": 0xBA, "\\": 0xDC, ",": 0xBC,
    "/": 0xBF, ".": 0xBE, "`": 0xC0,
    "return": 0x0D, "tab": 0x09, "space": 0x20, "delete": 0x08, "escape": 0x1B,
    "forwarddelete": 0x2E, "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22,
    "left": 0x25, "right": 0x27, "down": 0x28, "up": 0x26, "help": 0x2F, "capslock": 0x14,
    **{f"f{n}": 0x6F + n for n in range(1, 13)},
    "volumeup": 0xAF, "volumedown": 0xAE, "mute": 0xAD,
    "cmd": 0x11, "windows": 0x5B, "shift": 0x10, "option": 0x12, "control": 0x11, "fn": 0x00,
    "rightcmd": 0xA3, "rightshift": 0xA1, "rightoption": 0xA5, "rightcontrol": 0xA3,
}
# Keys that need KEYEVENTF_EXTENDEDKEY to be read correctly.
EXTENDED = {"forwarddelete", "home", "end", "pageup", "pagedown", "left", "right", "down", "up",
            "rightcmd", "rightcontrol", "rightoption", "windows"}

VK_ESCAPE = 0x1B


@dataclass(frozen=True)
class VirtualDesktop:
    """Bounding box of all monitors, physical pixels."""

    x: int
    y: int
    width: int
    height: int

    def normalise(self, gx: float, gy: float) -> tuple[int, int]:
        """Global pixel -> SendInput absolute 0..65535 over the virtual desktop."""
        w = max(self.width - 1, 1)
        h = max(self.height - 1, 1)
        nx = round((gx - self.x) * 65535 / w)
        ny = round((gy - self.y) * 65535 / h)
        return min(max(nx, 0), 65535), min(max(ny, 0), 65535)


def vk_for(key: str) -> int:
    code = VK.get(key)
    if code is None or code == 0:
        raise ValueError(f"key {key!r} has no Windows key code")
    return code


def plan_inputs(e: OSEvent, desk: VirtualDesktop) -> list[tuple]:
    """OSEvent -> list of abstract INPUT records (pure, testable).

    ("mouse", dx, dy, mouseData, flags) or ("key", vk, scan, flags).
    """
    if e.kind in {"mouse_move", "mouse_drag", "mouse_down", "mouse_up"}:
        out: list[tuple] = []
        if e.x is not None and e.y is not None:
            nx, ny = desk.normalise(e.x, e.y)
            out.append(("mouse", nx, ny, 0, MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK))
        if e.kind in {"mouse_down", "mouse_up"}:
            down, up = BUTTON_FLAGS[e.button]
            out.append(("mouse", 0, 0, 0, down if e.kind == "mouse_down" else up))
        return out
    if e.kind == "scroll":
        out = []
        if e.x is not None and e.y is not None:
            nx, ny = desk.normalise(e.x, e.y)
            out.append(("mouse", nx, ny, 0, MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK))
        # events.py uses macOS line units: negative dy = scroll down. Windows
        # wheel: negative = toward the user (down). Same sign. Horizontal: macOS
        # positive = left, Windows HWHEEL positive = right, so flip.
        if e.dy:
            out.append(("mouse", 0, 0, int(e.dy) * WHEEL_DELTA, MOUSEEVENTF_WHEEL))
        if e.dx:
            out.append(("mouse", 0, 0, -int(e.dx) * WHEEL_DELTA, MOUSEEVENTF_HWHEEL))
        return out
    if e.kind in {"key_down", "key_up"}:
        vk = vk_for(e.key)
        flags = KEYEVENTF_KEYUP if e.kind == "key_up" else 0
        if e.key in EXTENDED:
            flags |= KEYEVENTF_EXTENDEDKEY
        return [("key", vk, 0, flags)]
    if e.kind == "unicode":
        out = []
        units = (e.text or "").encode("utf-16-le")
        for i in range(0, len(units), 2):
            code = int.from_bytes(units[i : i + 2], "little")
            if code == 0x0A or code == 0x0D:  # newline: press Enter, not a unicode char
                out.append(("key", 0x0D, 0, 0))
                out.append(("key", 0x0D, 0, KEYEVENTF_KEYUP))
                continue
            out.append(("key", 0, code, KEYEVENTF_UNICODE))
            out.append(("key", 0, code, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP))
        return out
    raise ValueError(f"unknown event kind {e.kind}")


class Win32Backend:
    """Posts OSEvents with SendInput. `sender` is injectable for tests."""

    name = "sendinput"

    def __init__(self, sender: Callable[[list[tuple]], int] | None = None,
                 desktop: Callable[[], VirtualDesktop] | None = None) -> None:
        if sender is None or desktop is None:
            from .. import winplatform

            winplatform.ensure_dpi_aware()
            sender = sender or _SendInputSender()
            desktop = desktop or winplatform.virtual_desktop
        self._send = sender
        self._desktop = desktop

    def post(self, e: OSEvent) -> None:
        if e.kind == "sleep":
            time.sleep(e.ms / 1000.0)
            return
        records = plan_inputs(e, self._desktop())
        if not records:
            return
        sent = self._send(records)
        if sent != len(records):
            raise OSError(f"SendInput sent {sent} of {len(records)} events (blocked by another app or an admin window?)")
        if e.kind == "unicode":
            time.sleep(0.004)


class _SendInputSender:
    """ctypes bridge to user32.SendInput. Windows only."""

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes

        ULONG_PTR = ctypes.c_size_t

        class MOUSEINPUT(ctypes.Structure):
            _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                        ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]

        class KEYBDINPUT(ctypes.Structure):
            _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                        ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]

        class HARDWAREINPUT(ctypes.Structure):
            _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]

        class _U(ctypes.Union):
            _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]

        class INPUT(ctypes.Structure):
            _anonymous_ = ("u",)
            _fields_ = [("type", wintypes.DWORD), ("u", _U)]

        self._ctypes = ctypes
        self._INPUT = INPUT
        self._user32 = ctypes.WinDLL("user32", use_last_error=True)
        self._user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
        self._user32.SendInput.restype = wintypes.UINT

    def __call__(self, records: list[tuple]) -> int:
        arr = (self._INPUT * len(records))()
        for i, r in enumerate(records):
            if r[0] == "mouse":
                _, dx, dy, data, flags = r
                arr[i].type = INPUT_MOUSE
                arr[i].mi.dx, arr[i].mi.dy = dx, dy
                arr[i].mi.mouseData = data & 0xFFFFFFFF
                arr[i].mi.dwFlags = flags
                arr[i].mi.dwExtraInfo = OUR_TAG
            else:
                _, vk, scan, flags = r
                arr[i].type = INPUT_KEYBOARD
                arr[i].ki.wVk, arr[i].ki.wScan = vk, scan
                arr[i].ki.dwFlags = flags
                arr[i].ki.dwExtraInfo = OUR_TAG
        return int(self._user32.SendInput(len(records), arr, self._ctypes.sizeof(self._INPUT)))
