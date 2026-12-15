"""Never-look list: apps the agent may not see or touch.

    python -m freefall neverlook add whatsapp

A listed app's windows are painted over in every screenshot before it leaves
this PC, and no click or key press is sent while one of them is in front.
Apps are named by program name ("whatsapp", "chrome"); a name matches when it
is contained in the program's name, so "whatsapp" covers "whatsapp.root".
Password managers are on the list from the start.
"""
from __future__ import annotations

import json
from pathlib import Path

DEFAULTS = ("1password", "bitwarden", "keepass", "lastpass", "dashlane", "nordpass", "enpass", "protonpass")
LABEL = "hidden: on your never-look list"


def store_path() -> Path:
    return Path.home() / ".freefall" / "neverlook.json"


def clean(name: str) -> str:
    name = name.strip().casefold()
    return name[:-4] if name.endswith(".exe") else name


def load(path: Path | None = None) -> list[str]:
    """The user's list plus the built-in password managers (unless removed)."""
    try:
        data = json.loads((path or store_path()).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    removed = {clean(a) for a in data.get("removed") or []}
    apps = [clean(a) for a in data.get("apps") or []] + [d for d in DEFAULTS if d not in removed]
    return list(dict.fromkeys(a for a in apps if a))


def change(add: list[str] = (), remove: list[str] = (), path: Path | None = None) -> list[str]:
    path = path or store_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    apps = [clean(a) for a in data.get("apps") or []]
    removed = [clean(a) for a in data.get("removed") or []]
    for name in map(clean, add):
        if len(name) < 3:
            raise ValueError(f"{name!r} is too short: it would hide almost every app")
        if name not in apps:
            apps.append(name)
        removed = [r for r in removed if r != name]
    for name in map(clean, remove):
        apps = [a for a in apps if a != name]
        if name in DEFAULTS and name not in removed:
            removed.append(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"apps": apps, "removed": removed}, indent=2), encoding="utf-8")
    return load(path)


def is_blocked(app: str, blocked) -> bool:
    app = clean(app or "")
    return bool(app) and any(b and b in app for b in blocked)


def mask_boxes(windows, blocked, origin=(0, 0), size=None):
    """Which parts of the screenshot to paint over.

    `windows` is front to back: (app, (left, top, right, bottom), solid).
    Returns a PIL "L" mask the size of the capture (255 = hide) or None when
    nothing is hidden. A listed app's window hides its whole box. A window in
    front of it shows through only if it is `solid`: an ordinary opaque
    window. Anything unusual in front (overlays, see-through windows) leaves
    the box hidden, because hiding too much is the safe mistake.
    """
    from PIL import Image, ImageDraw

    if size is None or not any(is_blocked(app, blocked) for app, _box, _solid in windows):
        return None
    mask = Image.new("L", size, 0)
    draw = ImageDraw.Draw(mask)
    ox, oy = origin
    hit = False
    for app, (left, top, right, bottom), solid in reversed(list(windows)):  # paint back to front
        box = (left - ox, top - oy, right - ox - 1, bottom - oy - 1)
        if box[2] < box[0] or box[3] < box[1]:
            continue
        if is_blocked(app, blocked):
            draw.rectangle(box, fill=255)
            hit = True
        elif solid:
            draw.rectangle(box, fill=0)
    return mask if hit and mask.getbbox() else None


def apply_mask(image, mask):
    """Paint the hidden parts dark grey and say why, so the model does not guess."""
    from PIL import Image, ImageDraw

    if mask is None:
        return image
    out = image.copy()
    out.paste(Image.new("RGB", image.size, (40, 40, 40)), (0, 0), mask)
    box = mask.getbbox()
    if box and box[2] - box[0] > 220 and box[3] - box[1] > 30:
        ImageDraw.Draw(out).text((box[0] + 12, box[1] + 10), LABEL, fill=(230, 230, 230))
    return out
