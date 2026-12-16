"""Filling cells one by one (click, type, Enter) went one cell per turn: 4-10 turns where
typing the same values with newlines took one. A click after Enter may now go on when the
same window is in front and the spot it aims at looks as it did."""
import asyncio
import io

from PIL import Image, ImageDraw

from freefall.brain.loop import spot_unchanged
from freefall.types import Frame
from test_focus_guard import enters, live, typed


def jpeg(draw=None, size=(1280, 831)):
    im = Image.new("RGB", size, "white")
    if draw:
        draw(ImageDraw.Draw(im))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=90)
    return buf.getvalue()


def frame(data, t=0.0, size=(1280, 831)):
    return Frame(data, size[0], size[1], t)


def test_spot_unchanged_small_vs_big_change():
    a = jpeg()
    border = jpeg(lambda d: d.rectangle((90, 120, 200, 140), outline="green", width=2))   # a selection box moved
    dialog = jpeg(lambda d: d.rectangle((40, 40, 400, 300), fill="gray"))                 # something opened over it
    assert spot_unchanged(frame(a), frame(border), 100, 130)
    assert not spot_unchanged(frame(a), frame(dialog), 100, 130)
    assert not spot_unchanged(frame(a), frame(jpeg(size=(1000, 800)), size=(1000, 800)), 100, 130)
    assert not spot_unchanged(frame(a), frame(a), None, 130)


def _after_enter_pushes(brain, backend, data):
    """Once Enter has gone out, the screen shows a new picture."""
    real = brain.executor.execute

    async def execute(cmd, f):
        res = await real(cmd, f)
        if cmd.verb == "press":
            old = brain.ring.newest()
            new = Frame(data, old.width, old.height, brain.clock.now() + 0.001, display=old.display)
            brain.ring.push(new)
        return res

    brain.executor.execute = execute


def test_next_cell_is_clicked_in_the_same_turn():
    brain, backend = live(['click 100 100\ntype "4800"\npress enter\nclick 100 130\ntype "2600"\ndone "ok"\n'],
                          max_turns=1)
    brain.foreground = lambda: ("Sheet", "pythonw")
    brain.front_id = lambda: 7
    _after_enter_pushes(brain, backend, brain.ring.newest().jpeg)   # same picture: nothing moved
    asyncio.run(brain.run("fill the column"))
    assert typed(backend) == ["4800", "2600"] and enters(backend) == 1
    assert not any("Stopped before click" in f for f in brain.feedback)


def test_click_still_waits_when_another_window_came_up():
    brain, backend = live(['click 100 100\ntype "x"\npress enter\nclick 100 130\n', "done\n"], max_turns=1)
    brain.foreground = lambda: ("Sheet", "pythonw")
    ids = iter([7] + [8] * 50)
    brain.front_id = lambda: next(ids)
    _after_enter_pushes(brain, backend, brain.ring.newest().jpeg)
    asyncio.run(brain.run("t"))
    assert sum(1 for e in backend.posted if e.kind == "mouse_down") == 1
    assert any("Stopped before click" in f for f in brain.feedback)


def test_click_still_waits_when_the_spot_changed():
    brain, backend = live(['click 100 100\ntype "x"\npress enter\nclick 100 130\n', "done\n"], max_turns=1)
    brain.foreground = lambda: ("Sheet", "pythonw")
    brain.front_id = lambda: 7
    _after_enter_pushes(brain, backend, jpeg(lambda d: d.rectangle((0, 0, 600, 400), fill="black")))
    asyncio.run(brain.run("t"))
    assert sum(1 for e in backend.posted if e.kind == "mouse_down") == 1
    assert any("Stopped before click" in f for f in brain.feedback)
