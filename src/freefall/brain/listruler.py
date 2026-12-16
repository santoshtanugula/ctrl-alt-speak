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
