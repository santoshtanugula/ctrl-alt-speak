"""The film's camera and timing (pure functions), and one small render from a made-up recording."""
import json
import shutil
import subprocess

import pytest

from freefall import film


def test_spring_eases_without_overshoot():
    xs = film.smooth([0.0] * 5 + [100.0] * 120, 1 / 30, 3.0)
    assert xs[4] == 0.0 and 0 < xs[10] < 50 and max(xs) <= 100.0 and xs[-1] > 99


def test_camera_goes_to_the_window_the_pointer_stays_in():
    stage = (1920, 1008)
    win = {"mail": [900, 100, 1800, 900], "sheet": [50, 100, 850, 900]}
    track = [{"t": i / 30, "pointer": [1200, 500], "windows": win} for i in range(90)]
    rects = film.focus_rects(track, stage)
    assert rects[45] == (900.0, 100.0, 1800.0, 900.0)
    cam = film.camera(rects, stage, 30)
    x, y, z = cam[-1]
    assert z > 1.1 and x > 1100                           # as far right as the stage allows


def test_camera_shows_the_stage_while_the_pointer_moves_between_windows():
    stage = (1920, 1008)
    win = {"mail": [900, 100, 1800, 900], "sheet": [50, 100, 850, 900]}
    track = [{"t": i / 30, "pointer": [1200 if i % 20 < 10 else 400, 500], "windows": win} for i in range(90)]
    rects = film.focus_rects(track, stage)
    assert rects[45] == (0.0, 0.0, 1920.0, 1008.0)
    x, y, z = film.camera(rects, stage, 30)[-1]
    assert abs(z - 1920 / (1008 * 16 / 9)) < 0.02           # the whole height of the stage, nothing past it


def test_waits_play_faster_with_a_ramp_and_kept_moments_do_not():
    keys = [i for i in range(30)] + [999] * 150 + [i for i in range(1000, 1030)]
    sp = film.speeds(keys, 30, keep=[])
    assert sp[10] == 1.0 and max(sp) > 4 and sp[-5] < 1.5
    assert all(abs(b - a) < 0.6 for a, b in zip(sp, sp[1:]))  # no jumps
    kept = film.speeds(keys, 30, keep=[(1.0, 7.0)])
    assert max(kept) < 1.2


def test_schedule_covers_the_recording_once_in_order():
    sched = film.schedule([1.0] * 30 + [4.0] * 60 + [1.0] * 30, 30, 60)
    times = [s for s, _ in sched]
    assert times == sorted(times) and times[-1] <= 119 / 30
    assert 70 < len(sched) < 240 - 1


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")
def test_render_a_small_made_up_recording(tmp_path, monkeypatch):
    from PIL import Image, ImageDraw

    monkeypatch.setattr(film, "OUT_SIZE", (640, 360))
    monkeypatch.setattr(film, "wallpaper_file", lambda size: _paper(tmp_path, size))
    stage = (640, 336)
    raw = tmp_path / "raw.mkv"
    frames = []
    for i in range(60):
        im = Image.new("RGB", stage, "#223344")
        ImageDraw.Draw(im).rectangle((300, 60, 600, 300), fill="white")
        ImageDraw.Draw(im).text((320, 80), str(i // 20), fill="black")      # changes 3 times, else a wait
        frames.append(im.tobytes())
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "640x336", "-r", "30",
                    "-i", "-", "-c:v", "libx264", "-crf", "10", "-pix_fmt", "yuv444p", str(raw)],
                   input=b"".join(frames), check=True)
    track = [{"t": i / 30, "pointer": [400, 150], "windows": {"mail": [300, 60, 600, 300]}, "bar": [220, 4, 420, 30]}
             for i in range(60)]
    raw.with_suffix(".json").write_text(json.dumps({"fps": 30, "box": [0, 0, 640, 336], "frames": track}))
    out = tmp_path / "film.mp4"
    info = film.render(raw, out)
    assert out.exists() and out.stat().st_size > 1000
    assert 0.5 < info["seconds"] < 2.0 + 0.01 and info["source_seconds"] == 2.0


def _paper(tmp_path, size):
    from PIL import Image

    p = tmp_path / f"paper-{size[0]}x{size[1]}.png"
    if not p.exists():
        Image.new("RGB", size, "#102030").save(p)
    return p
