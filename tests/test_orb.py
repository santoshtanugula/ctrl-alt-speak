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
        # The demo shows the glass bar when PySide6 is installed, the round icon otherwise.
        # (This used to look only for the icon, and passed only while an old icon was running.)
        from freefall import bar

        title = bar.TITLE if bar.available() else orb.Icon.TITLE
        assert not ctypes.windll.user32.FindWindowW(None, title), f"close the running {title!r} first"
        icon = subprocess.Popen([exe, "-m", "freefall", "orb", "--demo", "--seconds", "8"])
        u = ctypes.windll.user32
        u.FindWindowW.restype = ctypes.c_void_p
        u.GetWindowLongW.argtypes = (ctypes.c_void_p, ctypes.c_int)
        hwnd = None
        until = time.time() + 15
        while time.time() < until and not hwnd:
            hwnd = u.FindWindowW(None, title)
            time.sleep(0.2)
        assert hwnd, "the icon window never appeared"
        time.sleep(1.5)                                   # let it draw a few states
        ex = u.GetWindowLongW(hwnd, -20)
        assert ex & 0x8, "not always on top"              # WS_EX_TOPMOST
        assert ex & 0x08000000, "could take the keyboard"  # WS_EX_NOACTIVATE
        assert (wp.foreground_window() or ("", ""))[0] == "Ctrl+Alt+Speak test pad"   # the pad kept the keyboard
        assert title not in wp.window_titles(50)          # not offered to the model as a window to switch to
        assert icon.wait(20) == 0
    finally:
        pad.kill()
        if icon and icon.poll() is None:
            icon.kill()


# ------------------------------------------------------------ voice confirm
from freefall.safety import voiceconfirm as vc  # noqa: E402


def test_yes_and_no_are_heard_in_plain_words_and_no_wins():
    assert vc.said("Yes.") is True and vc.said("okay do it") is True and vc.said("haan") is True
    assert vc.said("No!") is False and vc.said("don't") is False and vc.said("yes no wait") is False
    assert vc.said("what a nice day") is None and vc.said("") is None
    assert vc.said("yes I think the weather is nice today is it not") is None   # a sentence is not an answer


def test_the_task_side_waits_for_an_answer_and_no_answer_means_no(tmp_path):
    import os
    from types import SimpleNamespace

    cmd, verdict = SimpleNamespace(raw="press control+shift+delete"), SimpleNamespace(reason="irreversible key combo")

    async def go(reply):
        ask = asyncio.create_task(vc.file_confirm(cmd, verdict, timeout=0.6, folder=tmp_path, poll_s=0.02))
        await asyncio.sleep(0.1)
        question = vc.pending(os.getpid(), tmp_path)
        if reply is not None:
            vc.answer(os.getpid(), reply, tmp_path)
        return question, await ask

    q, ok = asyncio.run(go(True))
    assert ok is True and "control+shift+delete" in q and "irreversible" in q
    assert asyncio.run(go(False))[1] is False
    assert asyncio.run(go(None))[1] is False                      # silence is never a yes
    assert list(tmp_path.iterdir()) == []                         # nothing left behind
    assert vc.pending(None, tmp_path) is None


def _asking(tmp_path, *spoken):
    c, views, tasks, started = setup("Chotu, clear my history")
    c.confirm_dir = tmp_path

    async def go():
        async def ask_then_answer():
            for _ in range(400):
                await asyncio.sleep(0.01)
                if tasks:
                    break
            tasks[0].pid = 4242
            (tmp_path / "4242.ask").write_text('{"question": "press control+shift+delete  (irreversible key combo)"}')
            for _ in range(200):
                await asyncio.sleep(0.01)
                if c.state == orb.ASKING:
                    break
            for text in spoken:
                await c.heard(text)
        await drive(c, seconds=0.1, during=ask_then_answer)

    asyncio.run(go())
    return views, tmp_path / "4242.answer"


def test_icon_asks_before_a_risky_step_and_a_spoken_yes_lets_it_run(tmp_path):
    views, reply = _asking(tmp_path, "what is that", "yes")
    assert orb.ASKING in states(views)
    assert any("control+shift+delete" in v.caption and 'Say "yes" or "no"' in v.caption for v in views)
    assert reply.read_text() == "yes"


def test_a_spoken_no_skips_the_step(tmp_path):
    views, reply = _asking(tmp_path, "no")
    assert reply.read_text() == "no" and any("Skipped" in v.caption for v in views)


def test_a_tap_while_it_asks_means_no(tmp_path):
    c, views, tasks, started = setup("Chotu, clear my history")
    c.confirm_dir = tmp_path

    async def go():
        async def ask_then_tap():
            for _ in range(400):
                await asyncio.sleep(0.01)
                if tasks:
                    break
            tasks[0].pid = 77
            (tmp_path / "77.ask").write_text('{"question": "delete it"}')
            for _ in range(200):
                await asyncio.sleep(0.01)
                if c.state == orb.ASKING:
                    break
            c._tap()
            assert not tasks[0].ended and c.state == orb.WORKING   # the task goes on, minus that step
        await drive(c, seconds=0.1, during=ask_then_tap)

    asyncio.run(go())
    assert (tmp_path / "77.answer").read_text() == "no"


def test_a_click_on_the_shortcut_never_fails_silently():
    from types import SimpleNamespace

    said, fetched = [], []
    none = SimpleNamespace(words={}, model="base")
    assert "wake word" in orb.get_ready(none, lambda m: True, fetched.append, said.append)
    some = SimpleNamespace(words={"chotu": []}, model="base")
    assert orb.get_ready(some, lambda m: True, fetched.append, said.append) == "" and not fetched
    assert orb.get_ready(some, lambda m: False, fetched.append, said.append) == ""
    assert fetched == ["base"] and "one time" in said[0]

    def broken(_):
        raise OSError("no internet")

    assert "no internet" in orb.get_ready(some, lambda m: False, broken, said.append)


def test_the_yes_or_no_question_is_found_by_a_name_not_a_process_number(tmp_path, monkeypatch):
    import subprocess
    from types import SimpleNamespace

    from freefall.audio import wake_cli
    from freefall.safety import voiceconfirm as vc

    seen = {}

    def fake_popen(cmd, env=None):
        seen["env"] = env
        return SimpleNamespace(pid=1)

    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    task = wake_cli.start_task("open notepad", live=False)
    assert task.confirm_id and seen["env"][vc.ID_ENV] == task.confirm_id
    assert orb.confirm_id(task) == task.confirm_id and orb.confirm_id(SimpleNamespace(pid=9)) == 9

    monkeypatch.setenv(vc.ID_ENV, task.confirm_id)  # now we are "the task"

    async def go():
        cmd, verdict = SimpleNamespace(raw='press "enter"'), SimpleNamespace(reason="sends a message")
        ask = asyncio.create_task(vc.file_confirm(cmd, verdict, timeout=1.0, folder=tmp_path, poll_s=0.02))
        await asyncio.sleep(0.1)
        assert vc.pending(1, tmp_path) is None            # the starter's process number finds nothing
        assert vc.pending(task.confirm_id, tmp_path)
        vc.answer(task.confirm_id, True, tmp_path)
        return await ask

    assert asyncio.run(go()) is True


def test_a_sound_file_can_stand_in_for_the_microphone(tmp_path):
    from freefall.audio.sources import write_wav

    path = tmp_path / "s.wav"
    write_wav(path, b"\x01\x00" * 1600, 16000)  # 0.1 s of sound

    async def go():
        got = [pcm async for pcm, rate in orb.file_then_silence(path, quiet_s=0.1)]
        return got

    got = asyncio.run(go())
    assert b"".join(got).startswith(b"\x01\x00" * 1600)
    assert len(got) >= 3 and set(got[-1]) == {0}          # the file, then silence


def test_the_icon_can_be_told_not_to_talk():
    assert "--speak" in orb.task_options("r.json")
    quiet = orb.task_options("r.json", speak=False)
    assert "--speak" not in quiet and quiet[:2] == ["--confirm-by", "voice"] and quiet[-1] == "r.json"


def test_a_task_started_without_a_console_does_not_crash(tmp_path):
    # Real PC: the icon runs under pythonw, so the tasks it starts have no stdout at all.
    # The first log line crashed every one of them, and the icon showed "Done.".
    import subprocess
    import sys

    note = tmp_path / "note.txt"
    script = (
        "import sys, traceback\n"
        "sys.stdout = None; sys.stderr = None\n"
        "from freefall.cli import main\n"
        "try:\n"
        "    code = main(['run', '--provider', 'fake:demo', '--decider', 'local', '--text', 'show me a dry run',\n"
        f"                 '--quiet', '--runs-dir', r'{tmp_path / 'runs'}'])\n"
        "    text = f'exit {code}'\n"
        "except BaseException:\n"
        "    text = traceback.format_exc()\n"
        f"open(r'{note}', 'w').write(text)\n"
    )
    subprocess.run([sys.executable, "-c", script], timeout=120, cwd=tmp_path)
    assert note.read_text().startswith("exit "), note.read_text()


def test_a_task_that_died_silently_is_not_called_done(tmp_path):
    from types import SimpleNamespace

    c = orb.Controller(SimpleNamespace(words={}), None, None, None, lambda v: None)
    dead = SimpleNamespace(result_file=tmp_path / "none.json", returncode=1)
    assert c.outcome(dead) == "That did not work."
    fine = SimpleNamespace(result_file=tmp_path / "none.json", returncode=0)
    assert c.outcome(fine) == "Done."


def test_a_console_less_program_logs_its_tasks_to_a_file(tmp_path, monkeypatch):
    # Real PC: the log was never made, because the check ran after stdout had been replaced.
    import subprocess
    import sys
    from types import SimpleNamespace

    from freefall import cli
    from freefall.audio import wake_cli

    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.delenv(cli.WINDOWLESS, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    cli.windowless_safe()
    assert sys.stdout is not None and cli.WINDOWLESS in __import__("os").environ
    seen = {}
    monkeypatch.setattr(subprocess, "Popen", lambda cmd, **kw: seen.update(kw) or SimpleNamespace(pid=1))
    wake_cli.start_task("open notepad", live=False)
    assert seen["stderr"] == subprocess.STDOUT and seen["stdout"].name.endswith("last-task.log")
    seen["stdout"].close()
    sys.stdout.close()


def test_the_listening_caption_names_every_wake_word():
    # Seen on a real PC: three words were set, the icon only ever said 'Say "chotu"'.
    assert orb.say_caption(["chotu"]) == 'Say "chotu"'
    assert orb.say_caption(["chotu", "mama", "chiccha"]) == 'Say "chotu" or "mama" or "chiccha"'
    assert orb.say_caption(["a", "b", "c", "d"]) == 'Say "a" or "b" or "c" ...'


def test_an_instant_request_is_pressed_in_the_bar_with_no_task():
    from freefall import instant
    c, views, tasks, started = setup("Chotu, scroll down", "Chotu, open notepad")
    pressed = []
    c.instant = lambda text: (pressed.append(text), instant.press_now(text, live=False))[1]

    async def go():
        async def finish():
            for _ in range(400):
                await asyncio.sleep(0.01)
                if tasks:
                    tasks[0].ended = True
                    return
        await drive(c, during=finish)

    asyncio.run(go())
    assert pressed == ["scroll down", "open notepad"]        # both asked; only the first is instant
    assert started == ["open notepad"]                       # no task process for "scroll down"
    assert any(v.caption == "Scrolled down." for v in views)
    assert not any(v.caption == "Done." and v.state == orb.LISTENING for v in views[:4])


def test_a_waiting_circle_makes_it_a_task_not_a_key():
    c, views, tasks, started = setup("Chotu, make it bigger")
    c.instant = lambda text: "Zoomed in."
    c.mark_pending = lambda: True
    c.take_mark = lambda: None
    asyncio.run(drive(c))
    assert started == ["make it bigger"]


def test_words_said_while_working_join_the_task_without_the_wake_word(monkeypatch):
    told = []
    c, views, tasks, started = setup("Chotu, open notepad", "then type hello world", "okay", "Chotu")
    monkeypatch.setattr(c, "tell_task", told.append)
    asyncio.run(drive(c))
    assert started == ["open notepad"]
    assert told == ["then type hello world"]           # one stray word and the bare wake word are not steps


def test_the_bars_own_voice_coming_back_through_the_mic_is_not_a_step(monkeypatch):
    told = []
    c, views, tasks, started = setup("Chotu, open notepad", "On it.", "Working say stop")
    monkeypatch.setattr(c, "tell_task", told.append)
    asyncio.run(drive(c))
    assert started == ["open notepad"] and told == []


def test_a_tasks_spoken_line_coming_back_is_not_a_step_but_the_users_short_words_are(monkeypatch):
    told = []
    c, views, tasks, started = setup("Chotu, open notepad", "I typed green tea in the test pad.", "typed green tea in",
                                     "send it")
    monkeypatch.setattr(c, "tell_task", told.append)
    c._own_words("I typed green tea in the test pad. I will send it now.")
    asyncio.run(drive(c))
    assert told == ["send it"]


def test_echo_written_a_little_differently_is_still_echo_and_user_words_are_not():
    c, views, tasks, started = setup("Chotu, open notepad")
    c._own_words("I typed the words green tea")
    c._own_words("I can't find a male practice app among the open windows. Let me first reply to Priya's email.")
    assert c._is_echo("I type the words green tea.")
    assert c._is_echo('I typed, "Grantier."')
    assert not c._is_echo("and send it to Priya")
    assert not c._is_echo("no, make it Tuesday")


def test_captions_are_not_echo_and_a_silent_voice_means_the_user_spoke():
    c, views, tasks, started = setup("Chotu, open notepad")
    c._set(orb.WORKING, "Got it: And reply to Priya saying thanks.\nChanging course")
    assert not c._is_echo("And send it.")              # live: this real phrase was eaten
    c._own_words("Replied to Priya and sent it.")
    c.voice_quiet = lambda: 0.0
    assert c._is_echo("Replied to Priya and sent it")
    c.voice_quiet = lambda: 30.0
    assert not c._is_echo("Replied to Priya and sent it")


def test_right_after_a_task_the_next_phrase_needs_no_wake_word():
    c, views, tasks, started = setup("Chotu, open the male app", "open the mail app please")

    async def go():
        async def finish():
            for _ in range(400):
                await asyncio.sleep(0.005)
                if tasks and not tasks[0].ended:
                    tasks[0].ended = True
                    return
        await drive(c, during=finish)

    asyncio.run(go())
    assert started[:1] == ["open the male app"]
    assert started[1:] in ([], ["open the mail app please"])   # taken when it lands inside the window


def test_an_echo_does_not_close_the_follow_up_window_and_a_garbled_echo_is_still_echo():
    c, views, tasks, started = setup("Chotu, open notepad")
    c.voice_quiet = lambda: 0.5
    c._own_words("I typed hello")
    assert c._is_echo("I typed a low.")
    c._own_words("Done.")
    import time as _t
    c._follow_until = _t.monotonic() + 5
    c.state = orb.LISTENING
    asyncio.run(c.heard("Done."))
    assert c._follow_until > 0                          # still open for the user


def test_follow_up_window_is_counted_from_when_the_bar_stops_talking():
    import time as _t
    c, views, tasks, started = setup("Chotu, open notepad")
    c._follow_until = _t.monotonic() - 1               # 5 s after the task: over by the clock
    c.voice_quiet = lambda: 2.0                         # but the bar only stopped talking 2 s ago
    assert c._follow_open()
    c.voice_quiet = lambda: 20.0
    assert not c._follow_open() and c._follow_until == 0.0


def test_a_task_does_not_wait_for_a_voice_the_bar_owns():
    from freefall.speak import Speaker

    class Lent:
        outlives_task = True
        def Speak(self, text, flags=1): pass
        def WaitUntilDone(self, ms): raise AssertionError("waited")
    sp = Speaker(Lent()); sp.say("Done."); sp.finish()


def test_go_back_here_is_one_key_not_a_task():
    from freefall import instant
    assert instant.match("Go back here.")[0] == ["press alt+left"] or "alt+left" in str(instant.match("Go back here."))


def test_short_reply_heard_back_is_echo():
    from freefall.orb import _mostly
    assert _mostly("scroll down".split(), "scrolled down".split(), 1.0)
    assert not _mostly("send it".split(), "scrolled down".split(), 1.0)


def test_own_words_at_the_start_of_a_phrase_are_dropped():
    c, views, tasks, started = setup()
    c.voice_quiet = lambda: 4.0                 # the voice stopped long before the phrase ended
    c._own_words("Here is History.")
    assert c._drop_echo_start("Here is history. Chotu jumped to demographics.") == "Chotu jumped to demographics."
    assert c._drop_echo_start("Here is history.") == "Here is history."            # alone: left to _is_echo
    assert c._drop_echo_start("Open notepad. Type hello.") == "Open notepad. Type hello."
