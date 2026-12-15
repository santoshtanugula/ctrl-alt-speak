"""After an input, the next look must be at a frame taken after it."""
from PIL import Image, ImageDraw

from freefall.capture.capturer import Capturer
from freefall.capture.gate import ChangeGate
from freefall.capture.ring import FrameRing


class Clock:
    def __init__(self):
        self.t = 0.0

    def now(self):
        return self.t


class Screen:
    name = "fake"

    def __init__(self):
        self.text = ""

    def grab(self, display, max_edge):
        img = Image.new("RGB", (1280, 720), "white")
        ImageDraw.Draw(img).text((40, 40), self.text, fill="black")   # a short typed line: tiny change
        return img


def capturer():
    clock, screen = Clock(), Screen()
    c = Capturer(screen, None, clock, FrameRing(), gate=ChangeGate(1.5, heartbeat_s=2.0), fresh_delay_s=0.3)
    return c, clock, screen


def test_a_short_typed_line_alone_is_not_seen_as_a_change():
    c, clock, screen = capturer()
    assert c.capture_once() is not None           # first frame
    screen.text, clock.t = "Hello World", 0.5
    assert c.capture_once() is None               # this is the trap the real runs fell into


def test_after_an_input_a_frame_taken_after_it_is_kept():
    c, clock, screen = capturer()
    c.capture_once()
    screen.text, clock.t = "Hello World", 0.5
    c.want_fresh(0.5)
    clock.t = 0.6
    assert c.capture_once() is None               # too soon: the app may not have painted yet
    clock.t = 0.85
    frame = c.capture_once()
    assert frame is not None and frame.changed and frame.t == 0.85
    assert c.ring.newest() is frame
    clock.t = 1.1
    assert c.capture_once() is None               # asked once, given once


def test_no_second_frame_when_a_change_was_already_seen():
    c, clock, screen = capturer()
    c.capture_once()
    c.want_fresh(0.5)

    def big(display, max_edge):
        return Image.new("RGB", (1280, 720), "black")

    screen.grab = big
    clock.t = 0.6
    assert c.capture_once() is not None           # the gate saw this one by itself
    clock.t = 0.9
    assert c.capture_once() is None


def test_a_heartbeat_frame_after_an_input_still_counts_as_the_change():
    # Real run: the owed grab was kept as a heartbeat, not marked changed, and the wait
    # for a change ran out with a picture from before the input.
    c, clock, screen = capturer()
    c.capture_once()
    screen.text, clock.t = "Hello World", 1.9
    c.want_fresh(1.9)
    clock.t = 2.3                                  # > 2 s since the last kept frame: heartbeat
    frame = c.capture_once()
    assert frame is not None and frame.changed
