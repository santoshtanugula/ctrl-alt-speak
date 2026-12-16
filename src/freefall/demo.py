"""A 60-90 second demo, recorded: five of the most striking tasks, one after another.

    python -m freefall demo                       the plan (no model, nothing opens)
    python -m freefall demo --stage-check         opens the stage and one practice app, records
                                                  3 s, no model: checks the recording works
    python -m freefall demo --live --out demo.mp4 the real thing (needs model credit)

What it records: only our own windows. A plain "stage" window of ours covers the work area
(the taskbar stays outside the picture); the practice apps, the glass bar, the pointer and
the show-me outline sit on top of it. Before every frame the windows above the stage are
listed: if any window that is not ours overlaps the stage (a notification, another app),
that frame is dropped, so nothing else on the screen can ever be in the video. The overlays
are normally left out of screenshots; for the demo the bar is started with them visible.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, replace
from pathlib import Path

STAGE_TITLE = "Ctrl+Alt+Speak stage"
GIF_STEP_S = 0.25  # the GIF thumbnail keeps at most one picture per this many seconds


@dataclass(frozen=True)
class Scene:
    key: str            # a showcase task
    shows: str          # one short plain sentence: what is happening (the big caption line)
    budget_s: float     # rough time on screen
    latin: str = ""     # the request in Latin letters, when the caption font cannot shape its script


# The strongest moment first: it asks before Send, you hear the question and the yes.
SCENES = [
    Scene("reply", "Replies to a mail with a number it finds in another app. Asks before it sends.", 16),
    Scene("inv2sheet", "Copies an invoice into a spreadsheet, line by line.", 12),
    Scene("show-send", "Asked where something is, it points to it and clicks nothing.", 8),
    Scene("hi-note", "Understands Hindi: a shopping note, one item per line.", 10,
          latin='"Demo Notes" window mein Shopping naam ka naya note banao. Usmein doodh, ande aur chawal '
                'likho, har ek alag line par.  (Hindi, shown here in Latin letters)'),
    Scene("cal-from-mail", "Puts a meeting from a mail into the calendar.", 16),
]

# Each scene laid out to fill the stage: (inside width, inside height, left, top of the window) in
# design pixels (1280 x 672, as demodesk.PLACES); the title bar adds about 31 to the height. Windows
# start below a free band at the top where the bar lives, so it never covers one; even 27 px gutters
# (40 screen pixels at 150%).
BAND = 120                       # design pixels kept free for the bar
TITLE_H = 31
_TOP = BAND                      # a window that starts right under the band
_H = 672 - 27 - _TOP - TITLE_H   # inside height of a window that reaches the bottom margin
LAYOUTS = {
    # Browser windows are at least 500 wide (Chrome will not go narrower), so no window is narrower.
    "reply": {"invoice": (500, _H, 27, _TOP), "mail": (699, _H, 554, _TOP)},
    "inv2sheet": {"invoice": (520, _H, 27, _TOP), "sheet": (675, _H, 574, _TOP)},
    "show-send": {"mail": (898, _H, 191, _TOP)},
    "hi-note": {"notes": (898, _H, 191, _TOP)},
    "three-apps": {"invoice": (500, 250, 27, _TOP),
                   "sheet": (500, _H - 250 - 27 - TITLE_H, 27, _TOP + TITLE_H + 250 + 27),
                   "mail": (699, _H, 554, _TOP)},
    "cal-from-mail": {"mail": (560, _H, 27, _TOP), "calendar": (635, _H, 614, _TOP)},
}
STAGE_COLOUR = "#262D5E"         # our ink family: the light windows stand out
MAX_HOLD_S = 0.6                 # an unchanged picture stays at most this long ("pauses shortened")
END_CARD_S = 3.0
DONE_HOLD_S = 0.8               # the clean "Done." picture, then straight to the next scene
GIF_SECONDS = 20.0               # the GIF is the opening only


def ours() -> set[str]:
    from . import bar, demodesk, orb, panel, pointer

    return ({STAGE_TITLE, orb.Icon.TITLE if hasattr(orb, "Icon") else "Ctrl+Alt+Speak icon", bar.TITLE, bar.TYPE_TITLE, bar.HIT_TITLE, pointer.POINTER_TITLE, pointer.GLOW_TITLE,
             pointer.SHOW_TITLE, panel.TITLE} | set(demodesk.TITLES.values()))


def scenes(rng=None, only: list[str] | None = None):
    """(scene, task) pairs, tasks from the showcase so every scene has its exact check. `only`
    keeps the scenes whose tasks have passed live twice in a row: the video shows nothing else."""
    from . import showcase

    tasks = {t.key: t for t in showcase.build(rng)}
    return [(s, tasks[s.key]) for s in SCENES if not only or s.key in only]


def plan_text() -> str:
    lines = [f"Demo: {len(SCENES)} scenes, about {sum(s.budget_s for s in SCENES):.0f} s"]
    for i, (s, t) in enumerate(scenes(), 1):
        lines.append(f"  {i}. {t.name}  (~{s.budget_s:.0f} s)\n     says: {t.prompt}\n     shows: {s.shows}")
    return "\n".join(lines)


# ------------------------------------------------------------------ what may be in a frame
def overlaps(a, b) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def foreign(windows, stage, mine: set[str]) -> list[str]:
    """Titles of windows above the stage that are not ours and overlap it.
    `windows` is top-down: (title, (l, t, r, b), shown) up to the stage itself."""
    out = []
    for title, rect, shown in windows:
        if title == STAGE_TITLE:
            break
        if shown and title not in mine and rect[2] > rect[0] and rect[3] > rect[1] and overlaps(rect, stage):
            out.append(title or "(untitled)")
    return out


def work_area() -> tuple[int, int, int, int]:
    import ctypes
    from ctypes import wintypes

    from . import winplatform as wp

    wp.ensure_dpi_aware()
    r = wintypes.RECT()
    ctypes.windll.user32.SystemParametersInfoW(0x30, 0, ctypes.byref(r), 0)    # SPI_GETWORKAREA
    return r.left, r.top, r.right, r.bottom


def windows_top_down():
    """Visible top-level windows from the top of the z-order down to our stage."""
    import ctypes
    from ctypes import wintypes

    u, dwm = ctypes.windll.user32, ctypes.windll.dwmapi
    out = []
    h = u.GetTopWindow(None)
    while h:
        buf = ctypes.create_unicode_buffer(256)
        u.GetWindowTextW(h, buf, 256)
        r = wintypes.RECT()
        # The visible frame, not GetWindowRect: a window maximised on the screen beside this one
        # reaches about 11 px into it with its invisible resize border. That alone dropped 1138 of
        # 1269 frames of a recording as "something not ours on the stage".
        if dwm.DwmGetWindowAttribute(h, 9, ctypes.byref(r), ctypes.sizeof(r)) != 0:   # DWMWA_EXTENDED_FRAME_BOUNDS
            u.GetWindowRect(h, ctypes.byref(r))
        cloaked = ctypes.c_int(0)
        dwm.DwmGetWindowAttribute(h, 14, ctypes.byref(cloaked), 4)               # DWMWA_CLOAKED
        shown = bool(u.IsWindowVisible(h)) and not cloaked.value and not u.IsIconic(h)
        out.append((buf.value, (r.left, r.top, r.right, r.bottom), shown))
        if buf.value == STAGE_TITLE:
            break
        h = u.GetWindow(h, 2)                                                      # GW_HWNDNEXT
    return out


def film_probe() -> dict | None:
    """One look at the windows for a film frame: None when anything not ours is on the stage, else
    where our things are, in stage pixels: the practice windows, the bar and our pointer (the camera
    follows the work; the bar is laid on top of the film)."""
    from . import bar, demodesk, pointer

    stage = work_area()
    l, t = stage[0], stage[1]
    wins = windows_top_down()
    if foreign(wins, stage, ours()):
        return None
    wanted = set(demodesk.TITLES.values())
    out: dict = {"windows": {}}
    for title, (a, b, c, d), shown in wins:
        if not shown:
            continue
        rect = [a - l, b - t, c - l, d - t]
        if title in wanted:
            out["windows"].setdefault(title, rect)
        elif title == bar.TITLE and "bar" not in out:
            out["bar"] = rect
        elif title == pointer.POINTER_TITLE and "pointer" not in out:
            out["pointer"] = [(rect[0] + rect[2]) // 2, (rect[1] + rect[3]) // 2]
    return out


def stage_box(_title=None):
    """The stage rectangle, only while nothing but our windows is on it."""
    stage = work_area()
    wins = windows_top_down()
    if not any(t == STAGE_TITLE for t, _, _ in wins):
        return None
    return None if foreign(wins, stage, ours()) else stage


# ------------------------------------------------------------------ captions and video
def caption(picture, lines: list[str], scene_no: int, total: int, took: float | None = None):
    """A band under the picture. Big: one plain sentence of what is happening. Small: the real
    request, exactly as given (two lines at most). Right: the tag and the scene's true elapsed time."""
    from PIL import Image, ImageDraw

    from . import skin

    pw, h = picture.size
    k = pw / 1920
    band = int(150 * k)
    # 16:9 exactly, the sides filled with the stage colour: the video needs no padding (dark strips
    # beside the stage showed its edge).
    w = max(pw, round((h + band) * 16 / 9))
    out = Image.new("RGB", (w, h + band), "#141A3A")
    out.paste(Image.new("RGB", (w, h), STAGE_COLOUR), (0, 0))
    out.paste(picture, ((w - pw) // 2, 0))
    d = ImageDraw.Draw(out)
    f_big = skin.font("Instrument-600", int(34 * k))
    f_small = skin.font("Instrument-500", int(22 * k))
    f_tag = skin.font("Instrument-500", int(20 * k))
    left, right = int(36 * k), w - int(36 * k)
    tag_w = int(250 * k)
    d.text((left, h + int(16 * k)), f"{scene_no}/{total}", font=f_tag, fill="#969EC4")
    d.text((left + int(52 * k), h + int(12 * k)), _fit_line(d, lines[0], f_big, right - tag_w - left - 52 * k),
           font=f_big, fill="#FFFFFF")
    d.text((right, h + int(14 * k)), TAG, font=f_tag, fill="#7CF3C9", anchor="ra")
    if took is not None:
        d.text((right, h + int(40 * k)), f"real time {took:.0f} s", font=f_tag, fill="#969EC4", anchor="ra")
    rows = _wrap(d, lines[1], f_small, right - left, 2)
    for n, row in enumerate(rows):
        d.text((left, h + int((70 + n * 30) * k)), row, font=f_small, fill="#B7BEDF")
    return out


def _fit_line(d, text: str, fnt, width: float) -> str:
    if d.textlength(text, font=fnt) <= width:
        return text
    while text and d.textlength(text + "…", font=fnt) > width:
        text = text[:-1]
    return text.rstrip() + "…"


def _wrap(d, text: str, fnt, width: float, most: int) -> list[str]:
    rows, cur = [], ""
    for word in text.split():
        trial = (cur + " " + word).strip()
        if d.textlength(trial, font=fnt) <= width:
            cur = trial
        else:
            rows.append(cur)
            cur = word
    rows.append(cur)
    if len(rows) > most:
        rows = rows[:most]
        rows[-1] = _fit_line(d, rows[-1] + " …", fnt, width)
    return rows


def shapes(text: str) -> bool:
    """Can the caption font draw this? Pillow without its shaping library (raqm) draws Indian
    scripts as broken letters, so those are never drawn by it."""
    if all(ord(ch) < 0x0900 for ch in text):
        return True
    try:
        from PIL import features

        return bool(features.check("raqm"))
    except Exception:
        return False


def request_line(scene: "Scene", prompt: str) -> str:
    """The small caption line: the real request as given; in Latin letters when its script cannot be
    drawn (never boxes)."""
    if shapes(prompt) or not scene.latin:
        return f"Request: {prompt}" if shapes(prompt) else "Request in another script (not shown)"
    return f"Request: {scene.latin}"


def shorten(times: list[float], keys: list, keep: list[tuple[float, float]], end: float,
            most: float = MAX_HOLD_S, drop: list[tuple[float, float]] = (),
            hold: list[tuple[float, float]] = ()) -> tuple[list[float], float]:
    """New start times for frames at `times`: a stretch where `keys` (what is on screen, the bar
    left out) does not change is held at most `most` seconds, except inside `keep` intervals (a
    question being asked, a result being shown). A frame whose new duration is 0 is dropped by
    the caller (new time equals the next one). Frames inside `drop` intervals are cut out
    entirely. `hold` (time, seconds): the last frame at or before that time stays on that much
    longer (a question the practice user answers at once is still shown while it is spoken).
    Returns (new times, new end)."""
    def last_before(at):
        return max((n for n, t in enumerate(times) if t <= at), default=None)

    extra: dict[int, float] = {}
    for at, secs in hold:
        i = last_before(at)
        if i is not None:
            extra[i] = extra.get(i, 0.0) + secs
    new, now, run_key, used = [], 0.0, object(), 0.0
    for i, t in enumerate(times):
        until = times[i + 1] if i + 1 < len(times) else end
        d = max(0.0, until - t)
        new.append(now)
        if any(a <= t < b for a, b in drop):
            continue                          # cut out: apps opening or closing between scenes
        now += extra.get(i, 0.0)
        if any(a <= t < b for a, b in keep):
            run_key, used = object(), 0.0     # a kept moment: shown in full, and a fresh run after it
            now += d
            continue
        if keys[i] != run_key:
            run_key, used = keys[i], 0.0
        take = min(d, max(0.0, most - used))
        used += take
        now += take
    return new, now


def remap(t: float, times: list[float], new: list[float], new_end: float) -> float:
    """Where moment `t` of the recording lands after `shorten`."""
    import bisect

    i = bisect.bisect_right(times, t) - 1
    if i < 0:
        return 0.0
    nxt = new[i + 1] if i + 1 < len(new) else new_end
    return min(nxt, new[i] + (t - times[i]))


def raise_stage(hwnd: int) -> None:
    """Put the stage above the windows already open (the practice apps open above it next), without
    taking the keyboard: otherwise any other open window over the screen drops every frame."""
    if sys.platform != "win32":
        return
    import ctypes

    ctypes.windll.user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)  # TOP, no move/size/activate


def raise_stage_by_title() -> None:
    if sys.platform != "win32":
        return
    import ctypes

    h = ctypes.windll.user32.FindWindowW(None, STAGE_TITLE)
    if h:
        raise_stage(h)


TAG = "pauses shortened"


def end_card(size: tuple[int, int], score: str | None, lines: list[str] | None = None):
    """The closing picture: the name, the measured score (only when given: never made up), and how
    to check it yourself."""
    from PIL import Image, ImageDraw

    from . import skin

    w, h = size
    k = w / 1920
    out = Image.new("RGB", size, "#141A3A")
    d = ImageDraw.Draw(out)
    f_head = skin.font("Bricolage-700", int(84 * k))
    f_big = skin.font("Instrument-600", int(40 * k))
    f_small = skin.font("Instrument-500", int(28 * k))
    y = int(h * 0.30)
    d.text((w / 2, y), "Ctrl+Alt+Speak", font=f_head, fill="#FFFFFF", anchor="mm")
    y += int(110 * k)
    if score:
        d.text((w / 2, y), score, font=f_big, fill="#7CF3C9", anchor="mm")
    y += int(70 * k)                    # the score's line is kept free until there is a real score
    for line in lines or []:
        d.text((w / 2, y), line, font=f_small, fill="#C9CEE8", anchor="mm")
        y += int(46 * k)
    return out


def speech_track(events: list[tuple[float, str]], end: float, out: Path, synth=None, gap: float = 0.15) -> Path | None:
    """The assistant's own voice (Kokoro, on this PC) for what it said in the video, placed at the
    moment it said it, written to a WAV file. Never played through the speakers."""
    if not events:
        return None
    try:
        import numpy as np

        make = synth or __import__("freefall.voice", fromlist=["kokoro_synth"]).kokoro_synth("af_heart")
    except Exception:
        return None
    rate = 24000
    track = np.zeros(int((end + 3) * rate), dtype="float32")
    free_at = 0.0
    for t, text in events:
        samples, rate_ = make(text)
        a = np.asarray(samples, dtype="float32")
        if rate_ != rate:                               # Kokoro is 24 kHz; resample anything else crudely
            a = np.interp(np.linspace(0, len(a), int(len(a) * rate / rate_)), np.arange(len(a)), a).astype("float32")
        start = max(t, free_at)                         # never talk over itself
        i = int(start * rate)
        if i >= len(track):
            break
        n = min(len(a), len(track) - i)
        track[i:i + n] += a[:n]
        free_at = start + n / rate + gap
    from .voice import write_wav

    return write_wav(out, [(track, rate)])


def concat_list(frames: list[tuple[float, Path]], end: float) -> str:
    """An ffmpeg concat file: each picture held until the next one starts."""
    out = []
    for i, (t, path) in enumerate(frames):
        until = frames[i + 1][0] if i + 1 < len(frames) else end
        out.append(f"file '{path.as_posix()}'\nduration {max(0.04, until - t):.3f}")
    if frames:
        out.append(f"file '{frames[-1][1].as_posix()}'")       # ffmpeg needs the last one twice
    return "\n".join(out) + "\n"


def write_video(frames: list[tuple[float, object]], end: float, out: Path, audio: Path | None = None,
                gif_seconds: float | None = None) -> list[Path]:
    """MP4 at 1920x1080 (if ffmpeg is installed), with the speech track when given, and a GIF next to
    it. Returns what was written."""
    from PIL import Image

    written = []
    out.parent.mkdir(parents=True, exist_ok=True)
    work = out.parent / (out.stem + "-frames")
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir()
    paths = []
    for i, (t, pic) in enumerate(frames):
        if isinstance(pic, Path):
            paths.append((t, pic))           # already on disk
            continue
        p = work / f"{i:05d}.png"
        pic.save(p)
        paths.append((t, p))
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg and paths:
        (work / "list.txt").write_text(concat_list(paths, end), encoding="utf-8")
        mp4 = out.with_suffix(".mp4")
        fit = ("scale=1920:1080:force_original_aspect_ratio=decrease,"
               "pad=1920:1080:(ow-iw)/2:(oh-ih)/2:color=0x141A3A,fps=30")
        cmd = [ffmpeg, "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(work / "list.txt")]
        if audio is not None and Path(audio).exists():
            cmd += ["-i", str(audio), "-map", "0:v", "-map", "1:a", "-c:a", "aac", "-b:a", "128k", "-shortest"]
        # -t: the concat demuxer held the last picture about 3 s longer than its duration
        cmd += ["-t", f"{end:.3f}", "-vf", fit, "-c:v", "libx264", "-crf", "20", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(mp4)]
        r = subprocess.run(cmd)
        if r.returncode == 0:
            written.append(mp4)
    if frames:
        gif = out.with_suffix(".gif")
        small, durations = [], []
        # The GIF is a thumbnail: at most about 4 pictures a second (a full-rate one ran to thousands)
        last_t = None
        picks = []
        last_i = max((i for i, (t, _) in enumerate(frames) if gif_seconds is None or t < gif_seconds), default=0)
        for i in range(last_i + 1):
            if last_t is None or frames[i][0] - last_t >= GIF_STEP_S or i == last_i:
                picks.append(i)
                last_t = frames[i][0]
        for n, i in enumerate(picks):
            t, pic = frames[i]
            until = frames[picks[n + 1]][0] if n + 1 < len(picks) else (
                min(end, gif_seconds) if gif_seconds is not None else end)
            im = Image.open(pic) if isinstance(pic, Path) else pic.copy()
            im.thumbnail((800, 800))
            small.append(im.convert("RGB").convert("P", palette=1, colors=255))
            durations.append(max(60, int((until - t) * 1000)))
        small[0].save(gif, save_all=True, append_images=small[1:], duration=durations, loop=0, optimize=True)
        written.append(gif)
    shutil.rmtree(work, ignore_errors=True)
    return written


# ------------------------------------------------------------------ the stage (bar + backdrop)
def stage_file() -> Path:
    return Path.home() / ".freefall" / "demo-stage.json"


def run_stage(seconds: float) -> int:
    """The bar (with its overlays visible to the recorder) and the plain stage behind the apps.
    The driver writes {"state", "caption"} to stage_file(); the bar shows it."""
    os.environ["FREEFALL_SHOW_BAR"] = "1"
    from PySide6 import QtCore, QtGui, QtWidgets

    from . import bar
    from .orb import View

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    l, t, r, b = work_area()
    ratio = app.primaryScreen().devicePixelRatio() or 1.0
    back = QtWidgets.QWidget(None, QtCore.Qt.FramelessWindowHint | QtCore.Qt.Tool)
    back.setWindowTitle(STAGE_TITLE)
    back.setAttribute(QtCore.Qt.WA_ShowWithoutActivating)
    pal = back.palette()
    pal.setColor(QtGui.QPalette.Window, QtGui.QColor(STAGE_COLOUR))
    back.setPalette(pal)
    back.setAutoFillBackground(True)
    back.setGeometry(int(l / ratio), int(t / ratio), int((r - l) / ratio), int((b - t) / ratio))
    if os.environ.get("FREEFALL_FILM") == "1":          # a desktop's wallpaper behind the apps
        from . import film

        paper = QtWidgets.QLabel(back)
        pix = QtGui.QPixmap(str(film.wallpaper_file((r - l, b - t))))
        pix.setDevicePixelRatio(ratio)
        paper.setPixmap(pix)
        paper.setGeometry(0, 0, int((r - l) / ratio), int((b - t) / ratio))
    back.show()
    raise_stage(int(back.winId()))
    g = bar.GlassBar(on_tap=lambda: None, wake_word="chotu")
    seen = {"m": 0.0}

    def poll():
        p = stage_file()
        try:
            m = p.stat().st_mtime
            if m != seen["m"]:
                seen["m"] = m
                d = json.loads(p.read_text(encoding="utf-8"))
                g.views.put(View(str(d.get("state", "asleep")), str(d.get("caption", ""))))
                if d.get("quit"):
                    QtCore.QTimer.singleShot(300, lambda: (g.close(), back.close()))
        except (OSError, ValueError):
            pass

    timer = QtCore.QTimer()
    timer.timeout.connect(poll)
    timer.start(100)
    QtCore.QTimer.singleShot(int(seconds * 1000), lambda: (g.close(), back.close()))
    g.loop()
    return 0


def tell(state: str, text: str = "", quit_: bool = False) -> None:
    p = stage_file()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"state": state, "caption": text, "quit": quit_, "t": time.time()}), encoding="utf-8")


def start_stage(seconds: float) -> subprocess.Popen:
    from .showcase import _python

    stage_file().unlink(missing_ok=True)
    p = subprocess.Popen([_python(True), "-m", "freefall", "demo", "--stage", "--seconds", str(seconds)])
    until = time.time() + 15
    while time.time() < until and stage_box() is None:
        time.sleep(0.3)
    return p


# ------------------------------------------------------------------ the run
def spoken(question: str) -> str:
    """What the assistant says out loud for a question: the question when it reads as a sentence,
    else a plain one (the log form names coordinates and scores)."""
    q = " ".join((question or "").split())
    if q and not any(ch.isdigit() for ch in q.replace("1x", "")) and "risk" not in q:
        return q
    if "again" in q:
        return "That button was already pressed. Press it again?"
    return "Should I go ahead with this step?"          # neutral: never claims what the step does


def record_scenes(folder: Path, out: Path, model: str | None, live: bool, say=print,
                  score: str | None = None, voice: bool = True, only: list[str] | None = None,
                  film: bool = False) -> dict:
    """Run the scenes on the stage and record them. Without `live` (the stage check), opens
    the first scene's apps for 3 s and records, with no model."""
    from PIL import Image

    folder.mkdir(parents=True, exist_ok=True)
    from . import showcase
    from .orb import ASKING, HEARD, LISTENING, WORKING
    from .record import WindowRecorder, grab_box
    from .safety import voiceconfirm as vc

    plan = scenes(only=only) if live else scenes(only=only)[:1]
    if film:
        os.environ["FREEFALL_FILM"] = "1"               # the stage shows a wallpaper
    stage = start_stage(60.0 + sum(s.budget_s * 3 for s, _ in plan))
    raw = out.parent / (out.stem + "-raw")
    shutil.rmtree(raw, ignore_errors=True)
    if film:
        from . import film as filming

        rec = filming.Film(out.with_name(out.stem + "-raw.mkv"), work_area(), probe=film_probe)
    else:
        rec = WindowRecorder(STAGE_TITLE, every=1 / 12, box_of=stage_box, grab=grab_box, spool=raw)
    marks: list[tuple[float, int]] = []                 # (time, scene index) for the captions
    speech: list[tuple[float, str]] = []                # (time, words) the assistant says out loud
    keep: list[tuple[float, float]] = []                # moments shown in full: a question, a result
    drop: list[tuple[float, float]] = []                # cut out: empty stage, windows opening or closing
    cut_from = 0.0                                      # start of the stretch to cut before the next scene
    hold: list[tuple[float, float]] = []                # (time, seconds) a question stays on screen
    now = lambda: time.monotonic() - (rec.t0 if film else rec._t0)
    results = []
    rec.start()
    try:
        for i, (scene, task) in enumerate(plan):
            marks.append((now(), i))
            raise_stage_by_title()                   # above anything that came up since; its apps open above it
            os.environ["FREEFALL_PLACES"] = json.dumps(LAYOUTS.get(task.key, {}))
            try:
                procs, files = showcase.open_apps(task, folder, 300)
            finally:
                os.environ.pop("FREEFALL_PLACES", None)
            drop.append((cut_from, now() + 0.3))         # straight to this scene, fully drawn, bar updated
            keep.append((now(), now() + 2.0))            # the request being heard
            try:
                tell(LISTENING, 'Say "chotu"')
                time.sleep(0.8)
                tell(HEARD, f"“{task.prompt[:90]}”")
                time.sleep(1.2)
                tell(WORKING, task.name)
                if not live:
                    time.sleep(3)
                    results.append({"task": task.key, "passed": None})
                    continue
                done = {}

                def go():
                    done["info"] = showcase.run_agent(model, task, folder / "runs", 240, ["--max-turns", "20"])

                th = threading.Thread(target=go, daemon=True)
                th.start()
                asking = False
                while th.is_alive():
                    q = None
                    try:
                        for f in (vc.ask_dir()).glob("*.ask"):
                            q = json.loads(f.read_text(encoding="utf-8")).get("question")
                    except (OSError, ValueError):
                        q = None
                    if q and not asking:
                        tell(ASKING, f'{spoken(q)}  Say "yes" or "no"')
                        speech.append((now(), spoken(q)))
                        said_s = 0.5 + 0.42 * len(spoken(q).split())
                        keep.append((now(), now() + said_s))          # while it is said
                        asked_at = now()
                        asking = True
                    elif not q and asking:
                        # The practice user answers at once: keep the question on the bar a moment so
                        # it is in a frame, and hold that frame while the question is spoken.
                        time.sleep(max(0.0, asked_at + 0.4 - now()))
                        hold.append((now() - 0.05, said_s))
                        tell(HEARD, "Answer: yes" if task.answer else "Answer: no")
                        time.sleep(0.8)
                        tell(WORKING, task.name)
                        asking = False
                    time.sleep(0.15)
                states = {k: showcase.demodesk.read_state(f) for k, f in files.items()}
                info = done.get("info", {})
                ok, why = (showcase.show_check(task, states, info) if task.show else task.check(states))
                results.append({"task": task.key, "passed": ok, "why": why})
                tell(LISTENING, "Done." if ok else "That did not work.")
                speech.append((now(), "Done." if ok else "That did not work."))
                keep.append((now() - 1.0, now() + DONE_HOLD_S))   # the result on screen
                cut_from = now() + DONE_HOLD_S
                time.sleep(2.0)
            finally:
                showcase.close_apps(procs)
                time.sleep(0.6)
    finally:
        end = rec.stop()
        tell("asleep", "", quit_=True)
        try:
            stage.wait(10)
        except subprocess.TimeoutExpired:
            stage.kill()
    if film:
        drop.append((cut_from, end + 1.0))
        # what the render needs, kept beside the raw take: a failed render can be redone from it
        rec.out.with_name(rec.out.stem + "-cuts.json").write_text(json.dumps(
            {"keep": keep, "skip": drop, "speech": speech, "results": results}), encoding="utf-8")
        for r in results:
            print(f"scene {r['task']}: {'pass' if r['passed'] else 'FAIL'}  {r['why']}", flush=True)
        info = filming.render(rec.out, out, keep=keep, skip=drop,
                              audio_events=speech if (voice and live) else None,
                              end_card=lambda size: end_card(size, score, [
                                  "Every task checked exactly, in practice apps with made-up data",
                                  "Run the same tasks yourself: python -m freefall opentest"]),
                              gif=out.with_suffix(".gif"))
        rec.out.unlink(missing_ok=True)
        rec.out.with_suffix(".json").unlink(missing_ok=True)
        return {"frames": rec.frames, "dropped": rec.dropped, "seconds": round(info["seconds"], 1),
                "results": results, "written": [str(out), str(out.with_suffix(".gif"))], **info}
    # Pauses shortened: a stretch where nothing below the bar changes is held at most MAX_HOLD_S.
    times = [t for t, _ in rec.frames]
    keys = []
    for _, raw_path in rec.frames:
        with Image.open(raw_path) as pic:
            cut = int(pic.height * BAND / 672)
            keys.append(hash(pic.crop((0, cut, pic.width, pic.height)).tobytes()))
    drop.append((cut_from, end + 1.0))                  # after the last "Done."
    new, new_end = shorten(times, keys, keep, end, drop=drop, hold=hold)
    frames = []
    shown = out.parent / (out.stem + "-shown")
    shutil.rmtree(shown, ignore_errors=True)
    shown.mkdir(parents=True, exist_ok=True)
    size = None
    for n, (t, raw_path) in enumerate(rec.frames):
        nxt = new[n + 1] if n + 1 < len(new) else new_end
        if nxt - new[n] <= 0:
            continue                                  # held long enough already
        idx = max((i for m, i in marks if m <= t), default=0)
        mark = max((m for m, i in marks if m <= t), default=0.0)
        scene, task = plan[idx]
        with Image.open(raw_path) as pic:
            framed = caption(pic.convert("RGB"), [scene.shows, request_line(scene, task.prompt)], idx + 1, len(plan),
                             took=t - mark)
        size = framed.size
        path = shown / f"{n:05d}.png"
        framed.save(path, compress_level=1)       # one picture in memory at a time
        frames.append((new[n], path))
    speech = [(remap(t, times, new, new_end), words) for t, words in speech]
    end = new_end
    if frames:
        card = end_card(size, score, ["Every task checked exactly, in practice apps with made-up data",
                                      "Run the same tasks yourself: python -m freefall opentest"])
        frames.append((end, card))
        end += END_CARD_S
    audio = speech_track(speech, end, out.with_suffix(".wav")) if (voice and live and frames) else None
    written = write_video(frames, end, out, audio, gif_seconds=GIF_SECONDS) if frames else []
    shutil.rmtree(raw, ignore_errors=True)
    shutil.rmtree(shown, ignore_errors=True)
    return {"frames": len(rec.frames), "dropped": rec.skipped, "seconds": round(end, 1), "results": results,
            "written": [str(p) for p in written]}
