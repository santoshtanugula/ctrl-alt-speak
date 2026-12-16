"""Enter after a note's title moves to the body, as in common notes apps. Live, the agent typed
the title, pressed Enter and typed the lines: all three such runs put the list into the title."""
import re

import pytest

tk = pytest.importorskip("tkinter")
from tkinter import ttk  # noqa: E402

from freefall.demodesk import build_notes  # noqa: E402


def test_enter_in_the_title_goes_to_the_body(monkeypatch):
    focused = []
    monkeypatch.setattr(tk.Text, "focus_set", lambda self: focused.append(self))   # hidden windows keep no focus
    try:
        top = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    top.withdraw()
    try:
        root = tk.Frame(top)
        root.pack()
        snap = build_notes(tk, ttk, root, {"notes": []})
        entries = []

        def walk(w):
            for c in w.winfo_children():
                if isinstance(c, (tk.Entry, tk.Text, tk.Button)):
                    entries.append(c)
                walk(c)
        walk(root)
        title = next(w for w in entries if isinstance(w, tk.Entry))
        body = next(w for w in entries if isinstance(w, tk.Text))
        new = next(w for w in entries if isinstance(w, tk.Button) and w.cget("text") == "New")
        new.invoke()
        title.insert("end", "Shopping")
        script = title.bind("<Return>")                 # a hidden window gets no key events: run the binding
        call = re.search(r'\[(\S+)((?: %\S)+)\]', script)
        assert top.tk.call(call[1], *["0"] * len(call[2].split())) == "break"
        top.update()
        assert focused == [body]
        body.insert("insert", "milk\neggs")
        body.event_generate("<KeyRelease>")
        notes = snap()["notes"]
        assert notes[-1] == {"title": "Shopping", "body": "milk\neggs"}
    finally:
        top.destroy()
