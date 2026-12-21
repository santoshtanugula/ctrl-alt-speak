import asyncio
import json
import sys

import pytest

from freefall import instant
from freefall.commands import Command, parse_line


def test_every_phrase_is_one_readable_key_press():
    for combo, reply in set(instant.PHRASES.values()):
        assert isinstance(parse_line("press " + combo), Command), combo
        assert reply.endswith(".")


def test_nothing_risky_is_instant():
    keys = {combo for combo, _ in instant.PHRASES.values()}
    for bad in ("enter", "return", "delete", "backspace", "ctrl+v", "ctrl+w", "alt+f4", "ctrl+enter", "ctrl+s"):
        assert bad not in keys
    for said in ("send it", "delete this", "close the tab", "paste", "press enter", "forward", "submit",
                 "scroll down and click Buy", "copy the total into the sheet", ""):
        assert instant.match(said) is None, said


def test_plain_speech_matches():
    assert instant.match("Scroll down.") == (["press pagedown"], "Scrolled down.")
    assert instant.match("Could you go back, please?") == (["press alt+left"], "Went back.")
    assert instant.match("next tab") == (["press ctrl+tab"], "Next tab.")


def test_counts():
    assert instant.match("scroll down twice")[0] == ["press pagedown"] * 2
    assert instant.match("scroll down 5 times")[0] == ["press pagedown"] * 5
    assert instant.match("select all three times") is None      # a count makes no sense there
    assert instant.match("refresh twice") is None


def test_run_takes_the_instant_path_without_a_model(tmp_path, monkeypatch, capsys):
    from freefall import cli

    monkeypatch.setenv("FREEFALL_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("FREEFALL_ONLY_WINDOWS", raising=False)

    def boom(*a, **k):
        raise AssertionError("a model was asked")

    monkeypatch.setattr("freefall.providers.get_provider", boom)
    result = tmp_path / "r.json"
    code = cli.main(["run", "--text", "scroll down twice", "--provider", "fake:x", "--result-file", str(result),
                     "--runs-dir", str(tmp_path / "runs")]) if _has(cli, "--runs-dir") else None
    if code is None:
        code = cli.main(["run", "--text", "scroll down twice", "--provider", "fake:x", "--result-file", str(result)])
    assert code == 0
    data = json.loads(result.read_text(encoding="utf-8"))
    assert data["status"] == "done" and data["said"] == ["Scrolled down 2 times."] and data["turns"] == 0
    text = capsys.readouterr().out
    assert "no model call" in text and "dry-run" in text


def _has(cli, flag):
    import inspect

    return flag in inspect.getsource(cli)


def test_count_is_in_the_reply():
    assert instant.match("scroll down 3 times")[1] == "Scrolled down 3 times."


def test_press_now_dry_run():
    assert instant.press_now("next tab", live=False) == "Next tab."
    assert instant.press_now("send the mail", live=False) is None


def test_never_look_app_in_front_is_left_alone(monkeypatch):
    import freefall.winplatform as wp

    monkeypatch.setattr(wp, "is_windows", lambda: True)
    monkeypatch.setattr(wp, "foreground_window", lambda: ("Chat", "whatsapp"))
    pressed = []
    monkeypatch.setattr(wp, "make_live_backend", lambda: pressed.append(1))
    assert instant.blocked_front(["whatsapp"])
    assert instant.press_now("scroll down", live=True, never_look=["whatsapp"]) == instant.BLOCKED_REPLY
    assert pressed == []
    monkeypatch.setattr(wp, "foreground_window", lambda: ("Inbox", "chrome"))
    assert not instant.blocked_front(["whatsapp"])


def test_jump_names():
    from freefall.instant import jump_name
    assert jump_name("scroll down to the History section") == "history"
    assert jump_name("Go to demographics.") is None         # could be a site to open
    assert jump_name("Go to the demographics section.") == "demographics"
    assert jump_name("jump to the see also part please") == "see also"
    assert jump_name("scroll to the top") is None           # a key press already does that
    assert jump_name("go to wikipedia and search for cats and open it") is None
    assert jump_name("scroll down") is None
    assert jump_name("jumped to demographics.") == "demographics"
    assert jump_name("scrolled down to the history section") == "history"
