"""A blank window to test live typing in, so tests never touch real documents.

    python -m freefall testpad --seconds 120

Shows one text box titled "Ctrl+Alt+Speak test pad". Whatever is typed is
mirrored to a file (default ~/.freefall/testpad.txt) so a test can check the
result exactly, without a screenshot. Closes by itself.
"""
from __future__ import annotations

from pathlib import Path

TITLE = "Ctrl+Alt+Speak test pad"


def default_path() -> Path:
    return Path.home() / ".freefall" / "testpad.txt"


def run(seconds: float = 120.0, out: Path | None = None, focus: bool = False, title: str = TITLE,
        text: str = "") -> int:
    import tkinter as tk

    out = out or default_path()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    root = tk.Tk()
    root.title(title)
    # A pad with another title (a decoy) sits lower right, so it never fully covers the real one.
    root.geometry("720x360+120+120" if title == TITLE else "460x260+520+330")
    tk.Label(root, text="Test pad: typing here is only saved to a scratch file. Closes by itself.",
             anchor="w").pack(fill="x", padx=8, pady=(8, 0))
    box = tk.Text(root, font=("Segoe UI", 14), wrap="word")
    box.pack(fill="both", expand=True, padx=8, pady=8)
    if text:
        box.insert("1.0", text)

    def mirror(_event=None):
        out.write_text(box.get("1.0", "end-1c"), encoding="utf-8")

    def tick():  # injected Unicode input may not raise key events: mirror on a timer too
        mirror()
        root.after(200, tick)

    box.bind("<KeyRelease>", mirror)
    # The text box takes the keyboard whenever the window does. Without this, the first key
    # after another program brought the pad to the front was swallowed (10 of 10 times on a
    # real PC: "birch-9801" arrived as "irch-9801").
    box.focus_set()
    root.bind("<FocusIn>", lambda e: box.focus_set() if e.widget is root else None)
    root.after(200, tick)
    if focus:
        root.after(200, lambda: (root.lift(), box.focus_force()))
    root.after(int(seconds * 1000), root.destroy)
    root.protocol("WM_DELETE_WINDOW", root.destroy)
    root.mainloop()
    return 0
