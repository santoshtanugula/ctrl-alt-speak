"""The open drop-down list is shown large, with y positions in the model's own numbers."""
import io

from PIL import Image, ImageDraw

from freefall.brain.listruler import list_closeup
from freefall.commands import NORM1000, PIXELS
from freefall.types import DisplayGeometry, Frame

CITIES = ["Hyderabad", "Pune", "Chennai", "Kochi", "Jaipur", "Indore"]


def screen():
    # 1920x1248 screen at 150%, shot 1280x832 (x1.5), list at screen (1500,760)-(1700,994): 6 rows of 39 px
    img = Image.new("RGB", (1280, 832), (237, 240, 247))
    d = ImageDraw.Draw(img)
    for i, c in enumerate(CITIES):
        top = (760 + 39 * i) / 1.5
        d.rectangle((1000, top, 1133, top + 26), outline=(180, 180, 180), fill=(255, 255, 255))
        d.text((1005, top + 7), c, fill=(0, 0, 0))
    buf = io.BytesIO()
    img.save(buf, "JPEG")
    return Frame(buf.getvalue(), 1280, 832, 0.0, display=DisplayGeometry(0, 0.0, 0.0, 1920.0, 1248.0, 1.5))


def test_pixels_ruler_names_the_list_centre_and_is_large():
    pic, note = list_closeup(screen(), (1500, 760, 1700, 994), PIXELS)
    assert "x 1066" in note or "x 1067" in note
    assert pic.height >= 400 and pic.width > 300


def test_grid_ruler_uses_the_grid_numbers():
    pic, note = list_closeup(screen(), (1500, 760, 1700, 994), NORM1000)
    assert "x 833" in note or "x 834" in note


def test_a_list_off_this_screen_gives_nothing():
    assert list_closeup(screen(), (2500, 760, 2700, 994), PIXELS) is None
