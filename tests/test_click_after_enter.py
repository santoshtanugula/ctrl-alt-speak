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


def _note(dy):
    """A note: title box, a label and a body box; Enter in the title pushes everything below down."""
    def draw(d):
        d.rectangle((60, 60, 700, 100), outline="black", width=2)               # title field
        d.text((60, 120 + dy), "Body", fill="black")
        d.rectangle((60, 140 + dy, 700, 600 + dy), outline="black", width=2)   # body field
    return jpeg(draw)


def _sheet(row):
    def draw(d):
        for r in range(8):
            for c in range(4):
                d.rectangle((60 + c * 120, 60 + r * 30, 180 + c * 120, 90 + r * 30), outline="gray")
        d.text((70, 68), "4800", fill="black")
        d.rectangle((180, 60 + row * 30, 300, 90 + row * 30), outline="green", width=3)   # selected cell
    return jpeg(draw)


def test_a_layout_that_slid_is_a_change():
    # the click aimed at the body's top; after Enter the title row grew and the body moved 72 px
    assert not spot_unchanged(frame(_note(0)), frame(_note(72)), 300, 160)


def test_a_selection_moving_one_cell_is_not():
    assert spot_unchanged(frame(_sheet(0)), frame(_sheet(1)), 240, 105)


def _after_enter_pushes(brain, backend, data):
    """Once Enter has gone out, the screen shows a new picture."""
    real = brain.executor.execute

    async def execute(cmd, f):
        res = await real(cmd, f)
        if cmd.verb == "press":
            old = brain.ring.newest()
            new = Frame(data, old.width, old.height, brain.clock.now() + 1.0, display=old.display)
            brain.ring.push(new)
        return res

    brain.executor.execute = execute


def test_next_cell_is_clicked_in_the_same_turn():
    brain, backend = live(['click 100 100\ntype "4800"\npress enter\nclick 100 130\ntype "2600"\ndone "ok"\n'],
                          max_turns=1, enter_click_after_s=0.05)
    brain.foreground = lambda: ("Sheet", "pythonw")
    brain.front_id = lambda: 7
    _after_enter_pushes(brain, backend, brain.ring.newest().jpeg)   # same picture: nothing moved
    asyncio.run(brain.run("fill the column"))
    assert typed(backend) == ["4800", "2600"] and enters(backend) == 1
    assert not any("Stopped before click" in f for f in brain.feedback)


def test_click_still_waits_when_another_window_came_up():
    brain, backend = live(['click 100 100\ntype "x"\npress enter\nclick 100 130\n', "done\n"], max_turns=1, enter_click_after_s=0.05)
    brain.foreground = lambda: ("Sheet", "pythonw")
    seen_ids = []

    def front_id():                                 # another window takes the front once Enter is out
        seen_ids.append(1)
        return 8 if any(e.kind == "key_down" and e.key == "return" for e in backend.posted) else 7

    brain.front_id = front_id
    _after_enter_pushes(brain, backend, brain.ring.newest().jpeg)
    asyncio.run(brain.run("t"))
    assert sum(1 for e in backend.posted if e.kind == "mouse_down") == 1
    assert any("Stopped before click" in f for f in brain.feedback)


def test_click_still_waits_when_the_spot_changed():
    brain, backend = live(['click 100 100\ntype "x"\npress enter\nclick 100 130\n', "done\n"], max_turns=1, enter_click_after_s=0.05)
    brain.foreground = lambda: ("Sheet", "pythonw")
    brain.front_id = lambda: 7
    _after_enter_pushes(brain, backend, jpeg(lambda d: d.rectangle((0, 0, 600, 400), fill="black")))
    asyncio.run(brain.run("t"))
    assert sum(1 for e in backend.posted if e.kind == "mouse_down") == 1
    assert any("Stopped before click" in f for f in brain.feedback)


def test_click_after_enter_looks_at_a_late_enough_picture():
    brain, backend = live(['click 100 100\ntype "1"\npress enter\nclick 100 130\ntype "2"\ndone "ok"\n'],
                          max_turns=1, enter_click_after_s=0.3)
    brain.foreground = lambda: ("Sheet", "pythonw")
    brain.front_id = lambda: 7
    seen = []

    async def go():
        async def camera():                       # a picture every 50 ms, like the capturer
            while True:
                old = brain.ring.newest()
                brain.ring.push(Frame(old.jpeg, old.width, old.height, brain.clock.now(), display=old.display))
                await asyncio.sleep(0.05)

        cam = asyncio.create_task(camera())
        real = brain.executor.execute

        async def execute(cmd, f):
            if cmd.verb == "click":
                seen.append(brain.clock.now())
            return await real(cmd, f)

        brain.executor.execute = execute
        await brain.run("t")
        cam.cancel()

    asyncio.run(go())
    assert typed(backend) == ["1", "2"]
    assert len(seen) == 2 and 0.3 <= seen[1] - seen[0] < 1.5
