"""The look: pictures come out the right size, and the click areas match them."""
import pytest

pytest.importorskip("PIL")

from freefall import skin
from freefall.skin import BarView


@pytest.mark.parametrize("state", [skin.IDLE, skin.LISTENING, skin.WORKING, skin.ASKING,
                                   skin.DONE, skin.STOPPED])
@pytest.mark.parametrize("scale", [1.0, 1.5])
def test_every_state_draws_at_the_promised_size(state, scale):
    view = BarView(state, "Typing in Test pad", detail="Step 2", phase=0.3, level=0.5)
    img = skin.render_bar(view, scale)
    assert img.mode == "RGBA"
    assert img.size == (int((skin.bar_width(view) + 2 * skin.PAD) * scale),
                        int((skin.BAR_H + 2 * skin.PAD) * scale))
    assert img.getpixel((0, 0))[3] == 0                          # corners are clear
    assert img.getpixel((img.width // 2, img.height // 2))[3] > 200   # the bar is solid


def test_stop_is_only_there_while_something_can_be_stopped():
    assert skin.stop_box(BarView(skin.IDLE)) is None
    assert skin.stop_box(BarView(skin.DONE)) is None
    l, t, r, b = skin.stop_box(BarView(skin.WORKING), 1.5)
    img = skin.render_bar(BarView(skin.WORKING, "x"), 1.5)
    assert 0 < l < r < img.width and 0 < t < b < img.height
    red, green, blue, alpha = img.getpixel(((l + r) // 2 - int(20 * 1.5), (t + b) // 2))
    assert alpha > 200 and red > green                            # the rose Stop square is there


def test_long_words_keep_the_newest_part():
    view = BarView(skin.LISTENING, "one two three four five six seven eight nine ten " * 4,
                   partial="newest words")
    skin.render_bar(view)        # must not raise or overflow
    from PIL import Image, ImageDraw
    d = ImageDraw.Draw(Image.new("L", (1, 1)))
    cut = skin._fit(d, "alpha beta gamma delta", skin.font("Bricolage-500", 18), 120)
    assert cut.startswith("…") and cut.endswith("delta")


def test_a_frame_is_cheap_after_the_first():
    import time
    view = BarView(skin.WORKING, "Typing", phase=0.1)
    skin.render_bar(view, 1.5)
    start = time.perf_counter()
    skin.render_bar(BarView(skin.WORKING, "Typing", phase=0.2), 1.5)
    assert time.perf_counter() - start < 0.5


def test_pointer_and_ink_draw():
    assert skin.render_cursor("Speak", 1.5).getbbox()
    ink = skin.render_ink([(10, 10), (60, 40), (120, 20)], (140, 60), 1.0)
    assert ink.getbbox() and skin.render_ink([(1, 1)], (10, 10)).getbbox() is None


def test_a_long_status_line_keeps_its_start():
    from PIL import Image, ImageDraw
    d = ImageDraw.Draw(Image.new("L", (1, 1)))
    f = skin.font("Bricolage-500", 18)
    cut = skin._fit_end(d, "Typing in Mail - New message - the quarterly report is ready for review", f, 300)
    assert cut.startswith("Typing in Mail") and cut.endswith("…")
