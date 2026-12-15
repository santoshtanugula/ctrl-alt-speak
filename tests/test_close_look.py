"""The risk check gets a small picture, so its answer arrives before the time limit."""
import asyncio
import io

from PIL import Image

from freefall.commands import parse_line
from freefall.safety.gate import LOOK_H, LOOK_W, SafetyGate, close_look
from freefall.types import Frame


def frame(w=1280, h=720, mark=None):
    img = Image.new("RGB", (w, h), "white")
    if mark:
        for dx in range(-20, 21):
            for dy in range(-20, 21):
                img.putpixel((mark[0] + dx, mark[1] + dy), (255, 0, 0))
    out = io.BytesIO()
    img.save(out, "JPEG", quality=70)
    return Frame(out.getvalue(), w, h, 0.0)


def opened(f):
    return Image.open(io.BytesIO(f.jpeg)).convert("RGB")


def test_a_click_gets_the_part_of_the_screen_under_it():
    look = close_look(parse_line("click 900 500"), frame(mark=(900, 500)))
    assert (look.width, look.height) == (LOOK_W, LOOK_H)
    r, g, b = opened(look).getpixel((LOOK_W // 2, LOOK_H // 2))
    assert r > 200 and g < 80 and b < 80          # the clicked spot is in the middle
    assert "900,500" in look.label


def test_a_click_near_the_edge_stays_inside_the_screen():
    look = close_look(parse_line("click 3 715"), frame(mark=(30, 690)))
    assert (look.width, look.height) == (LOOK_W, LOOK_H)
    r, g, b = opened(look).getpixel((30, LOOK_H - 30))
    assert r > 200 and g < 80


def test_typing_gets_the_whole_screen_small():
    look = close_look(parse_line('type "hello"'), frame())
    assert (look.width, look.height) == (512, 288) and "whole screen" in look.label


def test_a_small_or_unreadable_frame_is_passed_on_as_it_is():
    small = frame(400, 300)
    assert close_look(parse_line("click 10 10"), small) is small
    broken = Frame(b"not a picture", 1280, 720, 0.0)
    assert close_look(parse_line("click 10 10"), broken) is broken


def test_the_risk_check_sends_the_small_picture_and_says_what_it_shows():
    seen = {}

    class Spy:
        name = "spy"

        async def decide(self, questions, *, text="", images=(), state=None):
            seen["text"], seen["images"] = text, list(images)
            raise RuntimeError("stop here")       # the gate then uses its local rules

    gate = SafetyGate(Spy())
    asyncio.run(gate.risk(parse_line("click 900 500"), frame(), "Task: click"))
    assert seen["images"][0].width == LOOK_W and len(seen["images"][0].jpeg) < len(frame().jpeg) + 1
    assert "around the click (900,500)" in seen["text"]
