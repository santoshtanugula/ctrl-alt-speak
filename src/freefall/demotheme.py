"""The practice apps' look: Ctrl+Alt+Speak's paper, ink and violet, flat rounded buttons.

Each app is built with plain Tk calls (tk.Button, tk.Entry, ...). `Themed(tk)` stands in for
the tkinter module and fills in the house style wherever the app did not choose a colour, so
behaviour, widget names, state files and boxes stay exactly as they were.
"""
from __future__ import annotations

import sys
import zlib
from pathlib import Path

PAPER = "#EDF0F7"
CARD = "#FFFFFF"
INK = "#141A3A"
MUTED = "#6A7194"
LINE = "#DCE1EC"
FIELD = "#F6F7FB"
VIOLET = "#6B4DFF"
VIOLET_DOWN = "#5537EA"
VIOLET_SOFT = "#ECE8FF"
MINT = "#19C99A"
MINT_INK = "#0E8F6C"
ROSE = "#E5476B"
ZEBRA = "#F7F8FC"

BODY = "Instrument Sans"
HEAD = "Bricolage Grotesque"
FALLBACK = "Segoe UI Variable Text" if sys.platform == "win32" else "Helvetica"
FONT_DIR = Path(__file__).parent / "assets" / "fonts"
_loaded: dict[str, bool] = {}

# Legacy colours some apps set by hand, mapped to the house style.
MAP = {"white": CARD, "#f4f5f8": FIELD, "#c9ced8": LINE, "#177245": MINT_INK, "#1a56db": VIOLET}
DANGER = {"delete", "remove"}
QUIET = {"← back", "back", "rename", "update", "new"}


def load_fonts() -> bool:
    """Make our fonts usable by Tk in this process only (FR_PRIVATE); nothing is installed."""
    if "ok" in _loaded:
        return _loaded["ok"]
    ok = False
    if sys.platform == "win32":
        import ctypes

        add = ctypes.windll.gdi32.AddFontResourceExW
        n = sum(add(str(f), 0x10, 0) > 0 for f in sorted(FONT_DIR.glob("*.ttf")))
        ok = n >= 2
    _loaded["ok"] = ok
    return ok


def families(root) -> tuple[str, str]:
    from tkinter import font as tkfont

    have = set(tkfont.families(root))
    body = BODY if BODY in have else FALLBACK
    head = HEAD if HEAD in have else body
    return body, head


class RoundButton:
    """A flat button with rounded corners, drawn on a canvas. Same calls as tk.Button where the
    apps use them: command, text, width (in characters), configure, invoke, pack/grid."""

    def __new__(cls, tk, master, kind="primary", **kw):
        from tkinter import font as tkfont

        text = kw.pop("text", "")
        command = kw.pop("command", None)
        font = kw.pop("font", None) or (BODY, 11)
        chars = kw.pop("width", None)
        for k in ("relief", "bd", "borderwidth", "padx", "pady", "bg", "fg", "activebackground", "cursor"):
            kw.pop(k, None)
        bg = _bg(master)
        f = tkfont.Font(master, font=font)
        scale = max(1.0, master.winfo_fpixels("1i") / 96.0)
        w = max(f.measure(text) + int(28 * scale), f.measure("0") * (chars or 0) + int(12 * scale))
        h = f.metrics("linespace") + int(14 * scale)
        c = tk.Canvas(master, width=w, height=h, bg=bg, highlightthickness=0, bd=0, cursor="hand2",
                      takefocus=1, **kw)
        colours = {"primary": (VIOLET, VIOLET_DOWN, "#FFFFFF", None),
                   "quiet": (CARD, VIOLET_SOFT, INK, LINE),
                   "danger": (CARD, "#FDECEF", ROSE, "#F4C3CE")}[kind]
        c._rb = {"text": text, "command": command, "font": f, "fill": colours[0], "down": colours[1],
                 "fg": colours[2], "line": colours[3], "state": "normal", "hover": False, "r": int(8 * scale)}

        def draw(_e=None):
            s = c._rb
            c.delete("all")
            W, H = c.winfo_width() or w, c.winfo_height() or h
            fill = s["down"] if s["hover"] else s["fill"]
            _round_rect(c, 1, 1, W - 1, H - 1, s["r"], fill=fill, outline=s["line"] or fill)
            c.create_text(W / 2, H / 2, text=s["text"], fill=s["fg"], font=s["font"])

        def invoke(_e=None):
            if c._rb["state"] != "disabled" and c._rb["command"]:
                c._rb["command"]()

        base_configure = c.configure

        def configure(cnf=None, **k):
            k.update(cnf or {})
            for key in ("command", "text", "state"):
                if key in k:
                    c._rb[key] = k.pop(key)
            if k:
                base_configure(**k)
            draw()

        def hover(on):
            c._rb["hover"] = on
            draw()

        c.configure = c.config = configure
        c.invoke = invoke
        c.bind("<Configure>", draw)
        c.bind("<ButtonRelease-1>", lambda e: invoke() if 0 <= e.x < c.winfo_width() and 0 <= e.y < c.winfo_height() else None)
        c.bind("<Enter>", lambda _e: hover(True))
        c.bind("<Leave>", lambda _e: hover(False))
        c.bind("<Return>", invoke)
        c.bind("<space>", invoke)
        draw()
        return c


AVATARS = ("#6B4DFF", "#19C99A", "#F5A300", "#E5476B", "#2F80ED", "#9B51E0")


class MailList:
    """An inbox list with a round initial for each sender. Answers the Listbox calls the mail
    app makes (insert, delete, curselection, selection_set, <<ListboxSelect>>)."""

    def __new__(cls, tk, master, body, **kw):
        from tkinter import font as tkfont

        scale = max(1.0, master.winfo_fpixels("1i") / 96.0)
        frame = tk.Frame(master, bg=CARD, highlightthickness=1, highlightbackground=LINE, takefocus=1)
        width = kw.get("width")
        if width:
            frame.configure(width=tkfont.Font(master, font=(body, 11)).measure("0") * width)
        frame.pack_propagate(False)
        frame.grid_propagate(False)
        frame.configure(height=int(28 * scale) * max(3, kw.get("height", 4)))
        rows, chosen = [], {"i": None}

        def paint():
            for i, (row, parts) in enumerate(rows):
                bg = VIOLET_SOFT if i == chosen["i"] else CARD
                for w in [row] + parts:
                    w.configure(bg=bg)

        def pick(i):
            chosen["i"] = i
            paint()
            frame.focus_set()
            frame.event_generate("<<ListboxSelect>>")

        def insert(_where, text):
            who, _, subject = str(text).partition(": ")
            i = len(rows)
            row = tk.Frame(frame, bg=CARD, cursor="hand2")
            row.pack(fill="x", padx=2, pady=(2, 0))
            d = int(22 * scale)
            av = tk.Canvas(row, width=d, height=d, bg=CARD, highlightthickness=0, cursor="hand2")
            col = AVATARS[zlib.crc32(who.encode()) % len(AVATARS)]
            av.create_oval(1, 1, d - 1, d - 1, fill=col, outline=col)
            av.create_text(d / 2, d / 2, text=(who[:1] or "?").upper(), fill="white", font=(body, 9, "bold"))
            av.pack(side="left", padx=(6, 8), pady=3)
            name = tk.Label(row, text=who, font=(body, 11, "bold"), fg=INK, bg=CARD, cursor="hand2")
            name.pack(side="left")
            subj = tk.Label(row, text=subject, font=(body, 11), fg=MUTED, bg=CARD, anchor="w", cursor="hand2")
            subj.pack(side="left", padx=(8, 4), fill="x", expand=True)
            for w in (row, av, name, subj):
                w.bind("<Button-1>", lambda _e, i=i: pick(i))
            rows.append((row, [av, name, subj]))

        def delete(_first, _last=None):
            for row, _ in rows:
                row.destroy()
            rows.clear()
            chosen["i"] = None

        def step(d):
            if rows:
                pick(max(0, min(len(rows) - 1, (chosen["i"] if chosen["i"] is not None else -1) + d)))

        frame.insert = insert
        frame.delete = delete
        frame.curselection = lambda: () if chosen["i"] is None else (chosen["i"],)
        frame.selection_set = lambda i: (chosen.update(i=int(i)), paint())
        frame.size = lambda: len(rows)
        frame.bind("<Up>", lambda _e: step(-1))
        frame.bind("<Down>", lambda _e: step(1))
        return frame


def _round_rect(c, x1, y1, x2, y2, r, **kw):
    pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
           x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
    return c.create_polygon(pts, smooth=True, **kw)


def _bg(w) -> str:
    try:
        return w.cget("bg")
    except Exception:
        return CARD


def _font(font, body, head):
    if not font:
        return (body, 11)
    if isinstance(font, tuple) and font and font[0] in ("Segoe UI", BODY, FALLBACK):
        bold = any("bold" in str(x) for x in font[2:])
        size = font[1] if len(font) > 1 else 11
        if bold and size >= 12:
            return (head, size, "bold")
        rest = tuple(x for x in font[2:])
        return (body, size) + rest
    return font


class Themed:
    """Stands in for the tkinter module while an app is built."""

    def __init__(self, tk, root):
        self._tk = tk
        self.body, self.head = families(root)

    def __getattr__(self, name):
        return getattr(self._tk, name)

    def _common(self, master, kw, fg=True):
        for k in ("bg", "background", "fg", "foreground", "highlightbackground", "selectcolor"):
            if isinstance(kw.get(k), str) and kw[k].lower() in MAP:
                kw[k] = MAP[kw[k].lower()]
        kw.setdefault("bg", kw.pop("background", None) or _bg(master))
        if fg:
            kw.setdefault("fg", kw.pop("foreground", None) or INK)
        if "font" in kw or fg:
            kw["font"] = _font(kw.get("font"), self.body, self.head)
        return kw

    def Frame(self, master=None, **kw):
        kw.setdefault("bg", MAP.get(str(kw.get("bg", "")).lower(), kw.get("bg")) or _bg(master))
        if str(kw.get("highlightbackground", "")).lower() in MAP:
            kw["highlightbackground"] = MAP[kw["highlightbackground"].lower()]
        return self._tk.Frame(master, **kw)

    def Label(self, master=None, **kw):
        return self._tk.Label(master, **self._common(master, kw))

    def LabelFrame(self, master=None, **kw):
        kw = self._common(master, kw)
        kw["fg"] = MUTED
        kw.setdefault("relief", "flat")
        kw.setdefault("bd", 0)
        return self._tk.LabelFrame(master, **kw)

    def Entry(self, master=None, **kw):
        kw = self._common(master, kw)
        kw["bg"] = FIELD if kw["bg"] in (CARD, PAPER) else kw["bg"]
        kw.setdefault("relief", "flat")
        kw.setdefault("highlightthickness", 1)
        kw.setdefault("highlightbackground", LINE)
        kw.setdefault("highlightcolor", VIOLET)
        kw.setdefault("insertbackground", INK)
        kw.setdefault("selectbackground", VIOLET_SOFT)
        kw.setdefault("selectforeground", INK)
        kw.setdefault("disabledbackground", FIELD)
        return self._tk.Entry(master, **kw)

    def Text(self, master=None, **kw):
        kw = self._common(master, kw)
        kw["bg"] = FIELD if kw["bg"] in (CARD, PAPER) else kw["bg"]
        for k, v in (("relief", "flat"), ("highlightthickness", 1), ("highlightbackground", LINE),
                     ("highlightcolor", VIOLET), ("insertbackground", INK), ("selectbackground", VIOLET_SOFT),
                     ("selectforeground", INK), ("padx", 6), ("pady", 3)):
            kw.setdefault(k, v)
        return self._tk.Text(master, **kw)

    def Listbox(self, master=None, **kw):
        kw = self._common(master, kw)
        kw["bg"] = CARD
        for k, v in (("relief", "flat"), ("highlightthickness", 1), ("highlightbackground", LINE),
                     ("highlightcolor", LINE), ("selectbackground", VIOLET_SOFT), ("selectforeground", INK),
                     ("activestyle", "none"), ("bd", 0)):
            kw.setdefault(k, v)
        return self._tk.Listbox(master, **kw)

    def Checkbutton(self, master=None, **kw):
        kw = self._common(master, kw)
        kw.setdefault("activebackground", kw["bg"])
        kw.setdefault("selectcolor", CARD)
        kw.setdefault("bd", 0)
        return self._tk.Checkbutton(master, **kw)

    def Radiobutton(self, master=None, **kw):
        """A radio button as on a real form: a dot to the left, and the chosen one in violet and bold.
        It was a flat pill with no dot, and "not chosen" looked like "chosen" except for a faint tint:
        live, the fields check passed a form whose plan was never picked (2 of 6 runs)."""
        kw = self._common(master, kw)
        for k, v in (("indicatoron", 1), ("selectcolor", CARD), ("activebackground", kw["bg"]),
                     ("relief", "flat"), ("bd", 0), ("padx", 6), ("pady", 2), ("highlightthickness", 0),
                     ("cursor", "hand2")):
            kw.setdefault(k, v)
        rb = self._tk.Radiobutton(master, **kw)
        var, value, font = kw.get("variable"), kw.get("value"), kw["font"]
        if var is not None and isinstance(font, tuple):
            plain, bold = font[:2], font[:2] + ("bold",)

            def show(*_):
                try:
                    chosen = var.get() == value
                    rb.configure(fg=VIOLET if chosen else INK, activeforeground=VIOLET if chosen else INK,
                                 font=bold if chosen else plain)
                except Exception:
                    pass                                # the window is closing

            var.trace_add("write", show)
            show()
        return rb

    def MailList(self, master=None, **kw):
        return MailList(self._tk, master, self.body, **kw)

    def Button(self, master=None, **kw):
        kw["font"] = _font(kw.get("font"), self.body, self.head)
        text = str(kw.get("text", "")).strip().lower()
        kind = "danger" if text in DANGER else "quiet" if text in QUIET else "primary"
        return RoundButton(self._tk, master, kind, **kw)


def style_ttk(root, ttk, body: str) -> None:
    s = ttk.Style(root)
    try:
        s.theme_use("clam")
    except Exception:
        return
    s.configure(".", background=CARD, foreground=INK, font=(body, 11), bordercolor=LINE, lightcolor=LINE,
                darkcolor=LINE, troughcolor=PAPER, focuscolor=VIOLET)
    scale = max(1.0, root.winfo_fpixels("1i") / 96.0)
    s.configure("TCombobox", fieldbackground=FIELD, background=CARD, arrowcolor=MUTED, padding=3,
                arrowsize=int(11 * scale),
                selectbackground=FIELD, selectforeground=INK)
    s.map("TCombobox", fieldbackground=[("readonly", FIELD)], bordercolor=[("focus", VIOLET)],
          selectbackground=[("readonly", FIELD)], selectforeground=[("readonly", INK)])
    root.option_add("*TCombobox*Listbox.background", CARD)
    root.option_add("*TCombobox*Listbox.foreground", INK)
    root.option_add("*TCombobox*Listbox.selectBackground", VIOLET_SOFT)
    root.option_add("*TCombobox*Listbox.selectForeground", INK)
    root.option_add("*TCombobox*Listbox.font", (body, 11))
    s.configure("Treeview", background=CARD, fieldbackground=CARD, foreground=INK, borderwidth=0)
    s.map("Treeview", background=[("selected", VIOLET_SOFT)], foreground=[("selected", INK)])
    s.configure("Treeview.Heading", background=CARD, foreground=MUTED, relief="flat", borderwidth=0,
                font=(body, 10, "bold"))
    s.map("Treeview.Heading", background=[("active", ZEBRA)])
    s.configure("TSeparator", background=LINE)


GLYPHS = {"invoice": "₹", "sheet": "▦", "mail": "✉", "form": "✎", "files": "▤",
          "notes": "✍", "calendar": "◷", "web": "◎", "chat": "◍"}


def dress(tk, ttk, root, kind: str, title: str):
    """Paper window, a header bar with the app's name, and a white card the app is built in.
    Returns (themed tk, card)."""
    load_fonts()
    body, head = families(root)
    scale = max(1.0, root.winfo_fpixels("1i") / 96.0)
    root.configure(bg=PAPER)
    style_ttk(root, ttk, body)
    bar = tk.Frame(root, bg=PAPER)
    bar.pack(fill="x", padx=int(12 * scale), pady=(int(6 * scale), int(4 * scale)))
    size = int(20 * scale)
    badge = tk.Canvas(bar, width=size, height=size, bg=PAPER, highlightthickness=0)
    _round_rect(badge, 0, 0, size, size, int(6 * scale), fill=VIOLET, outline=VIOLET)
    badge.create_text(size / 2, size / 2, text=GLYPHS.get(kind, "●"), fill="white", font=(body, 10, "bold"))
    badge.pack(side="left")
    tk.Label(bar, text=title.replace("Demo ", ""), font=(head, 12, "bold"), bg=PAPER, fg=INK).pack(
        side="left", padx=(int(8 * scale), 0))
    tk.Label(bar, text="practice app · made-up data", font=(body, 9), bg=PAPER, fg=MUTED).pack(side="right")
    card = tk.Frame(root, bg=CARD, highlightthickness=1, highlightbackground=LINE)
    card.pack(fill="both", expand=True, padx=int(10 * scale), pady=(0, int(10 * scale)))
    card.title = root.title                       # apps may still treat it like the window
    card.toolbar = bar                            # apps may put their own buttons in the header
    return Themed(tk, root), card
