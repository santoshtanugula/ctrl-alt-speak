from pathlib import Path

from freefall import demo, showcase


def test_the_demo_is_real_showcase_tasks_in_under_two_minutes():
    pairs = demo.scenes()
    assert [s.key for s, _ in pairs] == ["reply", "inv2sheet", "show-send", "hi-note", "cal-from-mail"]
    assert 60 <= sum(s.budget_s for s, _ in pairs) <= 110
    assert pairs[0][1].answer is True and pairs[2][1].show
    assert f"Demo: {len(pairs)} scenes" in demo.plan_text()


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
    out = demo.caption(pic, ["Asked in Hindi", "Request: " + "word " * 60], 5, 5, took=12.4)
    assert out.size == (round(1158 * 16 / 9), 1008 + 150)            # exactly 16:9: no padding in the video
    assert out.getpixel((5, 500)) == (0x26, 0x2D, 0x5E)              # the sides are the stage colour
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


def test_pauses_are_held_at_most_a_second_except_the_moments_kept_in_full():
    times = [0.0, 0.5, 1.0, 4.0, 4.5, 9.0]
    keys = ["a", "a", "a", "b", "c", "c"]          # "a" unchanged for 4 s, "c" for 4.5 s
    new, end = demo.shorten(times, keys, keep=[(4.5, 9.0)], end=10.0, most=1.0)
    assert new[:4] == [0.0, 0.5, 1.0, 1.0]         # "a" held 1 s in all; its last frame is dropped
    assert new[4] == 1.5 and new[5] == 6.0         # "c" sits in a kept moment: shown in full
    assert end == 6.0 + 1.0                        # the last frame, outside it, at most 1 s
    assert abs(demo.remap(4.7, times, new, end) - 1.7) < 1e-9   # the voice moves with its picture


def test_every_layout_fills_the_stage_below_the_bar_without_overlap():
    for key, places in demo.LAYOUTS.items():
        boxes = [(x, y, x + w, y + demo.TITLE_H + h) for w, h, x, y in places.values()]
        for l, t, r, b in boxes:
            assert t >= demo.BAND and b <= 672 - 20 and l >= 0 and r <= 1280, key
        for i, a in enumerate(boxes):
            for b in boxes[i + 1:]:
                assert not demo.overlaps(a, b), key
    assert {s.key for s in demo.SCENES} <= set(demo.LAYOUTS)


def test_a_request_the_caption_font_cannot_shape_is_never_drawn_as_boxes(monkeypatch):
    hindi = [s for s in demo.SCENES if s.key == "hi-note"][0]
    monkeypatch.setattr(demo, "shapes", lambda text: all(ord(c) < 0x0900 for c in text))
    line = demo.request_line(hindi, "नोट बनाओ")
    assert "Shopping naam" in line and all(ord(c) < 0x0900 for c in line)
    assert demo.request_line(demo.SCENES[0], "Reply to Kavya.") == "Request: Reply to Kavya."


def test_frames_between_scenes_are_cut_out():
    times = [0.0, 1.0, 2.0, 3.0, 4.0]
    keys = ["empty", "x", "ghost", "y", "z"]
    new, end = demo.shorten(times, keys, keep=[], end=5.0, most=1.0, drop=[(0.0, 1.0), (2.0, 3.0)])
    kept = [t for i, t in enumerate(times) if (new[i + 1] if i + 1 < len(new) else end) > new[i]]
    assert kept == [1.0, 3.0, 4.0] and end == 3.0


def test_a_question_answered_at_once_is_still_held_while_it_is_spoken():
    times = [0.0, 1.0, 1.2, 2.0]
    new, end = demo.shorten(times, ["a", "ask", "yes", "b"], keep=[], end=3.0, most=1.0, hold=[(1.15, 2.0)])
    assert new[2] - new[1] >= 2.0                      # the question frame stays 2 s longer
