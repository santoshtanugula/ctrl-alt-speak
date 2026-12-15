"""The floating icon's brain (no window needed) and, on Windows, the real window."""
import asyncio
import sys

import pytest

from freefall import orb
from freefall.audio.wake import WakeWords
from test_wake import FakeTask, Script, mic


def setup(*lines, phrases=None):
    wake = WakeWords()
    wake.add("chotu")
    views, tasks, started = [], [], []

    def runner(command):
        started.append(command)
        tasks.append(FakeTask())
        return tasks[-1]

    c = orb.Controller(wake, Script(*lines), lambda: mic(*range(phrases or len(lines))), runner, views.append,
                       heard_show_s=0.01, poll_s=0.01)
    return c, views, tasks, started


async def drive(c, seconds=0.3, start=True, during=None):
    run = asyncio.create_task(c.run(start))
    await asyncio.sleep(0.05)
    if during:
        await during()
    for _ in range(300):
        await asyncio.sleep(0.01)
        if c._listening is not None and c._listening.done():
            break
    await asyncio.sleep(seconds)
    c.quit()
    await run


def states(views):
    return [v.state for v in views]


def test_wake_word_and_command_go_listening_heard_working_then_back():
    c, views, tasks, started = setup("Chotu, open notepad")

    async def go():
        async def finish():
            for _ in range(400):
                await asyncio.sleep(0.01)
                if tasks:
                    tasks[0].ended = True
                    return
        await drive(c, during=finish)

    asyncio.run(go())
    assert started == ["open notepad"]
    s = states(views)
    assert s[:3] == [orb.LISTENING, orb.HEARD, orb.WORKING] and orb.LISTENING in s[3:]
    assert any("open notepad" in v.caption for v in views if v.state == orb.HEARD)
    assert any(v.caption == "Done." for v in views)


def test_spoken_stop_ends_the_task_and_other_talk_does_not_start_one():
    c, views, tasks, started = setup("Chotu, open notepad", "what a nice day", "stop")
    asyncio.run(drive(c))
    assert started == ["open notepad"] and tasks[0].ended
    assert any(v.caption == "Stopped." for v in views)


def test_tap_while_working_stops_and_tap_again_sleeps_and_wakes():
    c, views, tasks, started = setup("Chotu, open notepad")

    async def go():
        async def taps():
            for _ in range(400):
                await asyncio.sleep(0.01)
                if c.state == orb.WORKING:
                    break
            c._tap()                                    # working -> stopped
            assert tasks[0].ended and c.state != orb.WORKING
            c.sleep()
            assert c.state == orb.ASLEEP and c._listening is None   # microphone closed
            c._tap()
            assert c._listening is not None             # awake again
        await drive(c, during=taps)

    asyncio.run(go())
    assert started == ["open notepad"]


def test_wake_word_alone_asks_then_takes_the_next_phrase():
    c, views, tasks, started = setup("Chotu", "scroll down")
    asyncio.run(drive(c))
    assert started == ["scroll down"] and any(v.caption == "Yes?" for v in views)


def test_starts_asleep_when_asked_and_a_broken_microphone_is_shown():
    c, views, _, _ = setup()
    asyncio.run(drive(c, seconds=0.05, start=False))
    assert set(states(views)) == {orb.ASLEEP}

    def broken():
        raise RuntimeError("no microphone")

    wake = WakeWords()
    wake.add("chotu")
    views = []
    c = orb.Controller(wake, Script(), broken, lambda command: None, views.append)
    asyncio.run(drive(c, seconds=0.05))
    assert views[-1].state == orb.ASLEEP and any("Mic problem" in v.caption for v in views)


def test_place_is_remembered(tmp_path):
    assert orb.load_place(tmp_path / "orb.json") is None
    orb.save_place(120, 340, tmp_path / "orb.json")
    assert orb.load_place(tmp_path / "orb.json") == (120, 340)


@pytest.mark.skipif(sys.platform != "win32", reason="real windows")
def test_real_icon_stays_on_top_and_never_takes_the_keyboard(tmp_path):
    import ctypes
    import subprocess
    import time
    from pathlib import Path

    pytest.importorskip("tkinter")
    from freefall import winplatform as wp

    pyw = Path(sys.executable).with_name("pythonw.exe")
    exe = str(pyw if pyw.exists() else sys.executable)
    pad = subprocess.Popen([exe, "-m", "freefall", "testpad", "--seconds", "40", "--focus", "--out", str(tmp_path / "p.txt")])
    icon = None
    try:
        until = time.time() + 20
        while time.time() < until and (wp.foreground_window() or ("", ""))[0] != "Ctrl+Alt+Speak test pad":
            time.sleep(0.2)
            wp.focus_window("Ctrl+Alt+Speak test pad")
        assert (wp.foreground_window() or ("", ""))[0] == "Ctrl+Alt+Speak test pad"
        icon = subprocess.Popen([exe, "-m", "freefall", "orb", "--demo", "--seconds", "8"])
        u = ctypes.windll.user32
        u.FindWindowW.restype = ctypes.c_void_p
        u.GetWindowLongW.argtypes = (ctypes.c_void_p, ctypes.c_int)
        hwnd = None
        until = time.time() + 15
        while time.time() < until and not hwnd:
            hwnd = u.FindWindowW(None, orb.Icon.TITLE)
            time.sleep(0.2)
        assert hwnd, "the icon window never appeared"
        time.sleep(1.5)                                   # let it draw a few states
        ex = u.GetWindowLongW(hwnd, -20)
        assert ex & 0x8, "not always on top"              # WS_EX_TOPMOST
        assert ex & 0x08000000, "could take the keyboard"  # WS_EX_NOACTIVATE
        assert (wp.foreground_window() or ("", ""))[0] == "Ctrl+Alt+Speak test pad"   # the pad kept the keyboard
        assert orb.Icon.TITLE not in wp.window_titles(50)  # not offered to the model as a window to switch to
        assert icon.wait(20) == 0
    finally:
        pad.kill()
        if icon and icon.poll() is None:
            icon.kill()
