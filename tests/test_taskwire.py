"""Live status, words said mid-task, and the user's settings."""
import asyncio

from freefall import settings, taskwire
from test_focus_guard import live, typed


def test_status_round_trip(tmp_path):
    taskwire.write_status("abc", "Typing in Test pad", "Step 2", 2, folder=tmp_path)
    assert taskwire.read_status("abc", tmp_path)["title"] == "Typing in Test pad"
    assert taskwire.read_status("nope", tmp_path) is None


def test_words_are_given_once_and_in_order(tmp_path):
    reader = taskwire.WordsReader("t1", tmp_path)
    assert reader() == []
    assert taskwire.send_words("t1", "  no, the  other window ", tmp_path)
    assert not taskwire.send_words("t1", "   ", tmp_path)
    assert reader() == ["no, the other window"]
    assert reader() == []
    taskwire.send_words("t1", "also make it bold", tmp_path)
    assert reader() == ["also make it bold"]


def test_ids_cannot_leave_the_folder(tmp_path):
    taskwire.send_words("../../evil", "x", tmp_path)
    assert [p.parent for p in tmp_path.iterdir()] == [tmp_path]


def test_step_wording_never_shows_typed_text():
    assert taskwire.describe("type", 'type "my secret"', "Test pad") == "Typing in Test pad"
    assert taskwire.describe("press", "press ctrl+a") == "Pressing Ctrl+A"
    assert taskwire.describe("focus", 'focus "Test pad"') == "Switching to Test pad"
    assert "secret" not in taskwire.describe("type", 'type "secret"')


def test_settings_defaults_set_and_bad_values(tmp_path):
    path = tmp_path / "s.json"
    assert settings.load(path)["action_speed"] == "balanced"
    settings.set_value("action_speed", "fast", path)
    settings.set_value("instructions", "Always write British English.", path)
    got = settings.load(path)
    assert got["action_speed"] == "fast" and "British" in got["instructions"]
    assert settings.speed_overrides(got)["settle_quiet_s"] < 0.25
    for key, value in (("action_speed", "warp"), ("nope", "x")):
        try:
            settings.set_value(key, value, path)
        except ValueError:
            continue
        raise AssertionError("bad value accepted")
    path.write_text("{broken", encoding="utf-8")
    assert settings.load(path) == settings.DEFAULTS


def _spy(brain):
    seen = []
    orig = brain.provider.stream

    def spy(messages, **kw):
        seen.append(messages[-1].content)
        return orig(messages, **kw)

    brain.provider.stream = spy
    return seen


def test_words_said_mid_task_reach_the_next_turn_and_the_task():
    brain, backend = live(['type "hello"\n', 'type " world"\n', 'done "ok"\n'])
    brain.foreground = lambda: ("pad", "pythonw")
    said = [[], ["also add world"], []]
    brain.take_words = lambda: said.pop(0) if said else []
    seen = _spy(brain)
    result = asyncio.run(brain.run("type hello"))
    assert result.status == "done"
    assert "also add world" not in seen[0]
    assert "The user just said, while you were working: 'also add world'" in seen[1]
    assert "While you were working the user added: also add world" in brain.task
    assert "".join(typed(backend)) == "hello world"


def test_standing_instructions_go_with_every_turn_and_steps_are_reported():
    brain, backend = live(['type "hi"\n', 'done "ok"\n'])
    brain.foreground = lambda: ("pad", "pythonw")
    brain.standing = "Always write British English."
    steps = []
    brain.on_status = lambda cmd, front, n: steps.append((cmd.verb, n))
    seen = _spy(brain)
    asyncio.run(brain.run("t"))
    assert all("Standing instructions from the user" in c and "British English" in c for c in seen)
    assert steps[0] == ("type", 1)
