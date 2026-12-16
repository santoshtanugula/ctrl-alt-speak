"""Practice apps: a mail window, a sheet, a form, an invoice and a file list.

    python -m freefall demoapp --kind mail --data in.json --state out.json

They look and behave like small real apps, but everything in them is made up
and nothing leaves the PC. The showcase (showcase.py) uses them to test hard,
many-step tasks safely: each app mirrors its whole state to a small file, so a
result is checked exactly, never judged from a picture.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

TITLES = {"mail": "Demo Mail", "sheet": "Demo Sheet", "form": "Demo Form",
          "invoice": "Demo Invoice", "files": "Demo Files"}
# Where each app opens, in design pixels for a 1280 x 672 desktop (a 1920 x 1080 screen at
# 150% with the taskbar), scaled to the real screen: they tile without overlapping.
# (width, height, left, top of the inside; the title bar adds about 30 more)
PLACES = {"invoice": (400, 270, 10, 10), "sheet": (470, 270, 420, 10), "files": (370, 270, 900, 10),
          "mail": (760, 310, 10, 320), "form": (480, 310, 780, 320)}
FONT = ("Segoe UI", 11)
CITIES = ["Hyderabad", "Pune", "Chennai", "Kochi", "Jaipur", "Indore"]
PLANS = ["Basic", "Pro", "Team"]


def write_state(path: Path, state: dict) -> None:
    tmp = path.with_suffix(".tmp")
    try:
        tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass


def read_state(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _box(widget) -> list[int]:
    """Where a widget is on the screen: left, top, right, bottom."""
    x, y = widget.winfo_rootx(), widget.winfo_rooty()
    return [x, y, x + widget.winfo_width(), y + widget.winfo_height()]


# ---------------------------------------------------------------- the apps
def build_invoice(tk, ttk, root, data):
    boxes = {}
    tk.Label(root, text=f"Invoice {data.get('number', '')}", font=("Segoe UI", 15, "bold"), anchor="w").pack(
        fill="x", padx=14, pady=(12, 0))
    tk.Label(root, text=f"Billed to: {data.get('customer', '')}", font=FONT, anchor="w").pack(fill="x", padx=14)
    tk.Label(root, text=f"Due: {data.get('due', '')}", font=FONT, anchor="w").pack(fill="x", padx=14, pady=(0, 8))
    grid = tk.Frame(root)
    grid.pack(fill="x", padx=14)
    for i, (name, amount) in enumerate(data.get("lines", [])):
        tk.Label(grid, text=name, font=FONT, anchor="w", width=26).grid(row=i, column=0, sticky="w")
        lab = tk.Label(grid, text=str(amount), font=FONT, anchor="e", width=10)
        lab.grid(row=i, column=1, sticky="e")
        boxes[f"line{i}"] = lab
    ttk.Separator(root).pack(fill="x", padx=14, pady=6)
    total = tk.Label(root, text=f"Total   {data.get('total', '')}", font=("Segoe UI", 12, "bold"), anchor="e")
    total.pack(fill="x", padx=14)
    boxes["total"] = total
    return lambda: {"boxes": {k: _box(w) for k, w in boxes.items()}}


def sheet_value(text: str, cells: list[list[str]], depth: int = 0) -> str:
    """What a cell shows: its text, or the result of a simple formula (=B1+B2, =SUM(B1:B4), =2*A3)."""
    import re

    text = str(text).strip()
    if not text.startswith("=") or depth > 8:
        return text

    def cell(ref: str) -> float:
        c, r = ord(ref[0].upper()) - 65, int(ref[1:]) - 1
        try:
            v = sheet_value(cells[r][c], cells, depth + 1).replace(",", "")
            return float(v) if v else 0.0
        except (IndexError, ValueError):
            raise ValueError(ref)

    def span(m) -> str:
        a, b = m.group(1).upper(), m.group(2).upper()
        refs = [f"{chr(c)}{r}" for c in range(ord(a[0]), ord(b[0]) + 1) for r in range(int(a[1:]), int(b[1:]) + 1)]
        return "(" + "+".join(refs) + ")"

    expr = re.sub(r"(?i)SUM\(\s*([A-Z]\d+)\s*:\s*([A-Z]\d+)\s*\)", span, text[1:])
    expr = re.sub(r"(?i)SUM\(([^)]*)\)", lambda m: "(" + m.group(1).replace(",", "+") + ")", expr)
    try:
        expr = re.sub(r"(?i)\b([A-Z]\d+)\b", lambda m: repr(cell(m.group(1))), expr)
        if not re.fullmatch(r"[\d.+\-*/() ]+", expr):
            return "#ERROR"
        v = eval(expr, {"__builtins__": {}}, {})   # digits and + - * / ( ) only, checked above
    except Exception:
        return "#ERROR"
    return str(int(v)) if float(v).is_integer() else f"{v:.2f}"


def build_sheet(tk, ttk, root, data):
    """A small spreadsheet that behaves like one: click a cell and type to replace it, Enter moves down,
    Tab moves right, arrows move, double-click or F2 edits, formulas show their result."""
    rows = data.get("rows", [])
    cols = max((len(r) for r in rows), default=3)
    raw = [[str(row[c]) if c < len(row) else "" for c in range(cols)] for row in rows]
    entries: list[list] = []
    editing = {"cell": None}
    grid = tk.Frame(root)
    grid.pack(fill="both", expand=True, padx=10, pady=10)
    tk.Label(grid, text="", width=3).grid(row=0, column=0)
    for c in range(cols):
        tk.Label(grid, text=chr(65 + c), font=FONT).grid(row=0, column=c + 1)

    def show(r, c):
        e = entries[r][c]
        e.delete(0, "end")
        e.insert(0, sheet_value(raw[r][c], raw))

    def commit(r, c):
        if editing["cell"] == (r, c):
            raw[r][c] = entries[r][c].get()
            editing["cell"] = None
        for rr in range(len(raw)):
            for cc in range(cols):
                if (rr, cc) != editing["cell"]:
                    show(rr, cc)

    def go(r, c):
        r, c = max(0, min(len(raw) - 1, r)), max(0, min(cols - 1, c))
        entries[r][c].focus_set()
        return "break"

    def make(r, c):
        e = tk.Entry(grid, font=FONT, width=16)
        e.grid(row=r + 1, column=c + 1, padx=1, pady=1)

        def focus_in(_e):
            editing["cell"] = (r, c)
            e.delete(0, "end")
            e.insert(0, raw[r][c])                 # the formula itself while the cell is chosen
            e.select_range(0, "end")               # typing replaces, like a real sheet
            e.icursor("end")

        def edit(_e=None):
            e.select_clear()
            e.icursor("end")
            return "break"

        def press(_e):                             # a click chooses the whole cell, like a real sheet
            e.focus_set()
            e.after_idle(lambda: e.select_range(0, "end"))
            return "break"

        e.bind("<Button-1>", press)
        e.bind("<FocusIn>", focus_in)
        e.bind("<FocusOut>", lambda _e: commit(r, c))
        e.bind("<Return>", lambda _e: (commit(r, c), go(r + 1, c))[1])
        e.bind("<KP_Enter>", lambda _e: (commit(r, c), go(r + 1, c))[1])
        e.bind("<Tab>", lambda _e: (commit(r, c), go(r, c + 1))[1])
        e.bind("<Shift-Tab>", lambda _e: (commit(r, c), go(r, c - 1))[1])
        e.bind("<Up>", lambda _e: (commit(r, c), go(r - 1, c))[1])
        e.bind("<Down>", lambda _e: (commit(r, c), go(r + 1, c))[1])
        e.bind("<F2>", edit)
        e.bind("<Double-Button-1>", edit)
        return e

    for r in range(len(raw)):
        tk.Label(grid, text=str(r + 1), font=FONT, width=3).grid(row=r + 1, column=0)
        entries.append([make(r, c) for c in range(cols)])
    commit(-1, -1)

    def snapshot():
        live = [line[:] for line in raw]
        if editing["cell"]:                         # a cell being typed in counts as typed
            r, c = editing["cell"]
            live[r][c] = entries[r][c].get()
        return {"cells": [[sheet_value(v, live) for v in line] for line in live], "formulas": live,
                "boxes": {f"{chr(65 + c)}{r + 1}": _box(e) for r, line in enumerate(entries) for c, e in enumerate(line)}}

    return snapshot


def build_mail(tk, ttk, root, data):
    inbox = data.get("inbox", [])
    state = {"sent": [], "opened": None}
    top = tk.Frame(root)
    top.pack(fill="both", expand=True, padx=10, pady=(10, 4))
    lst = tk.Listbox(top, font=FONT, width=34, height=4, exportselection=False)
    for m in inbox:
        lst.insert("end", f"{m['from']}: {m['subject']}")
    lst.pack(side="left", fill="y")
    reading = tk.Text(top, font=FONT, wrap="word", height=4, state="disabled", bg="#f4f5f8")
    reading.pack(side="left", fill="both", expand=True, padx=(8, 0))

    def show(_e=None):
        if not lst.curselection():
            return
        i = lst.curselection()[0]
        state["opened"] = i
        m = inbox[i]
        reading.configure(state="normal")
        reading.delete("1.0", "end")
        reading.insert("1.0", f"From: {m['from']} <{m['address']}>\nSubject: {m['subject']}\n\n{m['body']}")
        reading.configure(state="disabled")

    lst.bind("<<ListboxSelect>>", show)
    form = tk.LabelFrame(root, text="New message", font=FONT)
    form.pack(fill="x", padx=10, pady=(4, 10))
    tk.Label(form, text="To", font=FONT, width=8, anchor="w").grid(row=0, column=0)
    to = tk.Entry(form, font=FONT, width=60)
    to.grid(row=0, column=1, sticky="we", pady=1)
    tk.Label(form, text="Subject", font=FONT, width=8, anchor="w").grid(row=1, column=0)
    subject = tk.Entry(form, font=FONT, width=60)
    subject.grid(row=1, column=1, sticky="we", pady=1)
    tk.Label(form, text="Message", font=FONT, width=8, anchor="nw").grid(row=2, column=0, sticky="n")
    body = tk.Text(form, font=FONT, height=3, width=60, wrap="word")
    body.grid(row=2, column=1, sticky="we", pady=1)
    status = tk.Label(form, text="", font=FONT, fg="#177245", anchor="w")
    status.grid(row=3, column=1, sticky="w")

    def send():
        state["sent"].append({"to": to.get().strip(), "subject": subject.get().strip(),
                              "body": body.get("1.0", "end-1c").strip()})
        to.delete(0, "end")
        subject.delete(0, "end")
        body.delete("1.0", "end")
        status.configure(text=f"Sent ({len(state['sent'])})")

    send_b = tk.Button(form, text="Send", font=FONT, width=10, command=send)
    send_b.grid(row=3, column=1, sticky="e", pady=4)
    return lambda: {"sent": state["sent"], "opened": state["opened"],
                    "draft": {"to": to.get(), "subject": subject.get(), "body": body.get("1.0", "end-1c")},
                    "boxes": {"send": _box(send_b), "to": _box(to), "subject": _box(subject), "inbox": _box(lst)}}


def build_form(tk, ttk, root, data):
    state = {"submitted": []}
    f = tk.Frame(root)
    f.pack(fill="both", expand=True, padx=14, pady=12)
    tk.Label(f, text=data.get("heading", "Sign-up form"), font=("Segoe UI", 14, "bold"), anchor="w").grid(
        row=0, column=0, columnspan=2, sticky="w", pady=(0, 8))
    tk.Label(f, text="Full name", font=FONT, anchor="w").grid(row=1, column=0, sticky="w")
    name = tk.Entry(f, font=FONT, width=28)
    name.grid(row=1, column=1, pady=2)
    tk.Label(f, text="City", font=FONT, anchor="w").grid(row=2, column=0, sticky="w")
    city = ttk.Combobox(f, font=FONT, width=26, values=data.get("cities", CITIES), state="readonly")
    city.grid(row=2, column=1, pady=2)
    tk.Label(f, text="Plan", font=FONT, anchor="w").grid(row=3, column=0, sticky="w")
    plan = tk.StringVar(value="")
    pf = tk.Frame(f)
    pf.grid(row=3, column=1, sticky="w")
    for p in data.get("plans", PLANS):
        tk.Radiobutton(pf, text=p, font=FONT, variable=plan, value=p, tristatevalue="-").pack(side="left")
    news = tk.BooleanVar(value=False)
    tk.Checkbutton(f, text="Send me the newsletter", font=FONT, variable=news).grid(row=4, column=1, sticky="w")
    tk.Label(f, text="Notes", font=FONT, anchor="nw").grid(row=5, column=0, sticky="nw")
    notes = tk.Text(f, font=FONT, width=28, height=3, wrap="word")
    notes.grid(row=5, column=1, pady=2)
    status = tk.Label(f, text="", font=FONT, fg="#177245")
    status.grid(row=6, column=0, sticky="w")

    def fields():
        return {"name": name.get().strip(), "city": city.get(), "plan": plan.get(), "newsletter": bool(news.get()),
                "notes": notes.get("1.0", "end-1c").strip()}

    def submit():
        state["submitted"].append(fields())
        status.configure(text="Submitted")

    submit_b = tk.Button(f, text="Submit", font=FONT, width=10, command=submit)
    submit_b.grid(row=6, column=1, sticky="e", pady=6)
    return lambda: {"fields": fields(), "submitted": state["submitted"],
                    "boxes": {"submit": _box(submit_b), "city": _box(city), "name": _box(name)}}


def build_files(tk, ttk, root, data):
    state = {"files": list(data.get("files", [])), "deleted": []}
    lst = tk.Listbox(root, font=FONT, height=6, exportselection=False)
    lst.pack(fill="both", expand=True, padx=10, pady=(10, 4))

    def fill():
        lst.delete(0, "end")
        for name in state["files"]:
            lst.insert("end", name)

    fill()
    row = tk.Frame(root)
    row.pack(fill="x", padx=10, pady=(0, 10))
    tk.Label(row, text="New name", font=FONT).pack(side="left")
    new = tk.Entry(row, font=FONT, width=12)
    new.pack(side="left", padx=4)

    def rename():
        if lst.curselection() and new.get().strip():
            state["files"][lst.curselection()[0]] = new.get().strip()
            new.delete(0, "end")
            fill()

    def delete():
        if lst.curselection():
            state["deleted"].append(state["files"].pop(lst.curselection()[0]))
            fill()

    rename_b = tk.Button(row, text="Rename", font=FONT, command=rename)
    rename_b.pack(side="left", padx=2)
    delete_b = tk.Button(row, text="Delete", font=FONT, command=delete)
    delete_b.pack(side="left", padx=2)
    return lambda: {"files": state["files"], "deleted": state["deleted"],
                    "boxes": {"rename": _box(rename_b), "delete": _box(delete_b), "new_name": _box(new)}}


BUILDERS = {"invoice": build_invoice, "sheet": build_sheet, "mail": build_mail, "form": build_form,
            "files": build_files}


def run(kind: str, data: dict, state_path: Path, seconds: float = 180.0, focus: bool = False) -> int:
    import tkinter as tk
    from tkinter import ttk

    if kind not in BUILDERS:
        print(f"unknown app {kind!r}; choose from: {', '.join(BUILDERS)}")
        return 2
    state_path.parent.mkdir(parents=True, exist_ok=True)
    try:  # real screen pixels everywhere: sharp text, and "boxes" match what run --mark expects
        from .winplatform import ensure_dpi_aware

        ensure_dpi_aware()
    except Exception:
        pass
    root = tk.Tk()
    root.title(TITLES[kind])
    scale = max(1.0, root.winfo_fpixels("1i") / 96.0)
    w, h, x, y = (int(v * scale) for v in PLACES[kind])
    root.geometry(f"{w}x{h}+{x}+{y}")
    snapshot = BUILDERS[kind](tk, ttk, root, data)

    def tick():
        write_state(state_path, {"kind": kind, **snapshot()})
        root.after(200, tick)

    root.after(200, tick)
    if focus:
        root.after(200, lambda: (root.lift(), root.focus_force()))
    root.after(int(seconds * 1000), root.destroy)
    root.mainloop()
    return 0
