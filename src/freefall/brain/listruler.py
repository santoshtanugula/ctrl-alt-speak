"""A close-up of an open drop-down list with a ruler in the model's own coordinates.

Live, after a click opened a form's City list, the next turn always clicked inside the list
(5 of 5) but on the wrong row in 3: rows are ~26 screenshot pixels tall and the model aims by
eye on the shrunk screenshot. The close-up shows each row large, with its y position written
beside it in the numbers the model clicks with."""
from __future__ import annotations

from io import BytesIO

from PIL import Image, ImageDraw, ImageFont

from ..act.mapping import Mapping
from ..commands import NORM1000
from ..types import Frame

Rect = tuple[float, float, float, float]


def list_closeup(frame: Frame, rect: Rect, space: str) -> tuple[Frame, str] | None:
    """(picture, note) for the list at global `rect` on `frame`, or None if it is not on it."""
    m = Mapping.for_frame(frame)
    a, b = m.to_shot(rect[0], rect[1]), m.to_shot(rect[2] - 1, rect[3] - 1)
    if a is None or b is None or b[0] - a[0] < 8 or b[1] - a[1] < 8:
        return None
    img = Image.open(BytesIO(frame.jpeg)).convert("RGB")
    crop = img.crop((a[0], a[1], b[0] + 1, b[1] + 1))
    scale = max(1.0, min(4.0, 600 / max(crop.height, 1), 700 / max(crop.width, 1)))
    big = crop.resize((int(crop.width * scale), int(crop.height * scale)), Image.LANCZOS)
    gutter = 72
    out = Image.new("RGB", (big.width + gutter, big.height), (255, 255, 255))
    out.paste(big, (gutter, 0))
    draw = ImageDraw.Draw(out)
    try:
        font = ImageFont.load_default(size=18)
    except TypeError:                                   # Pillow < 10.1
        font = ImageFont.load_default()

    def model_y(shot_y: float) -> float:
        return shot_y * 1000 / frame.height if space == NORM1000 else shot_y

    top, bottom = model_y(a[1]), model_y(b[1] + 1)
    step = 5 if bottom - top <= 120 else 10
    y = int(top // step + 1) * step
    while y < bottom:
        shot = y * frame.height / 1000 if space == NORM1000 else y
        py = (shot - a[1]) * scale
        major = y % (2 * step) == 0
        # Ticks in the margin only: lines across the list hid the option names.
        draw.line([(gutter - (22 if major else 10), py), (gutter + 6, py)],
                  fill=(229, 71, 107) if major else (245, 163, 0), width=2)
        if major:
            draw.text((4, py - 10), str(y), fill=(20, 26, 58), font=font)
        y += step
    cx = (a[0] + b[0]) / 2
    cx = round(cx * 1000 / frame.width) if space == NORM1000 else round(cx)
    buf = BytesIO()
    out.save(buf, "JPEG", quality=85)
    pic = Frame(jpeg=buf.getvalue(), width=out.width, height=out.height, t=frame.t, label="open list")
    note = (f"The drop-down list is open. The last picture is a close-up of it, with y positions in your own "
            f"coordinates written beside it. Click the option you want at x {cx} and the y of the middle of "
            f"its row, read off those numbers.")
    return pic, note


def spot_closeup(frame: Frame, x: float, y: float, space: str) -> tuple[Frame, str] | None:
    """(picture, note): the area around a click that changed nothing, enlarged, with x and y rulers
    in the model's own numbers and a cross where it clicked.

    Live, the planner clicked the same dead spot 9 to 13 times in a row on a row of radio buttons
    about 40 screenshot pixels apart, one option off each time."""
    w, h = 300, 150
    left = int(min(max(0, x - w / 2), max(0, frame.width - w)))
    top = int(min(max(0, y - h / 2), max(0, frame.height - h)))
    img = Image.open(BytesIO(frame.jpeg)).convert("RGB")
    crop = img.crop((left, top, min(frame.width, left + w), min(frame.height, top + h)))
    if crop.width < 20 or crop.height < 20:
        return None
    scale = 2.5
    big = crop.resize((int(crop.width * scale), int(crop.height * scale)), Image.LANCZOS)
    gx, gy = 64, 30
    out = Image.new("RGB", (big.width + gx, big.height + gy), (255, 255, 255))
    out.paste(big, (gx, gy))
    draw = ImageDraw.Draw(out)
    try:
        font = ImageFont.load_default(size=16)
    except TypeError:
        font = ImageFont.load_default()

    def to_model(v: float, size: int) -> float:
        return v * 1000 / size if space == NORM1000 else v

    def to_shot(v: float, size: int) -> float:
        return v * size / 1000 if space == NORM1000 else v

    for axis in ("x", "y"):
        size = frame.width if axis == "x" else frame.height
        lo = left if axis == "x" else top
        hi = lo + (crop.width if axis == "x" else crop.height)
        a, b = to_model(lo, size), to_model(hi, size)
        step = 5 if b - a <= 120 else 10 if b - a <= 240 else 20
        v = int(a // step + 1) * step
        while v < b:
            p = (to_shot(v, size) - lo) * scale
            major = v % (2 * step) == 0
            color = (229, 71, 107) if major else (245, 163, 0)
            if axis == "y":
                draw.line([(gx - (16 if major else 8), gy + p), (gx + 4, gy + p)], fill=color, width=2)
                if major:
                    draw.text((2, gy + p - 9), str(v), fill=(20, 26, 58), font=font)
            else:
                draw.line([(gx + p, gy - (12 if major else 6)), (gx + p, gy + 4)], fill=color, width=2)
                if major:
                    draw.text((gx + p - 14, 0), str(v), fill=(20, 26, 58), font=font)
            v += step
    cx, cy = gx + (x - left) * scale, gy + (y - top) * scale
    draw.line([(cx - 10, cy - 10), (cx + 10, cy + 10)], fill=(229, 71, 107), width=3)
    draw.line([(cx - 10, cy + 10), (cx + 10, cy - 10)], fill=(229, 71, 107), width=3)
    buf = BytesIO()
    out.save(buf, "JPEG", quality=85)
    mx, my = round(to_model(x, frame.width)), round(to_model(y, frame.height))
    pic = Frame(jpeg=buf.getvalue(), width=out.width, height=out.height, t=frame.t, label="missed spot")
    note = (f"The last picture is a close-up around your click at {mx} {my}, which changed nothing (red cross), "
            "with x and y in your own coordinates along its edges. Find the exact thing you meant in it and read "
            "its centre off those numbers.")
    return pic, note
