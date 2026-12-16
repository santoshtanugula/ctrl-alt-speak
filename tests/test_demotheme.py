"""The restyled practice apps report exactly what the plain ones did."""
import random

import pytest

pytest.importorskip("tkinter")  # a Python built without Tk cannot open the practice apps

from freefall import demodesk, showcase as sh


def sample(kind):
    for t in sh.build(random.Random(5)):
        for a in t.apps:
            if a.kind == kind:
                return a.data
    return {"pages": {"home": {"title": "Home", "text": "Hi", "links": [["About", "about"]]},
                      "about": {"title": "About", "form": True}}} if kind == "web" else \
        {"messages": [{"from": "Meera", "text": "Hello"}]}


def tk_root():
    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    root.withdraw()
    return tk, root


@pytest.mark.parametrize("kind", sorted(demodesk.BUILDERS))
def test_themed_app_reports_the_same_state_and_boxes(kind):
    from tkinter import ttk

    from freefall import demotheme

    tk, plain_root = tk_root()
    try:
        plain = demodesk.BUILDERS[kind](tk, ttk, plain_root, sample(kind))()
        root = tk.Toplevel(plain_root)
        themed, card = demotheme.dress(tk, ttk, root, kind, demodesk.TITLES[kind])
        dressed = demodesk.BUILDERS[kind](themed, ttk, card, sample(kind))()
        root.update()
        assert set(dressed) == set(plain)
        assert set(dressed.get("boxes", {})) == set(plain.get("boxes", {}))
        assert {k: v for k, v in dressed.items() if k != "boxes"} == {k: v for k, v in plain.items() if k != "boxes"}
    finally:
        plain_root.destroy()


def test_round_buttons_run_their_command_like_tk_buttons():
    from tkinter import ttk

    from freefall import demotheme

    tk, root = tk_root()
    try:
        themed, card = demotheme.dress(tk, ttk, root, "form", "Demo Form")
        hits = []
        b = themed.Button(card, text="Submit", command=lambda: hits.append(1))
        b.invoke()
        b.configure(command=lambda: hits.append(2))
        b.invoke()
        b.configure(state="disabled")
        b.invoke()
        assert hits == [1, 2]
        assert themed.Button(card, text="Delete")._rb["fg"] == demotheme.ROSE
    finally:
        root.destroy()
