"""Qwen writes X Y on its own 0-1000 scale part of the time, whatever it is told. Measured on
frames of our practice windows (20 targets x 3): asked for pixels on the 1280 x 720 frame,
47% of clicks landed in the target (x at 0.78 of the true point); shown the frame stretched
to 1000 x 1000 and read on the 0-1000 grid, 60 of 60 did (mean error 6.5 px)."""
import io

from PIL import Image

from freefall.commands import NORM1000, PIXELS, LineParser, model_space, wants_square
from freefall.types import Frame, square_picture


def frame(w=1280, h=720):
    b = io.BytesIO()
    Image.new("RGB", (w, h), (200, 200, 200)).save(b, "JPEG")
    return Frame(b.getvalue(), w, h, 1.5, seq=7, label="screen 1")


def test_qwen_planners_write_on_the_grid_and_get_a_square_picture():
    assert model_space("qwen/qwen4-35b-a3b") == NORM1000 and wants_square("qwen/qwen4-35b-a3b")
    assert model_space("google/gemini-3-flash") == NORM1000 and not wants_square("google/gemini-3-flash")
    assert model_space("anthropic/claude-x") == PIXELS and not wants_square("anthropic/claude-x")
    assert model_space("qwen2.5vl") == PIXELS and not wants_square("qwen/qwen2.5-vl-72b-instruct")


def test_the_square_picture_keeps_the_frame_facts_and_is_1000_by_1000():
    f = frame()
    sq = square_picture(f)
    assert (sq.width, sq.height) == (1000, 1000) and Image.open(io.BytesIO(sq.jpeg)).size == (1000, 1000)
    assert (sq.t, sq.seq, sq.label) == (f.t, f.seq, f.label)


def test_a_point_on_the_square_lands_on_the_same_spot_of_the_real_frame():
    # The Send button's centre (698, 647) on the 1280 x 720 frame is (545, 899) on the square.
    p = LineParser(width=1280, height=720, space=NORM1000)
    cmds = p.feed("click 545 899\n")
    c = cmds[0]
    assert abs(c.args["x"] - 698) < 2 and abs(c.args["y"] - 647) < 2
