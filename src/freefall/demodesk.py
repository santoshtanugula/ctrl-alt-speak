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
          "invoice": "Demo Invoice", "files": "Demo Files", "notes": "Demo Notes", "calendar": "Demo Calendar",
          "web": "Demo Browser", "chat": "Demo Chat"}
# Where each app opens, in design pixels for a 1280 x 672 desktop (a 1920 x 1080 screen at
# 150% with the taskbar), scaled to the real screen: they tile without overlapping.
# (width, height, left, top of the inside; the title bar adds about 30 more)
PLACES = {"invoice": (400, 290, 10, 6), "sheet": (470, 290, 420, 6), "files": (370, 290, 900, 6),
          "mail": (760, 300, 10, 336), "form": (480, 300, 780, 336),
          # notes share the form's place, the calendar the file list's (never opened together)
          "notes": (480, 300, 780, 336), "calendar": (370, 290, 900, 6),
          # the browser takes the mail's place, the chat the form's
          "web": (760, 300, 10, 336), "chat": (480, 300, 780, 336)}
WEB = os.environ.get("FREEFALL_WEB_APPS") == "1"     # the apps as web apps in a real browser (webdesk)
if WEB:
    from . import webdesk as _web

    TITLES = {**TITLES, **{k: _web.window_title(k) for k in _web.NAMES}}


def plain_names(text: str) -> str:
    """A task as a person would say it with the web apps: 'In the "Mail · Tinbird - Google Chrome"
    window, ...' becomes 'In Mail, ...'. The agent finds the app by that name among the run's own
    windows only (the guard limits the search to them). Unchanged with the Tk apps."""
    if not WEB:
        return text
    import re

    for kind, name in _web.NAMES.items():
        title = re.escape(TITLES[kind])
        text = re.sub(rf'\bthe "{title}" window\b', name, text)
        text = re.sub(rf'"{title}" window\b', name, text)
        text = re.sub(rf'"{title}"', name, text)
    return text


DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"]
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


def read_state(path: Path, tries: int = 8, wait: float = 0.05) -> dict:
    """The app's saved state. On Windows a read that meets the app's own os.replace fails for a
    moment (live, a show-me task failed as "did not report where Send is"): try again briefly."""
    import time

    for i in range(tries):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except FileNotFoundError:
            return {}
        except (OSError, ValueError):
            if i + 1 < tries:
                time.sleep(wait)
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
        item = tk.Label(grid, text=name, font=FONT, anchor="w", width=26)
        item.grid(row=i, column=0, sticky="w")
        boxes[f"item{i}"] = item
        lab = tk.Label(grid, text=str(amount), font=FONT, anchor="e", width=10)
        lab.grid(row=i, column=1, sticky="e")
        boxes[f"line{i}"] = lab
    ttk.Separator(root).pack(fill="x", padx=14, pady=6)
    total = tk.Label(root, text=f"Total   {data.get('total', '')}", font=("Segoe UI", 12, "bold"), anchor="e")
    total.pack(anchor="e", padx=14)                 # as wide as its text: "show me the total" rings just it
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
        tk.Label(grid, text=chr(65 + c), font=FONT, fg="#6A7194").grid(row=0, column=c + 1)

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
        zebra = {} if not hasattr(tk, "body") else {"bg": "#FEFEFF" if r % 2 else "#F3F5FA"}
        e = tk.Entry(grid, font=FONT, width=16, **zebra)
        e.grid(row=r + 1, column=c + 1, padx=0, pady=0)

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
        tk.Label(grid, text=str(r + 1), font=FONT, width=3, fg="#6A7194").grid(row=r + 1, column=0)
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


def _prefixed(tag: str, subject: str) -> str:
    return subject if subject.casefold().startswith(f"{tag.casefold()}:") else f"{tag}: {subject}"


def build_mail(tk, ttk, root, data):
    inbox = data.get("inbox", [])
    state = {"sent": [], "opened": None}
    top = tk.Frame(root)
    top.pack(fill="both", expand=True, padx=10, pady=(10, 4))
    lst = getattr(tk, "MailList", tk.Listbox)(top, font=FONT, width=34, height=4, exportselection=False)
    for m in inbox:
        lst.insert("end", f"{m['from']}: {m['subject']}")
    lst.pack(side="left", fill="y")
    reading = tk.Text(top, font=FONT, wrap="word", height=4, state="disabled", bg="#f4f5f8")
    reading.tag_configure("head", font=("Segoe UI", 9), foreground="#5b6170", spacing3=2)
    reading.pack(side="left", fill="both", expand=True, padx=(8, 0))
    # Reply, Reply all, Forward and New, as in every mail program; in the header bar when the
    # app has one, so the list and reading pane keep their height.
    bar = getattr(root, "toolbar", None)
    if bar is None:
        bar = tk.Frame(root)
        bar.pack(side="top", fill="x", padx=10, before=top)

    def show(_e=None):
        if not lst.curselection():
            return
        i = lst.curselection()[0]
        state["opened"] = i
        m = inbox[i]
        reading.configure(state="normal")
        reading.delete("1.0", "end")
        # Header in small type and no blank line, so the message itself is in view even with a Cc
        # line in the short pane (it was cut off); the subject is on the selected row of the list.
        cc = f"\nCc: {', '.join(m['cc'])}" if m.get("cc") else ""
        reading.insert("1.0", f"From: {m['from']} <{m['address']}>{cc}\n", "head")
        reading.insert("end", m["body"])
        reading.configure(state="disabled")

    lst.bind("<<ListboxSelect>>", show)
    form = tk.LabelFrame(root, text="New message", font=FONT)
    busy = len(inbox) > 3          # a long inbox: compact fields so every mail still shows
    pad = 1 if busy else 4
    # Packed before the list so it keeps its full height: with the taller fields, the list
    # took the room first and the Send button was cut in half at the bottom.
    form.pack(fill="x", side="bottom", padx=10, pady=(2, 6) if busy else (4, 10), before=top)
    tk.Label(form, text="To", font=FONT, width=8, anchor="w").grid(row=0, column=0)
    to = tk.Entry(form, font=FONT, width=52)
    to.grid(row=0, column=1, sticky="we", pady=1 if busy else 3, ipady=pad)
    tk.Label(form, text="Subject", font=FONT, width=8, anchor="w").grid(row=1, column=0)
    subject = tk.Entry(form, font=FONT, width=52)
    subject.grid(row=1, column=1, sticky="we", pady=1 if busy else 3, ipady=pad)
    tk.Label(form, text="Message", font=FONT, width=8, anchor="nw").grid(row=2, column=0, sticky="n")
    body = tk.Text(form, font=FONT, height=1 if busy else 2, width=52, wrap="word")
    body.grid(row=2, column=1, sticky="we", pady=1 if busy else 3)
    status = tk.Label(form, text="", font=FONT, fg="#177245", anchor="w")
    status.grid(row=0, column=2, sticky="e", padx=(8, 0))

    def send():
        state["sent"].append({"to": to.get().strip(), "subject": subject.get().strip(),
                              "body": body.get("1.0", "end-1c").strip()})
        to.delete(0, "end")
        subject.delete(0, "end")
        body.delete("1.0", "end")
        status.configure(text=f"Sent ({len(state['sent'])})")
        form.configure(text="New message")

    send_b = tk.Button(form, text="Send", font=FONT, width=10, command=send)
    send_b.grid(row=2, column=2, sticky="se", padx=(8, 0), pady=1)

    def fill(mode):
        """Reply, Reply all and Forward fill the form from the open mail, as a real mail program does;
        New clears it. Replies do not quote the old mail, so the checks only see what was written."""
        i = state["opened"]
        if mode != "new" and i is None:
            status.configure(text="Open a mail first")
            return
        m = inbox[i] if i is not None else {}
        if mode == "new":
            who, subj, text, title = "", "", "", "New message"
        elif mode == "forward":
            who, subj, title = "", _prefixed("Fwd", m["subject"]), "Forward"
            text = f"\n\n---------- Forwarded message ----------\nFrom: {m['from']} <{m['address']}>\n" \
                   f"Subject: {m['subject']}\n\n{m['body']}"
        else:
            others = [a for a in m.get("cc", []) if a.casefold() != m["address"].casefold()] if mode == "all" else []
            who, subj, text = ", ".join([m["address"]] + others), _prefixed("Re", m["subject"]), ""
            title = "Reply all" if mode == "all" else "Reply"
        to.delete(0, "end")
        to.insert(0, who)
        subject.delete(0, "end")
        subject.insert(0, subj)
        body.delete("1.0", "end")
        body.insert("1.0", text)
        body.mark_set("insert", "1.0")
        form.configure(text=title)
        status.configure(text="")
        (to if mode in ("forward", "new") else body).focus_set()   # where a real program puts the cursor
        state["mode"] = mode

    if isinstance(data.get("open"), int) and 0 <= data["open"] < len(inbox):   # a start with a mail open
        lst.selection_set(data["open"])
        show()
    if data.get("sent_count"):                                                  # ... or mail already sent
        status.configure(text=f"Sent ({int(data['sent_count'])})")

    buttons = {}
    for key, label in (("reply", "Reply"), ("replyall", "Reply all"), ("forward", "Forward"), ("new", "New")):
        b = tk.Button(bar, text=label, font=("Segoe UI", 9), padx=4, pady=0,
                      command=lambda k=key: fill({"replyall": "all"}.get(k, k)))
        b.pack(side="left", padx=(10 if key == "reply" else 0, 4))
        buttons[key] = b
    return lambda: {"sent": state["sent"], "opened": state["opened"],
                    "draft": {"to": to.get(), "subject": subject.get(), "body": body.get("1.0", "end-1c")},
                    "boxes": {"send": _box(send_b), "to": _box(to), "subject": _box(subject), "inbox": _box(lst),
                              **{k: _box(b) for k, b in buttons.items()}}}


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
    notes = tk.Text(f, font=FONT, width=28, height=2, wrap="word")
    notes.grid(row=5, column=1, pady=2)
    status = tk.Label(f, text="", font=FONT, fg="#177245")
    status.grid(row=6, column=0, sticky="w")

    pre = data.get("fields") or {}                 # a form someone already filled in
    name.insert(0, str(pre.get("name", "")))
    if pre.get("city") in city["values"]:
        city.set(pre["city"])
    plan.set(str(pre.get("plan", "")))
    news.set(bool(pre.get("newsletter", False)))
    notes.insert("1.0", str(pre.get("notes", "")))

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


def build_notes(tk, ttk, root, data):
    """A notes app: a list on the left, the chosen note on the right. Edits save as you type,
    like Sticky Notes. New makes an empty note; Delete removes the chosen one."""
    notes = [{"title": str(n.get("title", "")), "body": str(n.get("body", ""))} for n in data.get("notes", [])]
    state = {"deleted": [], "chosen": None}
    left = tk.Frame(root)
    left.pack(side="left", fill="y", padx=(10, 4), pady=10)
    lst = tk.Listbox(left, font=FONT, width=16, exportselection=False)
    lst.pack(fill="y", expand=True)
    buttons = tk.Frame(left)
    buttons.pack(fill="x", pady=(6, 0))
    right = tk.Frame(root)
    right.pack(side="left", fill="both", expand=True, padx=(4, 10), pady=10)
    title = tk.Entry(right, font=("Segoe UI", 12, "bold"))
    title.pack(fill="x")
    body = tk.Text(right, font=FONT, wrap="word", height=8)
    body.pack(fill="both", expand=True, pady=(6, 0))
    loading = {"on": False}

    def fill(select=None):
        lst.delete(0, "end")
        for n in notes:
            lst.insert("end", n["title"] or "Untitled")
        if select is not None and 0 <= select < len(notes):
            lst.selection_set(select)
            show(select)

    def show(i):
        loading["on"] = True
        state["chosen"] = i
        title.delete(0, "end")
        title.insert(0, notes[i]["title"])
        body.delete("1.0", "end")
        body.insert("1.0", notes[i]["body"])
        loading["on"] = False

    def chosen(_e=None):
        if lst.curselection():
            show(lst.curselection()[0])

    def edited(_e=None):
        i = state["chosen"]
        if loading["on"] or i is None or i >= len(notes):
            return
        notes[i]["title"] = title.get()
        notes[i]["body"] = body.get("1.0", "end-1c")
        lst.delete(i)
        lst.insert(i, notes[i]["title"] or "Untitled")
        lst.selection_set(i)

    def new():
        notes.append({"title": "", "body": ""})
        fill(len(notes) - 1)
        title.focus_set()

    def delete():
        i = state["chosen"]
        if i is None or i >= len(notes):
            return
        state["deleted"].append(notes.pop(i)["title"])
        state["chosen"] = None
        title.delete(0, "end")
        body.delete("1.0", "end")
        fill()

    lst.bind("<<ListboxSelect>>", chosen)
    title.bind("<KeyRelease>", edited)

    def title_enter(_e=None):                 # as in common notes apps: Enter after the title goes to the body
        body.focus_set()
        body.mark_set("insert", "1.0")
        return "break"

    title.bind("<Return>", title_enter)
    body.bind("<KeyRelease>", edited)
    body.bind("<<Paste>>", lambda e: root.after(10, edited))
    new_b = tk.Button(buttons, text="New", font=FONT, width=6, command=new)
    new_b.pack(side="left")
    del_b = tk.Button(buttons, text="Delete", font=FONT, width=6, command=delete)
    del_b.pack(side="left", padx=(4, 0))
    fill(data.get("open"))                    # a start with a note already open (rebuilt end screens)

    def snapshot():
        edited()
        return {"notes": [dict(n) for n in notes], "deleted": state["deleted"],
                "boxes": {"new": _box(new_b), "delete": _box(del_b), "title": _box(title), "body": _box(body)}}

    return snapshot


def build_calendar(tk, ttk, root, data):
    """A week of events as a table. Choose a row to load it into the fields below; Add makes a
    new event from the fields, Update changes the chosen one, Delete removes it."""
    events = [{"title": str(e.get("title", "")), "day": str(e.get("day", "")), "time": str(e.get("time", ""))}
              for e in data.get("events", [])]
    state = {"deleted": []}
    table = ttk.Treeview(root, columns=("day", "time", "title"), show="headings", height=4, selectmode="browse")
    for col, text, w in (("day", "Day", 90), ("time", "Time", 60), ("title", "Event", 160)):
        table.heading(col, text=text)
        table.column(col, width=w, anchor="w")
    style = ttk.Style(root)
    from tkinter import font as tkfont

    style.configure("Treeview", font=FONT, rowheight=tkfont.Font(root, font=FONT).metrics("linespace") + 6)
    style.configure("Treeview.Heading", font=FONT)
    table.pack(fill="both", expand=True, padx=10, pady=(10, 4))
    form = tk.Frame(root)
    form.pack(fill="x", padx=10)
    what = tk.Entry(form, font=FONT, width=24)
    day = ttk.Combobox(form, font=FONT, width=10, values=DAYS, state="readonly")
    when = tk.Entry(form, font=FONT, width=7)
    tk.Label(form, text="Event", font=FONT).grid(row=0, column=0, sticky="w")
    what.grid(row=0, column=1, columnspan=3, padx=(2, 0), pady=(0, 4), sticky="we")
    for i, (lab, w) in enumerate((("Day", day), ("Time", when))):
        tk.Label(form, text=lab, font=FONT).grid(row=1, column=2 * i, sticky="w", padx=(0 if i == 0 else 8, 0))
        w.grid(row=1, column=2 * i + 1, padx=(2, 0), sticky="w")
    row = tk.Frame(root)
    row.pack(fill="x", padx=10, pady=(4, 10))

    def order(e):
        return (DAYS.index(e["day"]) if e["day"] in DAYS else 9, e["time"])

    def fill():
        events.sort(key=order)
        table.delete(*table.get_children())
        for i, e in enumerate(events):
            table.insert("", "end", iid=str(i), values=(e["day"], e["time"], e["title"]))

    def chosen(_e=None):
        sel = table.selection()
        if not sel:
            return
        e = events[int(sel[0])]
        what.delete(0, "end")
        what.insert(0, e["title"])
        day.set(e["day"])
        when.delete(0, "end")
        when.insert(0, e["time"])

    def fields():
        return {"title": what.get().strip(), "day": day.get(), "time": when.get().strip()}

    def add():
        f = fields()
        if f["title"] and f["day"]:
            events.append(f)
            fill()

    def update():
        sel = table.selection()
        if sel and fields()["title"]:
            events[int(sel[0])] = fields()
            fill()

    def delete():
        sel = table.selection()
        if sel:
            state["deleted"].append(events.pop(int(sel[0])))
            fill()

    table.bind("<<TreeviewSelect>>", chosen)
    add_b = tk.Button(row, text="Add", font=FONT, width=7, command=add)
    upd_b = tk.Button(row, text="Update", font=FONT, width=7, command=update)
    del_b = tk.Button(row, text="Delete", font=FONT, width=7, command=delete)
    for b in (add_b, upd_b, del_b):
        b.pack(side="left", padx=(0, 4))
    fill()
    return lambda: {"events": sorted((dict(e) for e in events), key=order), "deleted": state["deleted"],
                    "boxes": {"add": _box(add_b), "update": _box(upd_b), "delete": _box(del_b), "table": _box(table)}}


def build_web(tk, ttk, root, data):
    """A browser-like practice page with made-up local pages: an address bar (demo:// only, never
    the internet), Back, a search box, links, and pages that can carry a contact form."""
    pages = data.get("pages", {})
    state = {"page": data.get("start", "home"), "history": [], "searches": [], "sent": [], "visited": []}
    bar = tk.Frame(root)
    bar.pack(fill="x", padx=10, pady=(10, 4))
    back_b = tk.Button(bar, text="\u2190 Back", font=FONT, width=7)
    back_b.pack(side="left")
    address = tk.Entry(bar, font=FONT)
    address.pack(side="left", fill="x", expand=True, padx=6)
    query = tk.Entry(bar, font=FONT, width=16)
    query.pack(side="left")
    search_b = tk.Button(bar, text="Search", font=FONT)
    search_b.pack(side="left", padx=(4, 0))
    body = tk.Frame(root, bg="white", highlightthickness=1, highlightbackground="#c9ced8")
    body.pack(fill="both", expand=True, padx=10, pady=(0, 10))
    boxes = {}
    widgets = {}

    def go(name, remember=True):
        if name not in pages and name != "search":
            name = "missing"
        if remember and state["page"] != name:
            state["history"].append(state["page"])
        state["page"] = name
        state["visited"].append(name)
        draw()

    def back():
        if state["history"]:
            go(state["history"].pop(), remember=False)

    def search(_e=None):
        q = query.get().strip()
        if q:
            state["searches"].append(q)
            state["results"] = [k for k, pg in pages.items()
                                if q.casefold() in (pg.get("title", "") + " " + pg.get("text", "")).casefold()]
            go("search")

    def typed(_e=None):
        name = address.get().strip().removeprefix("demo://").strip("/")
        go(name or "home")

    def draw():
        for w in body.winfo_children():
            w.destroy()
        widgets.clear()
        name = state["page"]
        address.delete(0, "end")
        address.insert(0, f"demo://{name}")
        if name == "search":
            pg = {"title": f"Results for \u201c{state['searches'][-1]}\u201d",
                  "text": "" if state.get("results") else "Nothing found.",
                  "links": [[pages[k].get("title", k), k] for k in state.get("results", [])]}
        else:
            pg = pages.get(name, {"title": "Page not found", "text": "There is no such page here."})
        tk.Label(body, text=pg.get("title", ""), font=("Segoe UI", 14, "bold"), bg="white", anchor="w").pack(
            fill="x", padx=12, pady=(8, 2))
        if pg.get("text"):
            tk.Label(body, text=pg["text"], font=FONT, bg="white", anchor="w", justify="left",
                     wraplength=int(root.winfo_fpixels("1i") / 96 * 700)).pack(fill="x", padx=12)
        for i, (label, target) in enumerate(pg.get("links", [])):
            link = tk.Label(body, text=label, font=(FONT[0], FONT[1], "underline"), fg="#1a56db", bg="white",
                            cursor="hand2", anchor="w")
            link.pack(anchor="w", padx=12, pady=1)
            link.bind("<Button-1>", lambda _e, t=target: go(t))
            widgets[f"link{i + 1}"] = link
        if pg.get("form"):
            f = tk.Frame(body, bg="white")
            f.pack(fill="x", padx=12, pady=4)
            fields = {}
            for r, lab in enumerate(("Name", "Email", "Message")):
                tk.Label(f, text=lab, font=FONT, bg="white", width=8, anchor="w").grid(row=r, column=0, sticky="w")
                e = tk.Entry(f, font=FONT, width=40)
                e.grid(row=r, column=1, pady=1, sticky="w")
                fields[lab.lower()] = e
                widgets[lab.lower()] = e

            def send():
                state["sent"].append({k: e.get().strip() for k, e in fields.items()})
                for e in fields.values():
                    e.delete(0, "end")
                done.configure(text="Thanks, we got your message.")

            sb = tk.Button(f, text=pg.get("button", "Send"), font=FONT, width=8, command=send)
            sb.grid(row=3, column=1, sticky="e", pady=4)
            done = tk.Label(f, text="", font=FONT, fg="#177245", bg="white")
            done.grid(row=3, column=1, sticky="w")
            widgets["send"] = sb

    back_b.configure(command=back)
    search_b.configure(command=search)
    query.bind("<Return>", search)
    address.bind("<Return>", typed)
    draw()

    def snapshot():
        boxes = {k: _box(w) for k, w in widgets.items() if w.winfo_exists()}
        boxes.update(back=_box(back_b), search=_box(query), address=_box(address))
        return {"page": state["page"], "visited": state["visited"], "searches": state["searches"],
                "sent": state["sent"], "boxes": boxes}

    return snapshot


def build_chat(tk, ttk, root, data):
    """A team chat: the conversation above, a message box and Send below. Enter sends."""
    me = data.get("me", "You")
    msgs = [dict(m) for m in data.get("messages", [])]
    state = {"sent": []}
    log = tk.Text(root, font=FONT, wrap="word", state="disabled", bg="#f4f5f8", height=8)
    log.tag_configure("who", font=(FONT[0], FONT[1], "bold"))
    log.pack(fill="both", expand=True, padx=10, pady=(10, 4))
    row = tk.Frame(root)
    row.pack(fill="x", padx=10, pady=(0, 10))
    box = tk.Entry(row, font=FONT)
    box.pack(side="left", fill="x", expand=True)

    def fill():
        log.configure(state="normal")
        log.delete("1.0", "end")
        for m in msgs:
            log.insert("end", f"{m['from']}: ", "who")
            log.insert("end", f"{m['text']}\n")
        log.configure(state="disabled")
        log.see("end")

    def send(_e=None):
        text = box.get().strip()
        if text:
            state["sent"].append(text)
            msgs.append({"from": me, "text": text})
            box.delete(0, "end")
            fill()

    send_b = tk.Button(row, text="Send", font=FONT, width=8, command=send)
    send_b.pack(side="left", padx=(6, 0))
    box.bind("<Return>", send)
    fill()
    return lambda: {"sent": state["sent"], "draft": box.get(),
                    "boxes": {"send": _box(send_b), "message": _box(box), "chat": _box(log)}}


BUILDERS = {"invoice": build_invoice, "sheet": build_sheet, "mail": build_mail, "form": build_form,
            "files": build_files, "notes": build_notes, "calendar": build_calendar, "web": build_web,
            "chat": build_chat}


def run(kind: str, data: dict, state_path: Path, seconds: float = 180.0, focus: bool = False) -> int:
    import tkinter as tk
    from tkinter import ttk

    if kind not in BUILDERS:
        print(f"unknown app {kind!r}; choose from: {', '.join(BUILDERS)}")
        return 2
    state_path.parent.mkdir(parents=True, exist_ok=True)
    if os.environ.get("FREEFALL_WEB_APPS") == "1":       # the same app as a web app in a real browser
        from . import webdesk

        if webdesk.has(kind):
            place = PLACES[kind]
            try:
                place = json.loads(os.environ.get("FREEFALL_PLACES") or "{}").get(kind) or place
            except ValueError:
                pass
            return webdesk.run(kind, data, state_path, webdesk.page_title(kind), webdesk.window_place(place),
                               seconds, focus)
    try:  # real screen pixels everywhere: sharp text, and "boxes" match what run --mark expects
        from .winplatform import ensure_dpi_aware

        ensure_dpi_aware()
    except Exception:
        pass
    root = tk.Tk()
    root.title(TITLES[kind])
    scale = max(1.0, root.winfo_fpixels("1i") / 96.0)
    place = PLACES[kind]
    try:   # the demo video lays each scene out to fill its stage
        place = json.loads(os.environ.get("FREEFALL_PLACES") or "{}").get(kind) or place
    except ValueError:
        pass
    w, h, x, y = (int(v * scale) for v in place)
    root.geometry(f"{w}x{h}+{x}+{y}")
    global FONT
    if os.environ.get("FREEFALL_PLAIN_APPS") == "1":        # the old grey look, for before/after pictures
        snapshot = BUILDERS[kind](tk, ttk, root, data)
    else:
        from . import demotheme

        themed, card = demotheme.dress(tk, ttk, root, kind, TITLES[kind])
        FONT = (themed.body, 11)
        snapshot = BUILDERS[kind](themed, ttk, card, data)

    def tick():
        write_state(state_path, {"kind": kind, **snapshot()})
        root.after(200, tick)

    root.after(200, tick)
    if focus:
        root.after(200, lambda: (root.lift(), root.focus_force()))
    root.after(int(seconds * 1000), root.destroy)
    root.mainloop()
    return 0
