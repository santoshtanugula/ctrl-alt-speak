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
    assert all("Standing instructions the user saved in Ctrl+Alt+Speak's own settings" in c and "British English" in c
               for c in seen)
    assert steps[0] == ("type", 1)


def test_a_click_that_changes_nothing_is_reported_once():
    from types import SimpleNamespace

    from freefall.commands import parse_line

    brain, backend = live(['done "ok"\n'])
    cmd = parse_line("click 10 10")
    before = SimpleNamespace(jpeg=b"same", t=1.0)
    for after, told in ((SimpleNamespace(jpeg=b"same", t=2.0), True),      # exactly the same picture
                        (SimpleNamespace(jpeg=b"caret", t=2.0), False),    # anything changed: stay quiet
                        (before, False)):                                  # no newer picture: stay quiet
        brain.feedback.clear()
        brain._click_probe, brain._last_dispatch_t = (cmd, before), 1.5
        brain.ring = SimpleNamespace(newest=lambda a=after: a)
        brain._note_dead_click()
        assert any("changed nothing on screen" in f for f in brain.feedback) is told
        assert brain._click_probe is None


def test_saying_done_again_and_again_gets_a_firmer_answer():
    from test_brain import make

    brain, provider, backend, _ = make(['done "a"\n', 'done "b"\n', 'done "c"\n'], dry_run=False,
                                       early_done_threshold=None, replan_check=False,
                                       app_response_timeout_s=0.01)
    brain.foreground = lambda: ("pad", "pythonw")

    async def never(questions, **kw):
        from freefall.decide.base import Answer
        return [Answer(name="step_done", kind="predicate", probability=0.0)]

    brain._decide = never
    seen = _spy(brain)
    asyncio.run(brain.run("t"))
    assert any("Saying done again will not help" in c for c in seen)


def test_a_blinking_text_cursor_is_not_a_change_but_a_click_into_a_field_is():
    import io

    from PIL import Image, ImageDraw

    from freefall.brain.loop import Brain

    def shot(*rects):
        img = Image.new("RGB", (400, 300), "white")
        d = ImageDraw.Draw(img)
        d.rectangle((20, 20, 380, 60), outline="black")
        for r in rects:
            d.rectangle(r, fill="black")
        out = io.BytesIO()
        img.save(out, "JPEG", quality=70)
        return out.getvalue()

    plain, caret, button = shot(), shot((100, 30, 101, 50)), shot((200, 200, 300, 240))
    same = Brain._nothing_changed
    assert same(plain, plain, 250, 220)
    assert same(plain, caret, 250, 220)          # cursor blinked far from the click: nothing happened
    assert not same(plain, caret, 100, 40)       # the click put the cursor there: it worked
    assert not same(plain, button, 250, 220)     # something real changed


def test_a_spot_dead_twice_is_not_clicked_a_third_time_and_is_shown_up_close():
    # Live: one dead spot on a row of radio buttons was clicked 9 to 13 times in a row.
    from types import SimpleNamespace

    from freefall.commands import parse_line

    brain, backend = live(['done "ok"\n'])
    brain.run_reset = None
    before = SimpleNamespace(jpeg=b"same", t=1.0)
    for x in (100, 104):
        cmd = parse_line(f"click {x} 200")
        brain._click_probe, brain._last_dispatch_t = (cmd, before), 1.5
        brain.ring = SimpleNamespace(newest=lambda: SimpleNamespace(jpeg=b"same", t=2.0))
        brain._note_dead_click()
    assert brain._dead_spots == [[100, 200, 2]] and brain._zoom_at == (104, 200)


def test_spot_closeup_marks_the_click_in_model_numbers():
    import io

    from PIL import Image

    from freefall.brain.listruler import spot_closeup
    from freefall.commands import NORM1000, PIXELS
    from freefall.types import Frame

    buf = io.BytesIO()
    Image.new("RGB", (1280, 832), (240, 240, 240)).save(buf, "JPEG")
    f = Frame(buf.getvalue(), 1280, 832, 0.0)
    pic, note = spot_closeup(f, 735, 481, PIXELS)
    assert "735 481" in note and pic.width > 700
    pic, note = spot_closeup(f, 1279, 831, NORM1000)        # at the corner: still a full close-up
    assert "999 999" in note and pic.width > 700


def test_words_said_just_as_it_finishes_keep_the_task_going():
    brain, backend = live(['type "Monday"\ndone "ok"\n', 'press ctrl+a\ntype "Tuesday"\ndone "ok"\n'])
    brain.foreground = lambda: ("pad", "pythonw")
    said = [[], ["no, make it Tuesday"]]
    brain.take_words = lambda: said.pop(0) if said else []
    result = asyncio.run(brain.run("type Monday"))
    assert result.status == "done"
    assert typed(backend)[-1] == "Tuesday"


def test_a_spoken_answer_is_done_on_the_second_done_without_typing_it():
    brain, backend = live(['say "It is 5 pm."\ndone "answered"\n', 'done "answered"\n', 'type "It is 5 pm."\n'])
    brain.foreground = lambda: ("pad", "pythonw")
    brain.cfg.verify_done = True

    async def never(summary):
        return 0.0
    brain._verify_done = never
    result = asyncio.run(brain.run("what time is it"))
    assert result.status == "done" and typed(backend) == []


def test_captions_name_windows_and_buttons_the_way_a_person_would():
    d = taskwire.describe
    assert d("click", "click 10 20", "Mail · Tinbird - Google Chrome") == "Clicking in Mail"
    assert d("type", 'type "x"', "notes.txt - Notepad") == "Typing in Notepad"
    assert d("focus", "focus applicationframehost") == "Switching to the app"
    assert d("click", "click #17", "Mail · Tinbird - Google Chrome", "Send") == "Clicking Send"
    assert d("type", 'type "x"', "Quarterly planning notes for the whole team and more - Google Chrome").endswith("…")
