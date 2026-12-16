"""A planner on the 0-1000 grid sees only grid numbers: told "1280x720 px", Qwen wrote pixel
numbers on the grid in about 1 in 17 first turns, and its clicks landed off the windows."""
import asyncio
import io

from PIL import Image

from freefall.brain.prompt import build_context
from freefall.commands import NORM1000, PIXELS, parse_line
from freefall.decide.fake import FakeDecider
from freefall.safety.gate import SafetyGate
from freefall.types import DisplayGeometry, Frame


def frame():
    buf = io.BytesIO()
    Image.new("RGB", (1280, 720), (240, 240, 240)).save(buf, "JPEG")
    f = Frame(buf.getvalue(), 1280, 720, 1.5)
    f.display = DisplayGeometry(1, 0.0, 0.0, 1920.0, 1080.0, 1.0)
    return f


def ctx(space):
    return build_context(task="t", frame=frame(), turn=1, max_turns=5, held="none", confirmed=["click 500 500 left"],
                         feedback=[], space=space, cursor_px=(640, 360))


def test_grid_context_names_no_pixel_size():
    text = ctx(NORM1000)
    for leak in ("1280", "720", "1920", "1080", " px", " pt"):
        assert leak not in text, leak
    assert "Screenshot: 1000x1000 on your grid" in text and "Cursor at: 500 500" in text


def test_pixel_context_keeps_its_sizes():
    text = ctx(PIXELS)
    assert "Screenshot: 1280x720 px of display 1 (1920x1080 pt)" in text


def test_an_off_window_point_tells_a_grid_planner_about_the_grid():
    gate = SafetyGate(FakeDecider({}), live=True)
    gate.window_titles = frozenset({"Demo Mail"})
    gate.window_ok = lambda cmd, fr: False
    v = asyncio.run(gate.assess(parse_line("click 900 600"), frame(), "Task: t"))
    assert v.action == "deny" and "0-1000" not in v.reason
    gate.grid = True
    v = asyncio.run(gate.assess(parse_line("click 900 600"), frame(), "Task: t"))
    assert v.action == "deny" and "0-1000 across the whole picture" in v.reason
    v = asyncio.run(gate.assess(parse_line('type "hi"'), frame(), "Task: t"))
    assert "0-1000" not in v.reason          # typing has no point to re-read
