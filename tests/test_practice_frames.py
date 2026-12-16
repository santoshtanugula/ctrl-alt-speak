"""Practice runs save the planner's frames for replay, with everything but our own windows
painted black (the desktop, the taskbar, other windows, also where they lie over ours), by
the window list taken at that frame's own grab."""
import io

from PIL import Image

from freefall.practice_frames import EDGE, FrameKeeper, mask, masked_picture
from freefall.types import DisplayGeometry, Frame

DISPLAY = (0, 0, 1920, 1080)      # screen px; the frame is 1280 x 720


def frame(windows=None, color=(250, 250, 250), display=True):
    b = io.BytesIO()
    Image.new("RGB", (1280, 720), color).save(b, "JPEG", quality=95)
    f = Frame(b.getvalue(), 1280, 720, 2.0, seq=9,
              display=DisplayGeometry(0, 0.0, 0.0, 1920.0, 1080.0, 1.0) if display else None)
    if windows is not None:
        f.meta["grab_windows"] = windows
    return f


def test_only_our_windows_survive_and_a_window_over_ours_is_blacked_out():
    ours = (300, 300, 900, 900)            # screen px -> frame 200..600
    other_over_ours = (600, 600, 1200, 1200)
    m = mask(1280, 720, DISPLAY, [((0, 0, 1920, 1080), False), (ours, True), (other_over_ours, False)])
    assert m.getpixel((300, 300)) == 255
    assert m.getpixel((500, 500)) == 0 and m.getpixel((100, 100)) == 0 and m.getpixel((1000, 650)) == 0


def test_the_edge_of_ours_is_shrunk_and_a_neighbours_edge_grown():
    m = mask(1920, 1080, DISPLAY, [((300, 300, 900, 900), True)])          # 1:1 frame
    assert m.getpixel((300 + EDGE - 1, 500)) == 0 and m.getpixel((300 + EDGE, 500)) == 255
    assert m.getpixel((900 - EDGE, 500)) == 0 and m.getpixel((900 - EDGE - 1, 500)) == 255
    # a window above ours whose left edge sits 2 px inside ours: its border band is black too
    m = mask(1920, 1080, DISPLAY, [((300, 300, 900, 900), True), ((898, 300, 1200, 900), False)])
    assert m.getpixel((898 - EDGE, 500)) == 0 and m.getpixel((898 - EDGE - 1, 500)) == 255


def test_a_frame_is_saved_only_with_the_list_from_its_own_grab(tmp_path):
    k = FrameKeeper(tmp_path, {"Demo Mail"})
    assert k.keep(frame(), 1) is None                                     # no list at all
    assert k.keep(frame(windows=None), 2) is None
    f = frame()
    f.meta["grab_windows"] = None                                         # windows moved mid-grab
    assert k.keep(f, 3) is None
    assert k.keep(frame(windows=[((300, 300, 900, 900), True)], display=False), 4) is None
    assert list(tmp_path.iterdir()) == []
    k = FrameKeeper(tmp_path / "run-1", {"Demo Mail"})                  # folder made on first save
    path = k.keep(frame(windows=[((300, 300, 900, 900), True)]), 5)
    img = Image.open(path).convert("RGB")
    assert img.size == (1280, 720) and path.name == "turn-05-seq9.png"
    assert sum(img.getpixel((400, 400))) > 700 and img.getpixel((50, 50)) == (0, 0, 0)


def test_the_capturer_takes_the_list_around_each_grab_and_drops_it_if_it_changed():
    from freefall.capture.capturer import Capturer
    from freefall.clock import SessionClock

    class Backend:
        name = "fake"
        n = 0

        def grab(self, display, max_edge):
            self.n += 1                                   # a new picture each time: always kept
            return Image.new("RGB", (64, 36), (10, 40 * self.n % 255, 30))

    lists = iter([[((0, 0, 9, 9), True)], [((0, 0, 9, 9), True)],     # same before and after
                  [((0, 0, 9, 9), True)], [((5, 5, 9, 9), True)]])    # moved during the grab
    c = Capturer(Backend(), DisplayGeometry(0, 0.0, 0.0, 64.0, 36.0, 1.0), SessionClock())
    c.windows_at_grab = lambda: next(lists)
    assert c.capture_once().meta["grab_windows"] == [((0, 0, 9, 9), True)]
    assert c.capture_once().meta["grab_windows"] is None
    c2 = Capturer(Backend(), DisplayGeometry(0, 0.0, 0.0, 64.0, 36.0, 1.0), SessionClock())
    assert "grab_windows" not in c2.capture_once().meta                 # guard off: nothing taken


def test_with_no_window_of_ours_the_picture_is_all_black():
    out = Image.open(io.BytesIO(masked_picture(frame().jpeg, mask(1280, 720, DISPLAY, [])))).convert("RGB")
    assert out.getextrema() == ((0, 0), (0, 0), (0, 0))                 # exactly black


def test_the_assistants_own_see_through_windows_are_left_out_of_the_mask():
    from freefall import practice_frames as pf
    from freefall.pointer import GLOW_TITLE
    assert GLOW_TITLE in pf.SEE_THROUGH and "Ctrl+Alt+Speak bar" in pf.SEE_THROUGH
