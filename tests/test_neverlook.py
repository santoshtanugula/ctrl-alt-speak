"""Never-look list: listed apps are painted over and get no input."""
import asyncio
import sys

import pytest
from PIL import Image

from freefall import neverlook as nl
from freefall.cli import main
from test_focus_guard import live, typed

WHITE = (255, 255, 255)


def shot(size=(400, 300)):
    return Image.new("RGB", size, WHITE)


def test_names_match_inside_the_program_name():
    assert nl.is_blocked("WhatsApp.Root", ["whatsapp"]) and nl.is_blocked("KeePassXC.exe", nl.DEFAULTS)
    assert not nl.is_blocked("notepad", ["whatsapp"]) and not nl.is_blocked("", ["whatsapp"])


def test_a_listed_window_is_painted_over_and_nothing_else():
    windows = [("notepad", (0, 0, 100, 100), True), ("whatsapp.root", (200, 100, 400, 300), True)]
    mask = nl.mask_boxes(windows, ["whatsapp"], (0, 0), (400, 300))
    out = nl.apply_mask(shot(), mask)
    assert out.getpixel((300, 200)) != WHITE and out.getpixel((50, 50)) == WHITE and out.getpixel((150, 200)) == WHITE
    assert nl.mask_boxes(windows, ["telegram"], (0, 0), (400, 300)) is None


def test_a_normal_window_in_front_shows_but_an_overlay_does_not_uncover():
    hidden = ("whatsapp", (0, 0, 400, 300), True)
    front = ("notepad", (100, 100, 200, 200), True)
    out = nl.apply_mask(shot(), nl.mask_boxes([front, hidden], ["whatsapp"], (0, 0), (400, 300)))
    assert out.getpixel((150, 150)) == WHITE and out.getpixel((50, 50)) != WHITE
    overlay = ("someoverlay", (0, 0, 400, 300), False)   # see-through: must not reveal what is under it
    out = nl.apply_mask(shot(), nl.mask_boxes([overlay, hidden], ["whatsapp"], (0, 0), (400, 300)))
    assert out.getpixel((150, 150)) != WHITE
    # A listed window in front of a normal one hides only its own box.
    out = nl.apply_mask(shot(), nl.mask_boxes([("whatsapp", (0, 0, 50, 50), True), front], ["whatsapp"], (0, 0), (400, 300)))
    assert out.getpixel((10, 10)) != WHITE and out.getpixel((150, 150)) == WHITE


def test_boxes_are_placed_relative_to_the_captured_screen():
    # Second monitor starts at x=1920: a window at 2000 is 80 px into its screenshot.
    mask = nl.mask_boxes([("telegram", (2000, 50, 2100, 150), True)], ["telegram"], (1920, 0), (400, 300))
    assert mask.getbbox() == (80, 50, 180, 150)
    assert nl.mask_boxes([("telegram", (0, 0, 100, 100), True)], ["telegram"], (1920, 0), (400, 300)) is None


def test_list_is_saved_and_password_managers_are_on_by_default(tmp_path):
    path = tmp_path / "neverlook.json"
    assert "keepass" in nl.load(path)
    assert nl.change(add=["WhatsApp.exe", "telegram"], path=path)[:2] == ["whatsapp", "telegram"]
    assert "keepass" not in nl.change(remove=["keepass", "telegram"], path=path)
    assert nl.load(path)[0] == "whatsapp" and "telegram" not in nl.load(path)
    assert "keepass" in nl.change(add=["keepass"], path=path)
    with pytest.raises(ValueError):
        nl.change(add=["ab"], path=path)


def test_capture_hides_listed_apps_and_refuses_when_it_cannot_check(monkeypatch):
    pytest.importorskip("mss")
    from freefall.capture import backends

    class FakeShot:
        size = (400, 300)
        bgra = bytes([255, 255, 255, 0]) * (400 * 300)

    class FakeMss:
        def grab(self, region):
            return FakeShot()

    class Display:
        x, y, width_pt, height_pt = 0, 0, 400, 300

    monkeypatch.setattr("mss.mss", lambda: FakeMss())
    b = backends.MSSBackend(["whatsapp"], window_boxes=lambda: [("whatsapp.root", (0, 0, 200, 300), True)])
    img = b.grab(Display(), 400)
    assert img.getpixel((100, 150)) != WHITE and img.getpixel((300, 150)) == WHITE and b.hidden == 1

    def broken():
        raise OSError("cannot list windows")

    b = backends.MSSBackend(["whatsapp"], window_boxes=broken)
    with pytest.raises(backends.CaptureError, match="no screenshot was taken"):
        b.grab(Display(), 400)
    plain = backends.MSSBackend([], window_boxes=broken)      # nothing listed: nothing to check
    assert plain.grab(Display(), 400).getpixel((100, 150)) == WHITE


def test_no_input_goes_to_a_listed_app_in_front():
    brain, backend = live(['click 10 10\ntype "hello-there"\n', 'say "x"\n'], max_turns=1)
    brain.never_look = ["whatsapp"]
    brain.foreground = lambda: ("Family group", "whatsapp.root")
    asyncio.run(brain.run("t"))
    assert typed(backend) == [] and not [e for e in backend.posted if e.kind != "unicode"]
    assert any("never-look list" in f for f in brain.feedback)
    assert "Family group" not in (brain._focused() or "")     # its title is not sent either


def test_other_apps_still_get_input_when_the_list_is_set():
    brain, backend = live(['type "hello-there"\n'], max_turns=1)
    brain.never_look = ["whatsapp"]
    brain.foreground = lambda: ("pad", "pythonw")
    asyncio.run(brain.run("t"))
    assert typed(backend) == ["hello-there"]


def test_cli_add_and_list(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(nl, "store_path", lambda: tmp_path / "neverlook.json")
    assert main(["neverlook", "add", "whatsapp"]) == 0 and main(["neverlook", "list"]) == 0
    assert "whatsapp" in capsys.readouterr().out
    assert main(["neverlook", "add", "x"]) == 2


@pytest.mark.skipif(sys.platform != "win32", reason="real windows")
def test_real_window_boxes_include_a_test_pad_and_capture_hides_it(tmp_path):
    import subprocess
    import time
    from pathlib import Path

    pytest.importorskip("tkinter")
    pytest.importorskip("mss")
    from freefall import winplatform as wp
    from freefall.capture.backends import MSSBackend
    from freefall.capture.displays import pick_display

    pyw = Path(sys.executable).with_name("pythonw.exe")
    exe = str(pyw if pyw.exists() else sys.executable)
    pad = subprocess.Popen([exe, "-m", "freefall", "testpad", "--seconds", "40", "--focus", "--out", str(tmp_path / "p.txt")])
    try:
        until = time.time() + 20
        while time.time() < until and (wp.foreground_window() or ("", ""))[0] != "Ctrl+Alt+Speak test pad":
            time.sleep(0.2)
            wp.focus_window("Ctrl+Alt+Speak test pad")
        me = (wp.foreground_window() or ("", ""))[1]
        assert me.startswith("python"), wp.foreground_window()
        # Other windows of the same program may be open (the user's own bar is a topmost
        # pythonw window): take the box that is the test pad's, by its own window handle.
        import ctypes
        from ctypes import wintypes

        r = wintypes.RECT()
        ctypes.windll.user32.GetWindowRect(wp.find_window("Ctrl+Alt+Speak test pad"), ctypes.byref(r))

        def overlap(box):
            (l, t, rr, b) = box[1]
            return max(0, min(rr, r.right) - max(l, r.left)) * max(0, min(b, r.bottom) - max(t, r.top))

        boxes = sorted((b for b in wp.window_boxes() if b[0] == me), key=overlap, reverse=True)
        assert boxes and overlap(boxes[0]) > 0 and boxes[0][2] is True, wp.window_boxes()[:5]
        left, top, right, bottom = boxes[0][1]
        assert right - left > 300 and bottom - top > 150
        display = pick_display(0)
        open_img = MSSBackend([]).grab(display, 100000)
        hidden_img = MSSBackend([me]).grab(display, 100000)
        cx, cy = int((left + right) / 2 - display.x), int((top + bottom) / 2 - display.y)
        assert hidden_img.getpixel((cx, cy)) == (40, 40, 40) and open_img.getpixel((cx, cy)) != (40, 40, 40)
    finally:
        pad.kill()
