"""Practice runs save the planner's frames for replay, with everything but our own windows
painted black (the desktop, the taskbar, other windows, also where they lie over ours)."""
import io

from PIL import Image

from freefall.practice_frames import FrameKeeper, mask, masked_jpeg
from freefall.types import DisplayGeometry, Frame

DISPLAY = (0, 0, 1920, 1080)      # screen px; the frame is 1280 x 720


def frame(color=(250, 250, 250)):
    b = io.BytesIO()
    Image.new("RGB", (1280, 720), color).save(b, "JPEG", quality=95)
    return Frame(b.getvalue(), 1280, 720, 2.0, seq=9, display=DisplayGeometry(0, 0.0, 0.0, 1920.0, 1080.0, 1.0))


def test_only_our_windows_survive_and_a_window_over_ours_is_blacked_out():
    ours = (300, 300, 900, 900)            # screen px -> frame 200..600
    other_over_ours = (600, 600, 1200, 1200)
    other_below = (0, 0, 1920, 1080)       # e.g. the desktop
    m = mask(1280, 720, DISPLAY, [(other_below, False), (ours, True), (other_over_ours, False)])
    assert m.getpixel((300, 300)) == 255    # ours, uncovered
    assert m.getpixel((500, 500)) == 0      # ours, but another window lies over it
    assert m.getpixel((100, 100)) == 0      # the desktop
    assert m.getpixel((1000, 650)) == 0     # the other window itself


def test_the_saved_picture_is_black_outside_and_keeps_pixels_in_place(tmp_path):
    k = FrameKeeper(tmp_path, {"Demo Mail"}, windows=lambda own: [((300, 300, 900, 900), True)])
    path = k.keep(frame(), 3)
    img = Image.open(path).convert("RGB")
    assert img.size == (1280, 720) and path.name == "turn-03-seq9.jpg"
    assert sum(img.getpixel((300, 300))) > 700 and sum(img.getpixel((50, 50))) < 30
    assert sum(img.getpixel((700, 500))) < 30


def test_no_display_or_a_failing_window_list_keeps_nothing(tmp_path):
    f = frame()
    f.display = None
    assert FrameKeeper(tmp_path, {"x"}, windows=lambda own: []).keep(f, 1) is None
    assert FrameKeeper(tmp_path, {"x"}, windows=lambda own: 1 / 0).keep(frame(), 1) is None
    assert list(tmp_path.iterdir()) == []


def test_with_no_window_of_ours_the_picture_is_all_black():
    out = Image.open(io.BytesIO(masked_jpeg(frame().jpeg, mask(1280, 720, DISPLAY, [])))).convert("RGB")
    assert max(sum(out.getpixel((x, y))) for x in range(0, 1280, 160) for y in range(0, 720, 90)) < 30
