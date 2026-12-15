"""Windows port: pure parts run everywhere, Win32 smoke tests only on Windows."""
from __future__ import annotations

import os
import sys
import time

import pytest

from freefall.act.events import HeldState, OSEvent, plan_events
from freefall.act.keys import normalize_key, parse_combo
from freefall.act.win32input import (
    KEYEVENTF_EXTENDEDKEY,
    KEYEVENTF_KEYUP,
    KEYEVENTF_UNICODE,
    MOUSEEVENTF_ABSOLUTE,
    MOUSEEVENTF_HWHEEL,
    MOUSEEVENTF_LEFTDOWN,
    MOUSEEVENTF_LEFTUP,
    MOUSEEVENTF_MOVE,
    MOUSEEVENTF_VIRTUALDESK,
    MOUSEEVENTF_WHEEL,
    VK,
    VirtualDesktop,
    Win32Backend,
    plan_inputs,
    vk_for,
)
from freefall.brain.prompt import platform_prompt, SYSTEM_PROMPT
from freefall.commands import parse_line

# A 150% laptop (2880x1800 physical) with a 1920x1080 monitor to its left.
DESK = VirtualDesktop(-1920, 0, 1920 + 2880, 1800)
ABS = MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK


def test_normalise_corners_and_clamp():
    assert DESK.normalise(-1920, 0) == (0, 0)
    assert DESK.normalise(-1920 + DESK.width - 1, DESK.height - 1) == (65535, 65535)
    assert DESK.normalise(-5000, -10) == (0, 0)
    assert DESK.normalise(99999, 99999) == (65535, 65535)
    # primary monitor origin sits 40% across this desktop
    nx, ny = DESK.normalise(0, 0)
    assert abs(nx - round(1920 * 65535 / (DESK.width - 1))) <= 1 and ny == 0


def test_click_is_move_then_down_up():
    recs = plan_inputs(OSEvent("mouse_move", 100.0, 200.0), DESK)
    assert recs == [("mouse", *DESK.normalise(100, 200), 0, ABS)]
    down = plan_inputs(OSEvent("mouse_down", 100.0, 200.0, button="left"), DESK)
    assert down[-1] == ("mouse", 0, 0, 0, MOUSEEVENTF_LEFTDOWN)
    up = plan_inputs(OSEvent("mouse_up", None, None, button="left"), DESK)
    assert up == [("mouse", 0, 0, 0, MOUSEEVENTF_LEFTUP)]  # at the cursor: no move


def test_scroll_signs_match_windows_wheel():
    # events.py: negative dy = scroll down; Windows wheel negative = down.
    recs = plan_inputs(OSEvent("scroll", 10.0, 10.0, dx=0, dy=-3), DESK)
    assert recs[-1] == ("mouse", 0, 0, -360, MOUSEEVENTF_WHEEL)
    # events.py horizontal: positive = left; Windows HWHEEL positive = right.
    recs = plan_inputs(OSEvent("scroll", 10.0, 10.0, dx=2, dy=0), DESK)
    assert recs[-1] == ("mouse", 0, 0, -240, MOUSEEVENTF_HWHEEL)


def test_keys_extended_and_keyup():
    assert plan_inputs(OSEvent("key_down", key="a", keycode=0), DESK) == [("key", 0x41, 0, 0)]
    assert plan_inputs(OSEvent("key_up", key="left", keycode=123), DESK) == [
        ("key", 0x25, 0, KEYEVENTF_KEYUP | KEYEVENTF_EXTENDEDKEY)]


def test_cmd_means_ctrl_and_win_is_the_windows_key():
    assert vk_for("cmd") == 0x11 == vk_for("control")
    assert normalize_key("win") == "windows" and vk_for("windows") == 0x5B
    assert parse_combo("ctrl+shift+t") == ["control", "shift", "t"]
    assert parse_combo("win+d") == ["windows", "d"]


def test_every_named_key_has_a_windows_code():
    from freefall.act.keys import KEY_CODES

    missing = [k for k in KEY_CODES if k not in VK]
    assert missing == []
    with pytest.raises(ValueError):
        vk_for("fn")  # no Windows equivalent: refuse, never press something else


def test_unicode_typing_handles_emoji_and_newline():
    recs = plan_inputs(OSEvent("unicode", text="hi\n😀"), DESK)
    chars = [r for r in recs if r[3] & KEYEVENTF_UNICODE and not r[3] & KEYEVENTF_KEYUP]
    assert [r[2] for r in chars] == [ord("h"), ord("i"), 0xD83D, 0xDE00]  # emoji = surrogate pair
    enters = [r for r in recs if r[1] == 0x0D]
    assert len(enters) == 2  # Enter down + up for the newline


def test_backend_sends_each_event_and_reports_blocks():
    sent: list[list[tuple]] = []

    def sender(records):
        sent.append(records)
        return len(records)

    b = Win32Backend(sender=sender, desktop=lambda: DESK)
    cmd = parse_line("click 50 60")
    from freefall.act.mapping import Mapping

    for ev in plan_events(cmd, Mapping(100, 100, 0.0, 0.0, 2880.0, 1800.0), HeldState()):
        b.post(ev)
    flat = [r for batch in sent for r in batch]
    buttons = [r[4] for r in flat if r[4] in (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP)]
    assert buttons == [MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP]
    assert flat[0][4] == ABS  # moves there first

    blocked = Win32Backend(sender=lambda recs: 0, desktop=lambda: DESK)
    with pytest.raises(OSError, match="admin window"):
        blocked.post(OSEvent("key_down", key="a", keycode=0))


def test_windows_prompt_swaps_mac_wording():
    win = platform_prompt(SYSTEM_PROMPT, "win32")
    assert "macOS" not in win and "Spotlight" not in win and "cmd+" not in win
    assert "Windows computer" in win and "alt+tab" in win
    assert platform_prompt(SYSTEM_PROMPT, "darwin") == SYSTEM_PROMPT


def test_hook_events_follow_the_same_rules():
    from freefall.act.interrupt import ESC_KEYCODE, UserInputMonitor
    from freefall.act.win32input import OUR_TAG  # noqa: F401  same tag as macOS
    from freefall.safety import KillSwitch

    ks = KillSwitch()
    seen = []
    mon = UserInputMonitor(ks, on_user_input=seen.append)
    mon.handle("mouse_move", None, tagged=True, now=1.0)  # our own injected move: ignored
    assert seen == []
    mon.handle("mouse_down", None, tagged=False, now=1.1)  # pen tap or real click
    assert seen == ["mouse_down"]
    mon.handle("key_down", ESC_KEYCODE, tagged=False, now=2.0)
    mon.handle("key_down", ESC_KEYCODE, tagged=False, now=2.5)
    assert ks.stopped


# ---------------------------------------------------------------- Windows only
win_only = pytest.mark.skipif(sys.platform != "win32", reason="needs Windows")


@win_only
def test_win_displays_cursor_and_desktop():
    from freefall.capture.displays import cursor_position, list_displays
    from freefall.winplatform import ensure_dpi_aware, virtual_desktop

    assert ensure_dpi_aware() != "unaware"
    ds = list_displays()
    assert ds and ds[0].is_main
    desk = virtual_desktop()
    for d in ds:
        assert desk.x <= d.x and d.x + d.width_pt <= desk.x + desk.width
    x, y = cursor_position()
    assert desk.x <= x < desk.x + desk.width and desk.y <= y < desk.y + desk.height


@win_only
def test_win_capture_grabs_main_screen():
    from freefall.capture.backends import make_backend
    from freefall.capture.displays import pick_display

    img = make_backend("auto").grab(pick_display(1), 800)
    assert max(img.size) <= 800 and min(img.size) > 0


@win_only
def test_win_hooks_install_and_stop():
    from freefall.act.interrupt import UserInputMonitor
    from freefall.safety import KillSwitch

    mon = UserInputMonitor(KillSwitch()).start()
    assert mon.error is None
    mon.stop()


@win_only
@pytest.mark.skipif(os.environ.get("CAS_LIVE_INPUT_TEST") != "1",
                    reason="moves the real mouse: set CAS_LIVE_INPUT_TEST=1")
def test_win_sendinput_moves_the_real_cursor_and_hooks_ignore_it():
    from freefall.act.interrupt import UserInputMonitor
    from freefall.capture.displays import cursor_position, pick_display
    from freefall.safety import KillSwitch

    seen = []
    mon = UserInputMonitor(KillSwitch(), on_user_input=seen.append).start()
    d = pick_display(1)
    start = cursor_position()
    target = (d.x + d.width_pt / 2, d.y + d.height_pt / 2)
    b = Win32Backend()
    b.post(OSEvent("mouse_move", *target))
    time.sleep(0.2)
    x, y = cursor_position()
    b.post(OSEvent("mouse_move", *start))
    mon.stop()
    assert abs(x - target[0]) <= 2 and abs(y - target[1]) <= 2
    assert seen == [], "our own tagged move must not count as user input"


def test_dry_run_printout_shows_windows_keys(monkeypatch):
    from freefall.act.events import OSEvent

    monkeypatch.setattr(sys, "platform", "win32")
    assert OSEvent("key_down", key="windows", keycode=0x37, flags=0x100000).describe() == "key_down(windows=vk 0x5b)"
    assert OSEvent("key_down", key="return", keycode=0x24).describe() == "key_down(return=vk 0x0d)"


def test_windows_prompt_waits_after_start():
    from freefall.brain.prompt import platform_prompt, SYSTEM_PROMPT

    assert "press windows opens Start (then wait 500" in platform_prompt(SYSTEM_PROMPT, "win32")
def test_openrouter_error_keeps_upstream_reason():
    import json
    from freefall.providers._http import _safe_error_text

    body = json.dumps({"error": {"code": 502, "message": "Provider returned error",
                                 "metadata": {"provider_name": "Google", "raw": "Image too large"}},
                       "user_id": "user_made_up"}).encode()
    text = _safe_error_text(body)
    assert "Image too large" in text and "Google" in text and "user_made_up" not in text


def test_gate_knows_windows_shortcuts():
    from freefall.commands import parse_line
    from freefall.safety.gate import SafetyGate

    gate = SafetyGate()
    cmd = lambda line: parse_line(line, width=1000, height=500)
    # Harmless Windows shortcuts skip the (slow) model risk check...
    for line in ("press windows", "press windows+r", "press ctrl+n", "press alt+tab", "press ctrl+l"):
        assert gate.rule_check(cmd(line)) is None and not gate.needs_risk_check(cmd(line)), line
    # ...the ones that can lose work or send something never do.
    for line in ("press alt+f4", "press shift+delete", "press windows+l", "press ctrl+v"):
        assert gate.rule_check(cmd(line)).action == "confirm", line
    for line in ("press enter", "press ctrl+w", "press ctrl+s", 'type "hi"', "click 10 10"):
        assert gate.needs_risk_check(cmd(line)), line


@win_only
def test_real_windows_can_be_listed_focused_and_located(tmp_path):
    """Two real test pads: the one named is brought forward, never the other."""
    import subprocess
    import time
    from pathlib import Path

    pytest.importorskip("tkinter")
    from freefall import winplatform as wp
    from freefall.capture.displays import display_at, list_displays

    pyw = Path(sys.executable).with_name("pythonw.exe")
    exe = str(pyw if pyw.exists() else sys.executable)
    real = subprocess.Popen([exe, "-m", "freefall", "testpad", "--seconds", "40", "--out", str(tmp_path / "real.txt")])
    decoy = subprocess.Popen([exe, "-m", "freefall", "testpad", "--seconds", "40", "--focus", "--title", "Decoy pad",
                              "--out", str(tmp_path / "decoy.txt")])
    try:
        deadline = time.time() + 20
        while time.time() < deadline and not {"Ctrl+Alt+Speak test pad", "Decoy pad"} <= set(wp.window_titles()):
            time.sleep(0.2)
        titles = wp.window_titles()
        assert "Ctrl+Alt+Speak test pad" in titles and "Decoy pad" in titles, titles
        labels = wp.list_windows(50)  # what a model is shown: program names only, twins numbered
        me = wp._app_of(wp.find_window("Decoy pad"))
        assert me.startswith("python") and me in labels and f"{me} (2)" in labels, labels
        # our own titles never show; another app with "pad" in its name (Notepad) may be open
        assert not any("test pad" in l.lower() or "decoy" in l.lower() for l in labels), labels
        both = {wp.find_window(me), wp.find_window(f"{me} (2)")}
        assert both == {wp.find_window("Decoy pad"), wp.find_window("Ctrl+Alt+Speak test pad")}
        assert wp.find_window("Ctrl+Alt+Speak test pad") != wp.find_window("Decoy pad")
        assert wp.find_window("no such window 12345") is None and not wp.focus_window("no such window 12345")

        for want in ("Ctrl+Alt+Speak test pad", "Decoy pad", "Ctrl+Alt+Speak test pad"):
            wp.focus_window(want)
            until = time.time() + 5
            while time.time() < until and not wp.window_matches(want, wp.foreground_window()):
                time.sleep(0.05)
            front = wp.foreground_window()
            assert front is not None and front[0] == want, (want, front)
            assert front[1].startswith("python"), front
            # the switch must not leave the window in menu mode: there the next key is eaten
            time.sleep(0.1)
            assert not wp.in_menu_mode(wp.find_window(want)), want
        centre = wp.foreground_center()
        assert centre is not None and display_at(centre[0], centre[1], list_displays()) is not None
    finally:
        for p in (real, decoy):
            p.kill()


def test_the_alt_tap_never_opens_the_menu():
    # A bare Alt down+up opens the menu bar, and the menu then eats the next key: on a real PC
    # the first typed letter after every window switch was lost.
    from freefall.winplatform import ALT_TAP

    assert ALT_TAP[0] == (0x12, 0) and ALT_TAP[-1] == (0x12, 2)           # Alt down ... Alt up
    between = ALT_TAP[1:-1]
    assert between and all(vk != 0x12 for vk, _ in between)               # something in between
    assert [f for _, f in between] == [0, 2]                              # pressed and let go
