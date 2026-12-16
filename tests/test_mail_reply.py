"""The practice mail acts like a real mail program: Reply fills in the sender's address and
"Re: subject", Reply all adds the others, Forward carries the mail, New clears the form."""
import re

import pytest

tk = pytest.importorskip("tkinter")
from tkinter import ttk  # noqa: E402

import pytest

from freefall.demodesk import build_mail

INBOX = {"inbox": [
    {"from": "Kavya", "address": "kavya@example.com", "subject": "Team lunch",
     "cc": ["rohan@example.com", "meera@example.com"], "body": "Lunch is on Friday, who is in?"},
    {"from": "Rohan", "address": "rohan@example.com", "subject": "Re: Plan", "body": "Gate code 4417."}]}


@pytest.fixture(scope="module")
def tk_root():
    try:
        root = tk.Tk()             # one per module: making many Tk roots in a row is flaky on Windows
    except tk.TclError:
        pytest.skip("no display")
    root.withdraw()
    yield root
    root.destroy()


@pytest.fixture
def mail(tk_root):
    root = tk.Frame(tk_root)
    root.pack()
    state = build_mail(tk, ttk, root, INBOX)
    widgets = {}

    def walk(w):
        for c in w.winfo_children():
            if isinstance(c, tk.Button):
                widgets[c.cget("text")] = c
            elif isinstance(c, tk.Listbox):
                widgets["list"] = c
            elif isinstance(c, tk.Text) and c.cget("state") == "disabled":
                widgets["reading"] = c
            walk(c)
    walk(root)

    def open_(i):
        widgets["list"].selection_clear(0, "end")
        widgets["list"].selection_set(i)
        # a withdrawn window gets no generated events: run the list's select handler directly
        cmd = re.search(r"\[(\S+)", widgets["list"].bind("<<ListboxSelect>>")).group(1)
        tk_root.tk.call(cmd, *(["0"] * 7 + ["??"] * 7 + ["0"] * 5))
    yield state, widgets, open_
    root.destroy()


def test_reply_fills_only_the_sender_and_re_subject(mail):
    state, w, open_ = mail
    open_(0)
    w["Reply"].invoke()
    d = state()["draft"]
    assert d["to"] == "kavya@example.com" and d["subject"] == "Re: Team lunch" and d["body"] == ""


def test_reply_all_adds_everyone_else(mail):
    state, w, open_ = mail
    open_(0)
    w["Reply all"].invoke()
    assert state()["draft"]["to"] == "kavya@example.com, rohan@example.com, meera@example.com"


def test_forward_carries_the_mail_and_leaves_to_empty(mail):
    state, w, open_ = mail
    open_(1)
    w["Forward"].invoke()
    d = state()["draft"]
    assert d["to"] == "" and d["subject"] == "Fwd: Re: Plan" and "Gate code 4417." in d["body"]


def test_re_is_not_doubled_and_new_clears(mail):
    state, w, open_ = mail
    open_(1)
    w["Reply"].invoke()
    assert state()["draft"]["subject"] == "Re: Plan"
    w["New"].invoke()
    assert state()["draft"] == {"to": "", "subject": "", "body": ""}


def test_reply_with_no_mail_open_does_nothing(mail):
    state, w, _ = mail
    w["Reply"].invoke()
    assert state()["draft"] == {"to": "", "subject": "", "body": ""}


def test_the_reading_pane_shows_name_address_and_cc(mail):
    _, w, open_ = mail
    open_(0)
    text = w["reading"].get("1.0", "end")
    assert "From: Kavya <kavya@example.com>" in text and "Cc: rohan@example.com, meera@example.com" in text


def test_the_buttons_have_boxes(mail):
    state, _, _ = mail
    assert {"reply", "replyall", "forward", "new"} <= set(state()["boxes"])


def test_the_message_follows_the_header_with_no_blank_line(mail):
    _, w, open_ = mail
    open_(0)
    lines = w["reading"].get("1.0", "end-1c").split("\n")
    assert lines == ["From: Kavya <kavya@example.com>", "Cc: rohan@example.com, meera@example.com",
                     "Lunch is on Friday, who is in?"]
