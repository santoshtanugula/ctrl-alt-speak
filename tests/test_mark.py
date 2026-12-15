"""Circle it and say it: the mark, what the model is told, and the icon's part."""
import asyncio
import json
import time

from freefall import mark, orb
from test_brain import make
from test_orb import drive, setup


def test_a_stroke_becomes_its_box_and_a_tap_a_small_box():
    assert mark.box_of([(100, 200), (300, 220), (280, 400), (90, 380)]) == (90, 200, 300, 400)
    assert mark.box_of([(500, 500), (503, 502)]) == (501 - 60, 501 - 60, 501 + 60, 501 + 60)
    assert mark.box_of([]) is None


def test_a_mark_is_used_once_and_only_while_fresh(tmp_path):
    path = tmp_path / "mark.json"
    mark.save((10, 20, 110, 220), path)
    assert mark.take(path) == (10, 20, 110, 220)
    assert mark.take(path) is None                      # never sticks to a later task
    path.write_text(json.dumps({"box": [1, 2, 30, 40], "t": time.time() - 600}))
    assert mark.take(path) is None and not path.exists()
    path.write_text("not json")
    assert mark.take(path) is None


def test_parse_command_line_box():
    assert mark.parse("10,20,110,220") == (10, 20, 110, 220)
    assert mark.parse("10,20,5,220") is None and mark.parse("a,b") is None and mark.parse(None) is None


def test_the_model_is_told_the_circle_in_screenshot_coordinates():
    # A 2000x1000 screen shown to the model as a 1000x500 screenshot.
    def to_shot(x, y):
        return int(x / 2), int(y / 2)

    line = mark.describe((400, 200, 800, 600), to_shot, 1000, 500)
    assert "from 200 100 to 400 300" in line and "centre 300 200" in line and "this, that, here" in line
    assert "from 200 200 to 400 600" in mark.describe((400, 200, 800, 600), to_shot, 1000, 500, grid=True)
    assert mark.describe((400, 200, 401, 201), to_shot, 1000, 500) is None      # nothing left of it
    assert mark.describe((0, 0, 10, 10), lambda x, y: None, 1000, 500) is None  # on another screen


def test_a_running_task_sees_the_circle_in_its_context():
    from test_brain import DISPLAY

    def context_with(marked):
        brain, provider, backend, _ = make(['done "ok"\n'])
        contexts = []
        stream = brain.provider.stream

        def spy(messages, **kw):
            contexts.append(str(messages[-1].content))
            return stream(messages, **kw)

        brain.provider.stream = spy
        brain.marked = marked
        asyncio.run(brain.run("what is this"))
        return contexts[0]

    on_screen = (int(DISPLAY.x + 100), int(DISPLAY.y + 100), int(DISPLAY.x + 400), int(DISPLAY.y + 300))
    assert "The user circled part of the screen" in context_with(on_screen)
    assert "circled" not in context_with(None)
    far = (int(DISPLAY.x + DISPLAY.width_pt + 5000), 0, int(DISPLAY.x + DISPLAY.width_pt + 5200), 200)
    assert "circled" not in context_with(far)            # a circle on another screen is not invented here


def test_double_tap_opens_the_circle_screen_and_the_next_command_carries_the_mark():
    c, views, tasks, started = setup("Chotu, what is this")
    opened, marks = [], [(5, 6, 70, 80)]
    c.marker = lambda: opened.append(1)
    c.take_mark = lambda: marks.pop() if marks else None
    got = []

    def runner(command, marked=None):
        got.append((command, marked))
        from test_wake import FakeTask

        tasks.append(FakeTask())
        return tasks[-1]

    c.runner = runner

    async def go():
        run = asyncio.create_task(c.run(False))
        await asyncio.sleep(0.02)
        c.start_mark()                                   # what a double-tap does
        assert opened == [1] and c._listening is not None    # it woke up to hear what to do
        await asyncio.sleep(0.6)
        c.quit()
        await run

    asyncio.run(go())
    assert got == [("what is this", (5, 6, 70, 80))]
    assert any("Circle it" in v.caption for v in views)


def test_saying_look_here_opens_the_circle_screen_instead_of_a_task():
    c, views, tasks, started = setup("Chotu, look here.")
    opened = []
    c.marker = lambda: opened.append(1)
    asyncio.run(drive(c, seconds=0.1))
    assert opened == [1] and started == []
