from pathlib import Path

from freefall import demo, showcase


def test_the_demo_is_five_real_showcase_tasks_in_about_a_minute_and_a_half():
    pairs = demo.scenes()
    assert [s.key for s, _ in pairs] == ["show-send", "inv2sheet", "reply", "three-apps", "hi-note"]
    assert 60 <= sum(s.budget_s for s, _ in pairs) <= 90
    assert pairs[0][1].show and pairs[2][1].answer is True
    assert "Demo: 5 scenes" in demo.plan_text()


def test_a_frame_is_dropped_when_anything_not_ours_is_on_the_stage():
    stage = (0, 0, 1920, 1008)
    mine = demo.ours()
    ok = [("Ctrl+Alt+Speak bar", (800, 900, 1120, 990), True), ("Demo Mail", (10, 400, 1100, 900), True),
          (demo.STAGE_TITLE, stage, True), ("Somebody's app", (0, 0, 800, 600), True)]
    assert demo.foreign(ok, stage, mine) == []                       # below the stage does not count
    over = [("Status", (576, 84, 1344, 1005), True)] + ok
    assert demo.foreign(over, stage, mine) == ["Status"]
    hidden = [("Status", (576, 84, 1344, 1005), False), ("Elsewhere", (-1920, 0, 0, 1080), True)] + ok
    assert demo.foreign(hidden, stage, mine) == []                   # hidden, or on the other screen
    assert demo.foreign([("", (0, 1008, 1920, 1080), True)] + ok, stage, mine) == []   # the taskbar strip


def test_captions_and_the_video_list(tmp_path):
    from PIL import Image

    pic = Image.new("RGB", (1920, 1008), "#E3E7F1")
    out = demo.caption(pic, ["Asked in Hindi", "“" + "word " * 60 + "”"], 5, 5)
    assert out.size == (1920, 1008 + 118)
    frames = [(0.0, Path(tmp_path / "a.png")), (0.5, Path(tmp_path / "b.png"))]
    text = demo.concat_list(frames, 2.0)
    assert "duration 0.500" in text and "duration 1.500" in text and text.count("file '") == 3


def test_write_video_makes_a_gif_and_an_mp4_when_ffmpeg_is_there(tmp_path):
    import shutil

    from PIL import Image

    frames = [(i * 0.25, Image.new("RGB", (640, 360), c)) for i, c in enumerate(("#6B4DFF", "#19C99A", "#141A3A"))]
    written = demo.write_video(frames, 1.0, tmp_path / "clip.mp4")
    names = sorted(p.name for p in written)
    assert "clip.gif" in names
    if shutil.which("ffmpeg"):
        assert "clip.mp4" in names and (tmp_path / "clip.mp4").stat().st_size > 1000
    assert not (tmp_path / "clip-frames").exists()


def test_write_video_takes_pictures_on_disk_and_thins_the_gif(tmp_path):
    from PIL import Image

    paths = []
    for i in range(40):                                   # 40 pictures at 12 a second
        p = tmp_path / f"{i:03d}.png"
        Image.new("RGB", (320, 180), (i * 6, 80, 120)).save(p)
        paths.append((i / 12, p))
    written = demo.write_video(paths, 40 / 12, tmp_path / "clip.mp4")
    gif = Image.open(tmp_path / "clip.gif")
    assert "clip.gif" in sorted(w.name for w in written)
    assert gif.n_frames <= 15                             # about 4 a second, not all 40
    assert all(p.exists() for _, p in paths)              # the caller's pictures are left alone
