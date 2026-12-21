"""The look of Ctrl+Alt+Speak: every pixel the user sees is drawn here.

Pure Pillow, no window code, so the same pictures can be drawn (and tested)
on any machine. A window host only has to put the returned RGBA picture on
screen. All sizes are in "design pixels" and multiplied by ``scale`` (1.0 at
100% Windows scaling, 1.5 at 150%).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

INK = (20, 26, 58)
INK_DEEP = (11, 14, 36)
PAPER = (237, 240, 247)
VIOLET = (107, 77, 255)
MINT = (25, 201, 154)
AMBER = (245, 163, 0)
ROSE = (229, 71, 107)
MUTED = (150, 158, 196)

IDLE, LISTENING, WORKING, ASKING, DONE, STOPPED, READY = (
    "idle", "listening", "working", "asking", "done", "stopped", "ready")
ACCENT = {IDLE: VIOLET, LISTENING: VIOLET, WORKING: MINT, ASKING: AMBER,
          DONE: MINT, STOPPED: ROSE, READY: VIOLET}
REST_W, BUSY_W = 340, 600   # two widths only: at rest, and doing something (it no longer jumps between five)

BAR_H = 60          # height of the bar itself
PAD = 30            # clear space around it for glow and shadow
SS = 3              # drawn this many times larger, then shrunk (smooth edges)
_FONTS = Path(__file__).parent / "assets" / "fonts"


@dataclass(frozen=True)
class BarView:
    """What the bar shows right now."""
    state: str = IDLE
    title: str = ""          # main line: the user's words, or what is happening
    detail: str = ""         # small line under it
    partial: str = ""        # words still being heard (shown dimmer)
    phase: float = 0.0       # 0..1, loops; drives the moving parts
    level: float = 0.0       # 0..1 mic loudness
    stop_hot: bool = False   # pointer is over Stop
    width: int = 0           # design width while the pill grows or shrinks (0: the state's own width)


@lru_cache(maxsize=64)
def font(name: str, px: int) -> ImageFont.FreeTypeFont:
    try:
        return ImageFont.truetype(str(_FONTS / f"{name}.ttf"), px)
    except OSError:  # fonts missing: still show something
        return ImageFont.load_default(px)


def _rgba(rgb, a=255):
    return (rgb[0], rgb[1], rgb[2], int(a))


def _mix(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def _fit_end(draw, text, fnt, width):
    """Cut text at the end: a status line ("Typing in Mail - New message - ...") reads from its start."""
    if draw.textlength(text, font=fnt) <= width:
        return text
    words = text.split(" ")
    while len(words) > 1:
        words.pop()
        cut = " ".join(words).rstrip(" -–—,:") + " …"
        if draw.textlength(cut, font=fnt) <= width:
            return cut
    while text and draw.textlength(text + "…", font=fnt) > width:
        text = text[:-1]
    return text + "…"


def _fit(draw, text, fnt, width):
    """Cut text from the left so the newest words stay visible."""
    if draw.textlength(text, font=fnt) <= width:
        return text
    words = text.split(" ")
    while len(words) > 1:
        words.pop(0)
        cut = "… " + " ".join(words)
        if draw.textlength(cut, font=fnt) <= width:
            return cut
    while text and draw.textlength("…" + text, font=fnt) > width:
        text = text[1:]
    return "…" + text


def bar_width(view: BarView) -> int:
    """Design width of the bar for a view: one width at rest, one when busy."""
    if view.width:
        return view.width
    return REST_W if view.state in (IDLE, READY) else BUSY_W


def stop_box(view: BarView, scale: float = 1.0):
    """Where Stop is inside the returned picture (left, top, right, bottom). Only while a task
    works (or asks yes / no): a Stop next to "Listening" had nothing to stop."""
    if view.state not in (WORKING, ASKING) or view.width:
        return None
    w = bar_width(view)
    r = PAD + w - 10
    wide = 132 if view.state == ASKING else 86
    return tuple(int(v * scale) for v in (r - wide, PAD + 10, r, PAD + BAR_H - 10))


@lru_cache(maxsize=32)
def _chrome(state: str, w: int, scale: float):
    """The parts that never move, made once: (shadow, glow at full power, body)."""
    k = scale * SS
    W, H = int((w + 2 * PAD) * k), int((BAR_H + 2 * PAD) * k)
    out = (int((w + 2 * PAD) * scale), int((BAR_H + 2 * PAD) * scale))
    box = (PAD * k, PAD * k, (PAD + w) * k, (PAD + BAR_H) * k)
    rad = BAR_H * k / 2
    accent = ACCENT.get(state, VIOLET)

    sh = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle(
        (box[0], box[1] + 8 * k, box[2], box[3] + 8 * k), rad, fill=(5, 7, 24, 150))
    shadow = sh.filter(ImageFilter.GaussianBlur(10 * k)).resize(out, Image.BILINEAR)

    gl = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(gl).rounded_rectangle(box, rad, outline=_rgba(accent), width=int(9 * k))
    gl = gl.filter(ImageFilter.GaussianBlur(10 * k))
    gl.alpha_composite(gl)
    glow = gl.resize(out, Image.BILINEAR)

    # Body: deep ink, a little lighter at the top, like dark glass.
    body = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    grad = Image.linear_gradient("L").resize((W, H))
    top, bottom = _mix(INK, (60, 68, 120), 0.35), INK_DEEP
    col = Image.merge("RGBA", [
        grad.point(lambda v, a=top[i], b=bottom[i]: int(a + (b - a) * v / 255))
        for i in range(3)] + [Image.new("L", (W, H), 244)])
    mask = Image.new("L", (W, H), 0)
    ImageDraw.Draw(mask).rounded_rectangle(box, rad, fill=255)
    body.paste(col, (0, 0), mask)
    # Hairline rim, brighter at the top.
    rim = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(rim).rounded_rectangle(box, rad, outline=(255, 255, 255, 255),
                                          width=max(1, int(1.2 * k)))
    fade = Image.linear_gradient("L").resize((W, H)).point(lambda v: int(70 - v * 0.2))
    rim.putalpha(ImageChops.multiply(rim.getchannel("A"), fade))
    body.alpha_composite(rim)
    return shadow, glow, body.resize(out, Image.LANCZOS)


def render_bar(view: BarView, scale: float = 1.0) -> Image.Image:
    """One frame of the bar. The still parts are cached, so a frame is cheap."""
    scale = round(scale, 3)
    k = scale * SS
    w = bar_width(view)
    W, H = int((w + 2 * PAD) * k), int((BAR_H + 2 * PAD) * k)
    accent = ACCENT.get(view.state, VIOLET)
    shadow, glow, body = _chrome(view.state, w, scale)
    frame = shadow.copy()
    if view.state not in (IDLE, READY):
        # The glow breathes with the phase and the mic level.
        breath = 0.5 + 0.5 * math.sin(view.phase * 2 * math.pi)
        power = min(1.0, 0.45 + 0.3 * breath + 0.25 * view.level)
        g = glow.copy()
        g.putalpha(glow.getchannel("A").point(lambda v: int(v * power)))
        frame.alpha_composite(g)
    frame.alpha_composite(body)
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))   # moving parts and words
    d = ImageDraw.Draw(img)

    cy = (PAD + BAR_H / 2) * k
    x = (PAD + 12) * k

    # The mark on the left: a round "key" that shows what it is doing.
    mr = 18 * k
    mcx = x + mr
    d.ellipse((mcx - mr, cy - mr, mcx + mr, cy + mr), fill=_rgba(accent, 46),
              outline=_rgba(accent, 200), width=max(1, int(1.5 * k)))
    if view.state in (IDLE, LISTENING, READY):
        # Five voice bars (getting ready: a slow, calm wave).
        for i in range(5):
            if view.state == READY:
                wob = 0.5 + 0.5 * math.sin((view.phase + i * 0.12) * 2 * math.pi)
                hgt = (3 + 6 * wob) * k
            elif view.state == LISTENING:
                wob = 0.5 + 0.5 * math.sin((view.phase * 2 + i * 0.19) * 2 * math.pi)
                hgt = (4 + (5 + 9 * view.level) * wob + (3 if i in (1, 3) else 0)) * k
            else:
                hgt = (3, 6, 9, 6, 3)[i] * k
            bx = mcx + (i - 2) * 5.2 * k
            d.rounded_rectangle((bx - 1.5 * k, cy - hgt, bx + 1.5 * k, cy + hgt),
                                1.5 * k, fill=_rgba(PAPER if view.state == LISTENING else accent))
    elif view.state == WORKING:
        start = view.phase * 360
        d.arc((mcx - 10 * k, cy - 10 * k, mcx + 10 * k, cy + 10 * k), start, start + 250,
              fill=_rgba(accent), width=int(3 * k))
    elif view.state == ASKING:
        f = font("Bricolage-700", int(24 * k))
        d.text((mcx, cy), "?", font=f, fill=_rgba(accent), anchor="mm")
    elif view.state == DONE:
        d.line([(mcx - 8 * k, cy), (mcx - 2 * k, cy + 6 * k), (mcx + 9 * k, cy - 7 * k)],
               fill=_rgba(accent), width=int(3.2 * k), joint="curve")
    else:
        d.rounded_rectangle((mcx - 6 * k, cy - 6 * k, mcx + 6 * k, cy + 6 * k), 2 * k,
                            fill=_rgba(accent))
    x = mcx + mr + 14 * k

    # Right side: Stop, or yes / no.
    right = (PAD + w - 10) * k
    sb = stop_box(view, 1.0)
    if sb:
        l, t, r, b = (v * k for v in sb)
        if view.state == ASKING:
            f = font("Instrument-600", int(14 * k))
            half = (r - l - 6 * k) / 2
            d.rounded_rectangle((l, t, l + half, b), (b - t) / 2, fill=_rgba(AMBER))
            d.text((l + half / 2, cy), "Yes", font=f, fill=_rgba(INK_DEEP), anchor="mm")
            d.rounded_rectangle((r - half, t, r, b), (b - t) / 2,
                                outline=(255, 255, 255, 90), width=max(1, int(1.2 * k)))
            d.text((r - half / 2, cy), "No", font=f, fill=_rgba(PAPER), anchor="mm")
        else:
            d.rounded_rectangle((l, t, r, b), (b - t) / 2,
                                fill=_rgba(ROSE, 255 if view.stop_hot else 38),
                                outline=_rgba(ROSE, 230), width=max(1, int(1.2 * k)))
            sq = 4.5 * k
            sx = l + 20 * k
            ink = PAPER if view.stop_hot else (255, 150, 172)
            d.rounded_rectangle((sx - sq, cy - sq, sx + sq, cy + sq), 1.5 * k, fill=_rgba(ink))
            d.text((sx + 12 * k, cy), "Stop", font=font("Instrument-600", int(14 * k)),
                   fill=_rgba(ink), anchor="lm")
        right = l - 14 * k

    # Words.
    f_title = font("Bricolage-500", int(18 * k))
    f_small = font("Instrument-500", int(12.5 * k))
    room = right - x
    title, detail = view.title, view.detail
    if view.state == IDLE and not title:
        title = "Say “chotu”"
        detail = detail or "or hold Ctrl + Space"
    if detail:
        ty, dy = cy - 9 * k, cy + 13 * k
    else:
        ty, dy = cy, cy
    if view.partial:
        full = (title + " " + view.partial).strip()
        shown = _fit(d, full, f_title, room)
        solid = shown[:max(0, len(shown) - len(view.partial))]
        d.text((x, ty), solid, font=f_title, fill=_rgba(PAPER), anchor="lm")
        d.text((x + d.textlength(solid, font=f_title), ty), shown[len(solid):],
               font=f_title, fill=_rgba(MUTED, 210), anchor="lm")
    else:
        # Words still being heard keep their newest part; anything else reads from its start.
        d.text((x, ty), _fit_end(d, title, f_title, room), font=f_title, fill=_rgba(PAPER),
               anchor="lm")
    if detail:
        d.text((x, dy), _fit(d, detail, f_small, room), font=f_small,
               fill=_rgba(_mix(MUTED, accent, 0.35)), anchor="lm")

    frame.alpha_composite(img.resize(frame.size, Image.LANCZOS))
    return frame


def render_cursor(label: str = "", scale: float = 1.0, colour=VIOLET) -> Image.Image:
    """The agent's own pointer: a violet arrow, tip at (8, 6) design pixels."""
    k = scale * SS
    f = font("Instrument-600", int(12 * k))
    tw = int(ImageDraw.Draw(Image.new("L", (1, 1))).textlength(label, font=f)) if label else 0
    W, H = int(52 * k + tw + (22 * k if label else 0)), int(60 * k)
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    pts = [(8, 6), (8, 34), (15.5, 27.5), (21, 39), (26, 36.5), (20.5, 25.5), (30, 25)]
    pts = [(px * k, py * k) for px, py in pts]
    sh = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(sh).polygon([(px + 1.5 * k, py + 3 * k) for px, py in pts], fill=(5, 7, 24, 140))
    img.alpha_composite(sh.filter(ImageFilter.GaussianBlur(3 * k)))
    gl = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(gl).polygon(pts, fill=_rgba(colour, 150))
    img.alpha_composite(gl.filter(ImageFilter.GaussianBlur(5 * k)))
    d = ImageDraw.Draw(img)
    d.polygon(pts, fill=_rgba(colour))
    d.line(pts + [pts[0]], fill=(255, 255, 255, 255), width=int(2 * k), joint="curve")
    if label:
        l, t = 30 * k, 34 * k
        d.rounded_rectangle((l, t, l + tw + 18 * k, t + 22 * k), 11 * k, fill=_rgba(colour))
        d.text((l + 9 * k, t + 11 * k), label, font=f, fill=(255, 255, 255, 255), anchor="lm")
    return img.resize((int(W / SS), int(H / SS)), Image.LANCZOS)


def render_ink(points, size, scale: float = 1.0, age: float = 0.0) -> Image.Image:
    """A pen stroke as glowing ink, violet turning to mint along its length.

    ``points`` are (x, y) in real pixels inside a picture of ``size``.
    ``age`` 0..1 fades it out.
    """
    W, H = size
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    if len(points) < 2:
        return img
    # Clear, but in the ink's own colour, so the soft edge stays coloured (not grey).
    core = Image.new("RGBA", (W, H), _rgba(_mix(VIOLET, MINT, 0.5), 0))
    d = ImageDraw.Draw(core)
    n = len(points) - 1
    width = max(2, int(5 * scale))
    for i in range(n):
        col = _mix(VIOLET, MINT, i / n)
        d.line([points[i], points[i + 1]], fill=_rgba(col), width=width)
        r = width / 2
        x, y = points[i + 1]
        d.ellipse((x - r, y - r, x + r, y + r), fill=_rgba(col))
    glow = core.filter(ImageFilter.GaussianBlur(7 * scale))
    img.alpha_composite(glow)
    img.alpha_composite(glow)
    img.alpha_composite(core)
    if age > 0:
        img.putalpha(img.getchannel("A").point(lambda v: int(v * (1 - min(1.0, age)))))
    return img
