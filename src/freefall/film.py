"""The demo as a film: a steady 30 fps recording of the stage, then a camera pass.

Recording (Film): one screen grab of the stage per frame, straight into a lossless-quality video
file, with a small track of where our windows and our pointer were in that frame. Before every
frame the windows above the stage are checked as for the demo: when anything that is not ours is
on the stage the frame is written as plain wallpaper instead, so nothing of the person's can be
in the file, and the frame is marked.

Camera (render): the recorded stage in a 16:9 frame, a camera that eases towards where the work
is (the window our pointer is in) and back out between apps, long waits played faster with a
smooth ramp and a small "4×" mark while faster, and the voice track under it.
"""
from __future__ import annotations

import json
import math
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

FPS = 24           # a stage-sized screen grab takes about 37 ms here: 24 steady beats 30 uneven
OUT_FPS = 60
OUT_SIZE = (1920, 1080)
MAX_ZOOM = 1.42          # closer softens the picture (a 1080p screen is recorded)
MAX_SPEED = 5.0          # a wait is played at most this much faster


# ------------------------------------------------------------------ the wallpaper
def wallpaper(size: tuple[int, int], seed: int = 4):
    """An original soft gradient: teal low left, indigo high right, a warm glow low right."""
    import numpy as np
    from PIL import Image

    w, h = size
    hexc = lambda c: np.array([int(c[i:i + 2], 16) for i in (1, 3, 5)], np.float32) / 255  # noqa: E731
    lin = lambda c: np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)  # noqa: E731
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    x /= w
    y /= h
    acc = np.zeros((h, w, 3), np.float32) + lin(hexc("#0E1B2B")) * 0.25
    weight = np.zeros((h, w, 1), np.float32) + 0.25
    for cx, cy, sx, sy, col, a in ((0.0, 1.0, 0.55, 0.75, "#1F8A6E", 1.0), (1.0, 0.0, 0.6, 0.7, "#3046A8", 1.0),
                                   (0.95, 1.0, 0.45, 0.45, "#E7A35A", 0.8), (0.35, 0.1, 0.35, 0.35, "#2B6E8F", 0.6)):
        wt = a * np.exp(-(((x - cx) / sx) ** 2 + ((y - cy) / sy) ** 2))[..., None]
        acc += lin(hexc(col)) * wt
        weight += wt
    c = acc / weight
    c = np.where(c <= 0.0031308, c * 12.92, 1.055 * np.power(np.clip(c, 0, None), 1 / 2.4) - 0.055) * 255
    c += np.random.default_rng(seed).normal(0, 1.6, (h, w, 1))          # a little grain: no banding
    return Image.fromarray(np.clip(c, 0, 255).astype(np.uint8))


def wallpaper_file(size: tuple[int, int]) -> Path:
    p = Path.home() / ".freefall" / f"stage-wallpaper-{size[0]}x{size[1]}.png"
    if not p.exists():
        p.parent.mkdir(parents=True, exist_ok=True)
        wallpaper(size).save(p)
    return p


# ------------------------------------------------------------------ recording
@dataclass
class Film:
    """Record the stage at a steady frame rate. `probe()` looks at the windows once per frame: it
    returns what to remember about the frame (where our windows, bar and pointer are) while only
    our windows are on the stage, else None, and then the frame is written as plain wallpaper."""
    out: Path
    box: tuple[int, int, int, int]
    probe: object = None
    fps: int = FPS
    frames: int = 0
    dropped: int = 0
    tracks: list = field(default_factory=list)

    def start(self) -> None:
        l, t, r, b = self.box
        self.size = (r - l, b - t)
        self.out.parent.mkdir(parents=True, exist_ok=True)
        self.proc = subprocess.Popen(
            ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgra", "-s", f"{self.size[0]}x{self.size[1]}",
             "-r", str(self.fps), "-i", "-", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "10",
             "-pix_fmt", "yuv444p", str(self.out)], stdin=subprocess.PIPE)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self.t0 = time.monotonic()
        self._thread.start()

    def now(self) -> float:
        return time.monotonic() - self.t0

    def _loop(self) -> None:
        import mss

        from PIL import Image

        l, t, r, b = self.box
        blank = Image.open(wallpaper_file(self.size)).convert("RGBA")
        blank = blank.tobytes("raw", "BGRA")
        last = blank
        with mss.mss() as grab:
            while not self._stop.is_set():
                due = self.frames / self.fps
                now = self.now()
                if now < due:
                    time.sleep(min(due - now, 0.01))
                    continue
                if now - due > 1.0 / self.fps:      # behind: repeat the last frame, keep the clock
                    self._write(last, self.tracks[-1] if self.tracks else {})
                    continue
                info = self.probe() if self.probe else {}
                if info is not None:
                    shot = grab.grab({"left": l, "top": t, "width": r - l, "height": b - t})
                    last = bytes(shot.bgra)
                else:
                    last, info = blank, {"foreign": True}
                    self.dropped += 1
                self._write(last, info)

    def _write(self, raw: bytes, info: dict) -> None:
        try:
            self.proc.stdin.write(raw)
        except (BrokenPipeError, OSError):
            self._stop.set()
            return
        self.tracks.append({"t": round(self.frames / self.fps, 3), **info})
        self.frames += 1

    def stop(self) -> float:
        self._stop.set()
        self._thread.join(5)
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        self.proc.wait(60)
        self.out.with_suffix(".json").write_text(json.dumps({"fps": self.fps, "box": self.box, "frames": self.tracks}),
                                                encoding="utf-8")
        return self.frames / self.fps


# ------------------------------------------------------------------ the camera
def smooth(values: list[float], dt: float, omega: float) -> list[float]:
    """A critically damped spring through `values`: eases in and out, never overshoots."""
    out, x, v = [], values[0] if values else 0.0, 0.0
    for target in values:
        a = omega * omega * (target - x) - 2 * omega * v
        v += a * dt
        x += v * dt
        out.append(x)
    return out


def focus_rects(track: list[dict], stage: tuple[int, int], look: float = 1.2) -> list[tuple[float, float, float, float]]:
    """For each recorded frame, the part of the stage the camera wants: the window the pointer
    is in, when it stays in one window for the whole time around this frame; else the stage."""
    full = (0.0, 0.0, float(stage[0]), float(stage[1]))
    n = len(track)
    span = track[-1]["t"] - track[0]["t"] if n > 1 else 0
    fps = (n - 1) / span if span > 0 else FPS        # two frames can share a time stamp
    span = int(look * fps)
    where = []
    for f in track:
        p, wins = f.get("pointer"), f.get("windows") or {}
        hit = None
        if p:
            for name, (l, t, r, b) in wins.items():
                if l <= p[0] < r and t <= p[1] < b:
                    hit = (name, (l, t, r, b))
                    break
        where.append(hit)
    out = []
    for i in range(n):
        near = [w for w in where[max(0, i - span): i + span + 1]]
        names = {w[0] for w in near if w}
        if len(names) == 1 and all(near):
            out.append(tuple(float(v) for v in where[i][1]) if where[i] else full)
        else:
            out.append(full)
    return out


def camera(rects, stage: tuple[int, int], fps: float, aspect: float = 16 / 9) -> list[tuple[float, float, float]]:
    """Centre x, centre y and zoom for each frame, eased. Zoom 1 shows the whole stage width."""
    sw, sh = stage
    base = max(1.0, (sw / aspect) / sh) if sw / sh > aspect else max(1.0, sh * aspect / sw)
    cx, cy, zs = [], [], []
    for l, t, r, b in rects:
        w, h = (r - l) * 1.10, (b - t) * 1.10              # a margin round the window
        z = max(base, min(MAX_ZOOM, sw / max(w, h * aspect)))
        cx.append((l + r) / 2)
        cy.append((t + b) / 2)
        zs.append(math.log(z))
    dt = 1.0 / fps
    cx, cy, zs = smooth(cx, dt, 2.6), smooth(cy, dt, 2.6), smooth(zs, dt, 2.6)
    out = []
    for x, y, lz in zip(cx, cy, zs):
        z = math.exp(lz)
        vw = sw / z
        vh = vw / aspect
        x = min(max(x, vw / 2), sw - vw / 2)                # never past the stage's edge
        y = min(max(y, vh / 2), sh - vh / 2)
        out.append((x, y, z))
    return out


def speeds(keys: list, fps: float, keep: list[tuple[float, float]], most: float = MAX_SPEED,
           still: float = 0.7) -> list[float]:
    """Playback speed for each recorded frame: 1 while anything changes, or inside `keep`; a wait
    (the picture unchanged longer than `still` seconds) ramps up to `most` and back down."""
    n = len(keys)
    run = [0] * n                       # frames the picture has been unchanged up to here
    for i in range(1, n):
        run[i] = run[i - 1] + 1 if keys[i] == keys[i - 1] else 0
    ahead = [0] * n                     # frames it stays unchanged from here
    for i in range(n - 2, -1, -1):
        ahead[i] = ahead[i + 1] + 1 if keys[i] == keys[i + 1] else 0
    want = []
    for i in range(n):
        t = i / fps
        if any(a <= t < b for a, b in keep) or (run[i] + ahead[i]) / fps < still * 2:
            want.append(1.0)
        else:
            want.append(most)
    # ease the changes of speed over about a third of a second
    eased = smooth([math.log(v) for v in want], 1.0 / fps, 7.0)
    return [max(1.0, math.exp(v)) for v in eased]


def schedule(sp: list[float], fps: float, out_fps: float, skip=()) -> list[tuple[float, float]]:
    """For each output frame: (source time, speed). Source time advances by speed / out_fps;
    stretches in `skip` (apps opening and closing between scenes) are cut out."""
    n = len(sp)
    end = (n - 1) / fps
    out, t = [], 0.0
    while t <= end:
        for a, b in skip:
            if a <= t < b:
                t = b
        if t > end:
            break
        s = sp[min(n - 1, int(t * fps))]
        out.append((t, s))
        t += s / out_fps
    return out


def source_time(times: list[float], out_fps: float, at: float) -> float:
    """Source time shown at output time `at` (for placing speech on the film)."""
    i = min(len(times) - 1, max(0, int(at * out_fps)))
    return times[i]


def output_time(times: list[float], out_fps: float, src: float) -> float:
    """First output time showing source time `src`."""
    import bisect

    return bisect.bisect_left(times, src) / out_fps


# ------------------------------------------------------------------ the render
def frame_keys(raw: Path, size: tuple[int, int], skip_top: int = 0) -> list[bytes]:
    """A small fingerprint of each recorded frame (the bar's band left out), for finding waits."""
    import hashlib

    w, h = 192, max(2, round(192 * (size[1] - skip_top) / size[0]))
    crop = f"crop={size[0]}:{size[1] - skip_top}:0:{skip_top}," if skip_top else ""
    proc = subprocess.Popen(["ffmpeg", "-v", "error", "-i", str(raw), "-vf", f"{crop}scale={w}:{h}:flags=area",
                             "-f", "rawvideo", "-pix_fmt", "gray", "-"], stdout=subprocess.PIPE)
    keys, n = [], w * h
    while True:
        b = proc.stdout.read(n)
        if len(b) < n:
            break
        # coarse: a caret's blink or a 1-level change does not count as a change
        keys.append(hashlib.blake2b(bytes(v >> 3 for v in b), digest_size=8).digest())
    proc.wait()
    return keys


def _badge(img, speed: float, k: float):
    """A small, quiet "4×" mark while a wait is played faster."""
    from PIL import ImageDraw

    from . import skin

    a = max(0.0, min(1.0, (speed - 1.3) / 0.7))
    if a <= 0:
        return img
    img = img.convert("RGBA")
    over = img.copy()
    d = ImageDraw.Draw(over)
    f = skin.font("Instrument-600", int(22 * k))
    text = f"{round(speed)}\u00d7" if speed >= 1.95 else f"{speed:.1f}\u00d7"
    tw = d.textlength(text, font=f)
    pad, h = int(12 * k), int(36 * k)
    x1, y1 = img.width - int(28 * k), img.height - int(28 * k)
    x0, y0 = x1 - tw - 2 * pad - int(22 * k), y1 - h
    d.rounded_rectangle((x0, y0, x1, y1), radius=h // 2, fill=(15, 20, 30, 170))
    # two small play triangles, then the factor
    tx, ty = x0 + pad, y0 + h / 2
    for dx in (0, int(9 * k)):
        d.polygon([(tx + dx, ty - 6 * k), (tx + dx + 8 * k, ty), (tx + dx, ty + 6 * k)], fill=(255, 255, 255, 230))
    d.text((tx + int(22 * k), ty), text, font=f, fill=(255, 255, 255, 235), anchor="lm")
    from PIL import Image

    return Image.blend(img, over, a).convert("RGB")


def render(raw: Path, out: Path, keep: list[tuple[float, float]] = (), skip=(), audio_events=None, synth=None,
           end_card=None, end_s: float = 3.0, gif: Path | None = None, gif_seconds: float = 20.0) -> dict:
    """The film from a recording: camera, speed ramps, the bar fixed at the top, the voice."""
    from PIL import Image

    meta = json.loads(raw.with_suffix(".json").read_text(encoding="utf-8"))
    fps, (l, t, r, b) = meta["fps"], meta["box"]
    track = meta["frames"]
    stage = (r - l, b - t)
    bars = [f.get("bar") for f in track]
    band = max((bb[3] for bb in bars if bb), default=0)
    keys = frame_keys(raw, stage, skip_top=band)
    n = min(len(keys), len(track))
    track, keys = track[:n], keys[:n]
    cam = camera(focus_rects(track, stage), stage, fps)
    sp = speeds(keys, fps, list(keep))
    sched = schedule(sp, fps, OUT_FPS, skip=list(skip))
    times = [s for s, _ in sched]
    W, H = OUT_SIZE
    k = W / 1920
    paper = Image.open(wallpaper_file(stage)).convert("RGB")
    base_scale = W / (stage[1] * 16 / 9)              # how the stage is shown when not zoomed

    enc = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(OUT_FPS),
           "-i", "-"]
    speech = None
    if audio_events:
        from .demo import speech_track

        placed = [(output_time(times, OUT_FPS, at), text) for at, text in audio_events]
        speech = speech_track(placed, len(times) / OUT_FPS + end_s, out.with_suffix(".wav"), synth=synth)
    if speech:
        enc += ["-i", str(speech), "-c:a", "aac", "-b:a", "160k"]
    enc += ["-c:v", "libx264", "-preset", "slow", "-crf", "17", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
            "-shortest" if speech else "-an", str(out)]
    enc = [a for a in enc if a != "-an"] if speech else enc
    sink = subprocess.Popen(enc, stdin=subprocess.PIPE)
    src = subprocess.Popen(["ffmpeg", "-v", "error", "-i", str(raw), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                           stdout=subprocess.PIPE)
    size = stage[0] * stage[1] * 3
    cur_i, cur, good = -1, None, None
    hidden = [("windows" not in f and "bar" not in f) for f in meta["frames"]]   # something not ours was there
    gif_frames = []
    for j, (s, speed) in enumerate(sched):
        i = min(n - 1, int(round(s * fps)))
        while cur_i < i:
            buf = src.stdout.read(size)
            if len(buf) < size:
                break
            cur, cur_i = Image.frombytes("RGB", stage, buf), cur_i + 1
            if not (cur_i < len(hidden) and hidden[cur_i]) or good is None:
                good = cur
        frame = good.copy()             # a hidden frame shows the last one that was ours, not a flash
        bar = bars[cur_i] if cur_i < len(bars) else None
        bar_pic = None
        if bar:
            bar_pic = frame.crop(tuple(bar))
            frame.paste(paper.crop(tuple(bar)), tuple(bar[:2]))     # the bar rides on top, not in the zoom
        # camera, at the exact (fractional) source time
        fi = min(n - 1, s * fps)
        a, c = int(fi), min(n - 1, int(fi) + 1)
        u = fi - a
        x, y, z = (cam[a][q] * (1 - u) + cam[c][q] * u for q in range(3))
        vw = stage[0] / z
        vh = vw * 9 / 16
        vw, vh = min(vw, stage[0]), min(vh, stage[1])
        x = min(max(x, vw / 2), stage[0] - vw / 2)          # rounding must not push the view off the stage
        y = min(max(y, vh / 2), stage[1] - vh / 2)
        box = (max(0.0, x - vw / 2), max(0.0, y - vh / 2), min(stage[0], x + vw / 2), min(stage[1], y + vh / 2))
        picture = frame.resize((W, H), Image.LANCZOS, box=box)
        if bar_pic is not None:
            bw, bh = bar_pic.size
            sc = base_scale
            bp = bar_pic.resize((round(bw * sc), round(bh * sc)), Image.LANCZOS)
            picture.paste(bp, ((W - bp.width) // 2, round(bar[1] * sc)))
        picture = _badge(picture, speed, k)
        sink.stdin.write(picture.tobytes())
        if gif and j / OUT_FPS < gif_seconds and j % 6 == 0:
            gif_frames.append(picture.resize((960, 540), Image.LANCZOS))
    if end_card is not None:
        card = end_card((W, H)).convert("RGB").tobytes()
        for _ in range(int(end_s * OUT_FPS)):
            sink.stdin.write(card)
    sink.stdin.close()
    sink.wait()
    src.stdout.close()
    src.wait()
    if gif and gif_frames:
        gif_frames[0].save(gif, save_all=True, append_images=gif_frames[1:], duration=100, loop=0, optimize=True)
    return {"seconds": len(times) / OUT_FPS + (end_s if end_card else 0), "source_seconds": n / fps,
            "faster_share": sum(1 for _, v in sched if v > 1.3) / max(1, len(sched))}
