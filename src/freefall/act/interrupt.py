"""Listen-only input watch: real user input interrupts the agent, Esc x2 kills.

macOS: a listen-only CGEvent tap. Windows: low-level keyboard and mouse hooks
(WH_KEYBOARD_LL / WH_MOUSE_LL) that only observe and always pass events on.
Pen and touch arrive as mouse messages too, so they also count as user input.


The tap never modifies or blocks events (kCGEventTapOptionListenOnly). Our own
injected events carry OUR_TAG and are ignored. Needs Input Monitoring
permission; without it the tap cannot be created and we warn instead.
"""
from __future__ import annotations

import sys
import threading
import time
from typing import Callable

from ..safety.killswitch import KillSwitch
from .quartz import OUR_TAG

ESC_KEYCODE = 53  # macOS kVK_Escape; Windows Esc is reported as this too
VK_ESCAPE = 0x1B


class UserInputMonitor:
    def __init__(
        self,
        killswitch: KillSwitch,
        on_user_input: Callable[[str], None] | None = None,
        on_kill: Callable[[], None] | None = None,
    ):
        self.killswitch = killswitch
        self.on_user_input = on_user_input
        self.on_kill = on_kill
        self.last_user_input: float | None = None  # time.monotonic
        self.user_events = 0
        self.error: str | None = None
        self._loop = None
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()

    # Exposed for tests: feed a synthetic event description.
    def handle(self, kind: str, keycode: int | None, tagged: bool, now: float | None = None) -> None:
        if tagged:
            return
        now = time.monotonic() if now is None else now
        if kind == "key_down" and keycode == ESC_KEYCODE:
            if self.killswitch.on_escape(now) and self.on_kill:
                self.on_kill()
                return
        self.last_user_input = now
        self.user_events += 1
        if self.on_user_input:
            self.on_user_input(kind)

    def idle_for(self) -> float:
        if self.last_user_input is None:
            return float("inf")
        return time.monotonic() - self.last_user_input

    def _run(self) -> None:
        if sys.platform == "win32":
            self._run_win32()
            return
        try:
            import Quartz as Q
        except Exception as exc:
            self.error = f"pyobjc Quartz unavailable: {exc}"
            self._ready.set()
            return
        kinds = {
            Q.kCGEventKeyDown: "key_down",
            Q.kCGEventLeftMouseDown: "mouse_down",
            Q.kCGEventRightMouseDown: "mouse_down",
            Q.kCGEventOtherMouseDown: "mouse_down",
            Q.kCGEventScrollWheel: "scroll",
            Q.kCGEventMouseMoved: "mouse_move",
            Q.kCGEventLeftMouseDragged: "mouse_drag",
        }
        mask = 0
        for t in kinds:
            mask |= Q.CGEventMaskBit(t)
        holder: dict = {}

        def callback(proxy, etype, event, refcon):
            if etype in (Q.kCGEventTapDisabledByTimeout, Q.kCGEventTapDisabledByUserInput):
                if holder.get("tap") is not None:
                    Q.CGEventTapEnable(holder["tap"], True)
                return event
            kind = kinds.get(etype)
            if kind:
                tagged = Q.CGEventGetIntegerValueField(event, Q.kCGEventSourceUserData) == OUR_TAG
                keycode = (
                    Q.CGEventGetIntegerValueField(event, Q.kCGKeyboardEventKeycode) if kind == "key_down" else None
                )
                try:
                    self.handle(kind, keycode, tagged)
                except Exception:
                    pass
            return event

        tap = Q.CGEventTapCreate(
            Q.kCGSessionEventTap, Q.kCGHeadInsertEventTap, Q.kCGEventTapOptionListenOnly, mask, callback, None
        )
        if tap is None:
            self.error = "could not create event tap (grant Input Monitoring to your terminal app)"
            self._ready.set()
            return
        holder["tap"] = tap
        src = Q.CFMachPortCreateRunLoopSource(None, tap, 0)
        self._loop = Q.CFRunLoopGetCurrent()
        Q.CFRunLoopAddSource(self._loop, src, Q.kCFRunLoopCommonModes)
        Q.CGEventTapEnable(tap, True)
        self._ready.set()
        Q.CFRunLoopRun()

    def start(self) -> "UserInputMonitor":
        self._thread = threading.Thread(target=self._run, name="freefall-input-tap", daemon=True)
        self._thread.start()
        self._ready.wait(2.0)
        return self

    def _run_win32(self) -> None:
        import ctypes
        from ctypes import wintypes

        WH_KEYBOARD_LL, WH_MOUSE_LL = 13, 14
        WM_QUIT = 0x0012
        key_downs = {0x0100, 0x0104}  # WM_KEYDOWN, WM_SYSKEYDOWN
        mouse_kinds = {0x0200: "mouse_move", 0x0201: "mouse_down", 0x0204: "mouse_down", 0x0207: "mouse_down",
                       0x020A: "scroll", 0x020E: "scroll"}
        ULONG_PTR = ctypes.c_size_t
        LRESULT = ctypes.c_ssize_t

        class KBDLLHOOKSTRUCT(ctypes.Structure):
            _fields_ = [("vkCode", wintypes.DWORD), ("scanCode", wintypes.DWORD), ("flags", wintypes.DWORD),
                        ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]

        class MSLLHOOKSTRUCT(ctypes.Structure):
            _fields_ = [("pt", wintypes.POINT), ("mouseData", wintypes.DWORD), ("flags", wintypes.DWORD),
                        ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]

        HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        user32.SetWindowsHookExW.argtypes = (ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD)
        user32.SetWindowsHookExW.restype = wintypes.HHOOK
        user32.CallNextHookEx.argtypes = (wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
        user32.CallNextHookEx.restype = LRESULT
        user32.UnhookWindowsHookEx.argtypes = (wintypes.HHOOK,)

        def on_key(n_code, w_param, l_param):
            if n_code == 0 and w_param in key_downs:
                k = ctypes.cast(l_param, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                try:
                    self.handle("key_down", ESC_KEYCODE if k.vkCode == VK_ESCAPE else int(k.vkCode) + 0x10000,
                                k.dwExtraInfo == OUR_TAG)
                except Exception:
                    pass
            return user32.CallNextHookEx(None, n_code, w_param, l_param)

        def on_mouse(n_code, w_param, l_param):
            kind = mouse_kinds.get(w_param)
            if n_code == 0 and kind:
                m = ctypes.cast(l_param, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
                try:
                    self.handle(kind, None, m.dwExtraInfo == OUR_TAG)
                except Exception:
                    pass
            return user32.CallNextHookEx(None, n_code, w_param, l_param)

        # Keep the callbacks alive for the hook's lifetime.
        self._win_procs = (HOOKPROC(on_key), HOOKPROC(on_mouse))
        kernel32.GetModuleHandleW.argtypes = (wintypes.LPCWSTR,)
        kernel32.GetModuleHandleW.restype = wintypes.HMODULE
        hmod = kernel32.GetModuleHandleW(None)
        kb = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._win_procs[0], hmod, 0)
        ms = user32.SetWindowsHookExW(WH_MOUSE_LL, self._win_procs[1], hmod, 0)
        if not kb or not ms:
            self.error = f"could not install the Windows input hooks (error {ctypes.get_last_error()})"
            for h in (kb, ms):
                if h:
                    user32.UnhookWindowsHookEx(h)
            self._ready.set()
            return
        self._win_thread_id = kernel32.GetCurrentThreadId()
        self._win_quit = WM_QUIT
        self._ready.set()
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        user32.UnhookWindowsHookEx(kb)
        user32.UnhookWindowsHookEx(ms)

    def stop(self) -> None:
        tid = getattr(self, "_win_thread_id", None)
        if tid:
            import ctypes

            ctypes.windll.user32.PostThreadMessageW(tid, self._win_quit, 0, 0)
            self._win_thread_id = None
            return
        if self._loop is not None:
            import Quartz as Q

            Q.CFRunLoopStop(self._loop)
            self._loop = None
