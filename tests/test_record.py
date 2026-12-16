"""Recording one window: only while it is in front, unchanged frames merged, real timings."""
from PIL import Image

from freefall.record import CAPTION_H, MAX_WIDTH, WindowRecorder, with_caption


def make(boxes, colours):
    clock = {"t": 0.0}
    boxes, colours = list(boxes), list(colours)
    rec = WindowRecorder("pad", box_of=lambda title: boxes.pop(0), clock=lambda: clock["t"],
                         grab=lambda box: Image.new("RGB", (box[2] - box[0], box[3] - box[1]), colours.pop(0)))
    rec._t0 = 0.0
    return rec, clock


def test_frames_are_kept_only_while_the_window_is_in_front_and_repeats_merge(tmp_path):
    box = (0, 0, 800, 400)
    rec, clock = make([box, box, None, box], ["white", "white", "red"])
    for t in (0.0, 0.2, 0.4, 0.6):
        clock["t"] = t
        rec.snap()
    assert len(rec.frames) == 2 and rec.skipped == 1          # same picture merged; the hidden moment dropped
    assert [round(t, 1) for t, _ in rec.frames] == [0.0, 0.6]
    out = tmp_path / "a" / "demo.gif"
    assert rec.save(out, 'Said: "mama, type hello world"', total=1.0, hold_last=1.0)
    gif = Image.open(out)
    assert gif.n_frames == 2 and gif.size == (MAX_WIDTH, 320 + CAPTION_H)
    assert gif.info["duration"] == 600                         # the first frame stays for its real time
    gif.seek(1)
    assert gif.info["duration"] == 400 + 1000


def test_nothing_is_written_when_the_window_was_never_in_front(tmp_path):
    rec, _ = make([None, None], [])
    rec.snap(), rec.snap()
    assert not rec.save(tmp_path / "x.gif", "c") and not (tmp_path / "x.gif").exists()


def test_small_frames_are_not_blown_up():
    assert with_caption(Image.new("RGB", (300, 100)), "hi").size == (300, 100 + CAPTION_H)


def test_the_picture_stays_inside_the_window_edge():
    from freefall.record import inset

    assert inset((100, 100, 500, 400)) == (110, 110, 490, 390)
    assert inset((0, 0, 50, 50)) is None  # too small to show anything


def test_a_spooled_recording_keeps_pictures_on_disk_not_in_memory(tmp_path):
    box = (0, 0, 80, 40)
    clock = {"t": 0.0}
    colours = ["white", "white", "red"]
    rec = WindowRecorder("pad", box_of=lambda title: box, clock=lambda: clock["t"], spool=tmp_path / "raw",
                         grab=lambda b: Image.new("RGB", (80, 40), colours.pop(0)))
    rec._t0 = 0.0
    for t in (0.0, 0.1, 0.2):
        clock["t"] = t
        rec.snap()
    from pathlib import Path
    assert all(isinstance(p, Path) and p.exists() for _, p in rec.frames)
    assert len(rec.frames) == 2                                # the repeat still merges
    assert Image.open(rec.frames[1][1]).getpixel((0, 0)) == (255, 0, 0)
