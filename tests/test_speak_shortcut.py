"""Talking back, the one-click shortcut, and the answer shown on the icon."""
import asyncio
import json
from pathlib import Path

import sys

import pytest

from freefall import orb, shortcut
from freefall.speak import Speaker, tidy
from test_brain import make
from test_orb import drive, setup


class Voice:
    def __init__(self):
        self.lines, self.waited = [], 0

    def Speak(self, text, flags):
        self.lines.append((text, flags))

    def WaitUntilDone(self, ms):
        self.waited = ms


def test_lines_are_tidied_spoken_without_waiting_and_not_repeated():
    v = Voice()
    s = Speaker(v)
    s.say("  Opening   `Notepad` now  ")
    s.say("Opening Notepad now")
    s.say("")
    assert v.lines == [("Opening Notepad now", 1)]      # 1 = keep working while it talks
    s.finish(3)
    assert v.waited == 3000
    assert len(tidy("word " * 200)) <= 300
    Speaker(voice=False if False else None)             # no engine off Windows: must not raise


def test_a_task_speaks_its_say_lines():
    brain, provider, backend, _ = make(['say "The total is 42."\ndone "ok"\n'])
    heard = []
    brain.on_say = heard.append
    asyncio.run(brain.run("what is the total"))
    assert heard == ["The total is 42."]


class Shell:
    def __init__(self, root):
        self.root, self.made = root, []

    def SpecialFolders(self, name):
        (self.root / name).mkdir(exist_ok=True)
        return str(self.root / name)

    def CreateShortcut(self, path):
        outer = self

        class Link:
            def Save(self):
                outer.made.append(self)
                Path(path).write_text("lnk")

        return Link()


def test_shortcut_goes_on_desktop_and_start_menu_and_can_be_removed(tmp_path):
    shell = Shell(tmp_path)
    paths = shortcut.install(live=False, shell=shell)
    assert [p.name for p in paths] == ["Ctrl+Alt+Speak.lnk"] * 2 and all(p.exists() for p in paths)
    link = shell.made[0]
    assert link.Arguments == "-m freefall orb" and "practice" in link.Description
    assert Path(link.IconLocation).exists() and Path(link.WorkingDirectory).is_dir()
    assert shortcut.install(live=True, shell=shell) and shell.made[-1].Arguments.endswith("--live")
    assert len(shortcut.install(remove=True, shell=shell)) == 2 and not any(p.exists() for p in paths)
    assert shortcut.install(remove=True, shell=shell) == []


def test_start_with_windows_is_opt_in_and_goes_away_again(tmp_path):
    shell = Shell(tmp_path)
    assert len(shortcut.install(shell=shell)) == 2
    paths = shortcut.install(shell=shell, startup=True)
    assert len(paths) == 3 and all(p.exists() for p in paths)
    assert len(shortcut.install(shell=shell)) == 2 and not paths[-1].exists()   # asked again without it: gone
    shortcut.install(shell=shell, startup=True)
    assert len(shortcut.install(remove=True, shell=shell)) == 3


def test_the_icon_shows_the_answer_when_a_task_ends(tmp_path):
    c, views, tasks, started = setup("Chotu, what is the total")
    result = tmp_path / "r.json"
    result.write_text(json.dumps({"status": "done", "summary": "ok", "said": ["The total is 42."]}))

    async def go():
        async def finish():
            for _ in range(400):
                await asyncio.sleep(0.01)
                if tasks:
                    tasks[0].result_file = result
                    tasks[0].ended = True
                    return
        await drive(c, during=finish)

    asyncio.run(go())
    assert any(v.caption == "The total is 42." for v in views) and not result.exists()


def test_a_failed_task_says_so_plainly(tmp_path):
    c, _, _, _ = setup()
    f = tmp_path / "r.json"
    f.write_text(json.dumps({"status": "error", "error": "HTTP 402"}))
    task = type("T", (), {"result_file": f})()
    assert c.outcome(task) == "That did not work."
    assert c.outcome(type("T", (), {})()) == "Done."


@pytest.mark.skipif(sys.platform != "win32", reason="real Windows shortcut and voice")
def test_a_real_shortcut_can_be_made_and_read_back(tmp_path):
    shell = shortcut.real_shell()
    path = tmp_path / "Ctrl+Alt+Speak.lnk"
    program, folder = shortcut.target()
    shortcut.make_link(shell, path, program, shortcut.arguments(True), folder, "test")
    assert path.exists() and path.stat().st_size > 100
    back = shortcut.read_link(shell, path)
    assert back["target"].lower() == program.lower() and back["arguments"] == "-m freefall orb --live"


@pytest.mark.skipif(sys.platform != "win32", reason="real Windows shortcut and voice")
def test_windows_own_voice_is_found():
    from freefall.speak import Speaker

    s = Speaker()
    assert s.works
    s.voice.Volume = 0
    s.say("ready")
    s.finish(5)
