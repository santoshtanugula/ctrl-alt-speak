"""Circle it and say it: mark a spot on the screen with the pen or mouse, then
speak. "Chotu, what is this?" "Chotu, reply to this one."

    python -m freefall mark        (dims the screen: draw a circle, or tap a spot)

The mark is saved for a minute and handed to the next spoken task, which is
told where it is. No screenshot to take, crop or paste.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

FRESH_S = 60.0   # a mark is meant for the very next thing you say
TAP_BOX = 60     # a tap (no circle) marks a small box around the point

Box = tuple[int, int, int, int]  # left, top, right, bottom in screen pixels


def store_path() -> Path:
    return Path.home() / ".freefall" / "mark.json"


def box_of(points: list[tuple[int, int]]) -> Box | None:
    """The area a stroke covers. A tap or a tiny scribble becomes a small box."""
    if not points:
        return None
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    left, top, right, bottom = min(xs), min(ys), max(xs), max(ys)
    if right - left < 12 and bottom - top < 12:
        cx, cy = (left + right) // 2, (top + bottom) // 2
        return cx - TAP_BOX, cy - TAP_BOX, cx + TAP_BOX, cy + TAP_BOX
    return left, top, right, bottom


def save(box: Box, path: Path | None = None) -> None:
    path = path or store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"box": list(box), "t": time.time()}), encoding="utf-8")


def pending(path: Path | None = None, fresh_s: float = FRESH_S) -> bool:
    """A fresh mark is waiting for the next task (it is not taken)."""
    path = path or store_path()
    try:
        return time.time() - float(json.loads(path.read_text(encoding="utf-8"))["t"]) <= fresh_s
    except (OSError, ValueError, KeyError, TypeError):
        return False


def take(path: Path | None = None, fresh_s: float = FRESH_S) -> Box | None:
    """The saved mark, once: it is removed so it never sticks to a later task."""
    path = path or store_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        path.unlink(missing_ok=True)
        box = tuple(int(v) for v in data["box"])
        if len(box) != 4 or time.time() - float(data["t"]) > fresh_s:
            return None
        return box  # type: ignore[return-value]
    except (OSError, ValueError, KeyError, TypeError):
        return None


def parse(text: str | None) -> Box | None:
    """ "L,T,R,B" from the command line."""
    try:
        left, top, right, bottom = (int(float(v)) for v in (text or "").split(","))
    except ValueError:
        return None
    return (left, top, right, bottom) if right > left and bottom > top else None


def describe(box: Box, to_shot, width: int, height: int, grid: bool = False) -> str | None:
    """The line the model reads, in the coordinates of the screenshot it sees."""
    a, b = to_shot(box[0], box[1]), to_shot(box[2], box[3])
    if a is None or b is None:
        return None
    x1, y1 = max(0, min(width - 1, a[0])), max(0, min(height - 1, a[1]))
    x2, y2 = max(0, min(width - 1, b[0])), max(0, min(height - 1, b[1]))
    if x2 - x1 < 2 or y2 - y1 < 2:
        return None
    if grid:
        x1, x2 = round(x1 * 1000 / width), round(x2 * 1000 / width)
        y1, y2 = round(y1 * 1000 / height), round(y2 * 1000 / height)
    return (f"The user circled part of the screen just before speaking: from {x1} {y1} to {x2} {y2} "
            f"(centre {(x1 + x2) // 2} {(y1 + y2) // 2}). Words like this, that, here and it mean what is inside it.")


def run_overlay(seconds: float = 20.0) -> int:
    """Dim every screen, let the user draw one stroke, save its box. Esc cancels."""
    import tkinter as tk

    from .winplatform import ensure_dpi_aware, is_windows

    left, top, width, height = 0, 0, None, None
    cursor = None
    if is_windows():
        import ctypes
        from ctypes import wintypes

        ensure_dpi_aware()
        u = ctypes.windll.user32
        left, top = u.GetSystemMetrics(76), u.GetSystemMetrics(77)      # the whole desktop, all screens
        width, height = u.GetSystemMetrics(78), u.GetSystemMetrics(79)

        def cursor():
            p = wintypes.POINT()
            u.GetCursorPos(ctypes.byref(p))
            return p.x, p.y

    root = tk.Tk()
    root.title("Ctrl+Alt+Speak mark")
    root.overrideredirect(True)
    root.attributes("-topmost", True)
    root.attributes("-alpha", 0.28)
    root.configure(bg="black")
    width, height = width or root.winfo_screenwidth(), height or root.winfo_screenheight()
    root.geometry(f"{width}x{height}+{left}+{top}")
    canvas = tk.Canvas(root, bg="black", highlightthickness=0, cursor="crosshair")
    canvas.pack(fill="both", expand=True)
    canvas.create_text(width // 2 if left == 0 else 400, 60, fill="white", font=("Segoe UI", 20, "bold"),
                       text="Circle it, or tap it. Esc cancels.")
    points: list[tuple[int, int]] = []
    last: list[tuple[int, int]] = []

    def where(e):
        return cursor() if cursor else (e.x_root, e.y_root)

    def press(e):
        points[:] = [where(e)]
        last[:] = [(e.x, e.y)]

    def move(e):
        if not points:
            return
        points.append(where(e))
        canvas.create_line(last[0][0], last[0][1], e.x, e.y, fill="#ff3b30", width=5, capstyle="round")
        last[:] = [(e.x, e.y)]

    def release(e):
        if points:
            points.append(where(e))
            box = box_of(points)
            if box:
                save(box)
        root.destroy()

    canvas.bind("<ButtonPress-1>", press)
    canvas.bind("<B1-Motion>", move)
    canvas.bind("<ButtonRelease-1>", release)
    root.bind("<Escape>", lambda _e: root.destroy())
    root.after(int(seconds * 1000), root.destroy)
    root.focus_force()
    root.mainloop()
    return 0
