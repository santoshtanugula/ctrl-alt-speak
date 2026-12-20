"""Numbered controls: the planner clicks `#7` instead of guessing pixels."""
import asyncio
import io

from PIL import Image

from freefall.commands import NORM1000, Command, LineParser, Rejected
from freefall.controls import Control, describe, draw, number
from freefall.types import DisplayGeometry, Frame


def screen():
    buf = io.BytesIO()
    Image.new("RGB", (1280, 832), (240, 240, 240)).save(buf, "JPEG")
    # a 1920x1248 screen at 150%: screenshot pixel = screen pixel / 1.5
    return Frame(buf.getvalue(), 1280, 832, 0.0, display=DisplayGeometry(0, 0.0, 0.0, 1920.0, 1248.0, 1.5))


FORM = [
    Control("radio", "Team", (1200, 700, 1290, 744)),
    Control("radio", "Basic", (1000, 700, 1080, 744)),
    Control("radio", "Pro", (1080, 700, 1145, 744)),
    Control("button", "Submit", (1580, 919, 1747, 969)),
    Control("button", "Submit", (1584, 923, 1743, 965)),       # the same button, wrapped
    Control("text box", "Full name", (1000, 600, 1700, 640)),
    Control("button", "", (0, 0, 1920, 1248)),                  # a pane posing as a button
    Control("link", "", (100, 100, 200, 120)),                  # nothing to call it by
    Control("button", "Elsewhere", (2500, 100, 2600, 140)),     # on the other screen
]


def test_controls_are_numbered_in_reading_order_one_per_spot():
    got = number(FORM, screen())
    assert [(c.n, c.role, c.name) for c in got] == [
        (1, "text box", "Full name"), (2, "radio", "Basic"), (3, "radio", "Pro"), (4, "radio", "Team"),
        (5, "button", "Submit")]
    team = got[3]
    assert team.at == ((800 + 859) // 2, (466 + 495) // 2)       # its centre, in screenshot pixels


def test_the_picture_gets_badges_and_keeps_its_size():
    f = screen()
    marked = draw(f, number(FORM, f))
    assert (marked.width, marked.height, marked.display) == (f.width, f.height, f.display)
    img = Image.open(io.BytesIO(marked.jpeg))
    assert marked.jpeg != f.jpeg and img.size == (1280, 832)


def test_the_planner_is_told_names_never_contents():
    text = describe(number(FORM, screen()))
    assert '#4 radio "Team"' in text and "click #3" in text and describe([]) == ""


def test_click_by_number_lands_on_the_control():
    p = LineParser(width=1280, height=832, numbers={4: (829, 480)})
    (cmd,) = p.feed("click #4\n")
    assert isinstance(cmd, Command) and (cmd.args["x"], cmd.args["y"]) == (829, 480)
    (cmd,) = p.feed("double #4\n")
    assert cmd.verb == "double"


def test_click_by_number_on_the_grid_lands_within_a_pixel():
    p = LineParser(width=1280, height=832, space=NORM1000, numbers={4: (829, 480)})
    (cmd,) = p.feed("click #4\n")
    assert abs(cmd.args["x"] - 829) <= 1 and abs(cmd.args["y"] - 480) <= 1


def test_a_number_that_is_not_shown_is_refused_with_a_reason():
    p = LineParser(width=1280, height=832, numbers={4: (829, 480)})
    (r,) = p.feed("click #9\n")
    assert isinstance(r, Rejected) and "no control #9" in r.reason


def test_the_brain_numbers_the_planners_picture_and_runs_the_click():
    from test_commit_floor import _live_form

    brain, gate, decider = _live_form(0.9, ["click #2\n", 'done "ok"\n'])
    brain.controls = lambda: [Control("radio", "Basic", (600, 400, 680, 440)), Control("radio", "Pro", (700, 400, 760, 440))]
    asyncio.run(brain.run("choose plan Pro"))
    ctx = brain.provider.calls[0]["messages"][1].content
    assert '#2 radio "Pro"' in ctx
    assert any(abs(getattr(e, "x", 0) - 730) <= 2 for e in brain.executor.backend.posted), \
        [(getattr(e, "kind", ""), getattr(e, "x", None)) for e in brain.executor.backend.posted][:6]


def test_the_walk_stops_at_a_null_pointer_like_comtypes_gives():
    """comtypes ends a sibling list with a NULL pointer (falsy, not None); passing it back raised
    "Invalid pointer" and the walk came back empty on a real Windows PC."""
    import time
    from types import SimpleNamespace

    from freefall import controls, uia

    class Null:                                         # what comtypes returns past the last child
        def __bool__(self):
            return False

    rect = SimpleNamespace(left=10, top=10, right=60, bottom=40)

    def el(kind, name, kids=()):
        return SimpleNamespace(CachedControlType=kind, CachedIsEnabled=True, CachedIsOffscreen=False,
                               CachedIsPassword=False, CachedBoundingRectangle=rect, CachedName=name, kids=list(kids))

    a, b = el(50000, "Send"), el(50004, "To")
    root = el(50032, "Mail", [a, b])

    class Walker:
        def GetFirstChildElementBuildCache(self, e, req):
            return e.kids[0] if e.kids else Null()

        def GetNextSiblingElementBuildCache(self, e, req):
            if isinstance(e, Null):
                raise OSError("Invalid pointer")
            sibs = root.kids
            i = sibs.index(e) if e in sibs else -1
            return sibs[i + 1] if 0 <= i < len(sibs) - 1 else Null()

    fake = SimpleNamespace(CreateCacheRequest=lambda: SimpleNamespace(AddProperty=lambda p: None),
                           ElementFromHandleBuildCache=lambda h, r: root, ControlViewWalker=Walker())
    old = dict(uia._state)
    uia._state["uia"] = fake
    try:
        got = controls._walk(1, time.perf_counter() + 5)
    finally:
        uia._state.clear()
        uia._state.update(old)
    assert [(c.role, c.name) for c in got] == [("button", "Send"), ("text box", "To")]


def test_rows_read_left_to_right_even_when_heights_differ():
    cs = [Control("button", "Inbox", (30, 300, 200, 340)), Control("list item", "Mail from Asha", (300, 296, 1200, 352)),
          Control("button", "New", (30, 200, 200, 250))]
    assert [c.name for c in number(cs, screen())] == ["New", "Inbox", "Mail from Asha"]


def test_badge_sits_beside_the_control_not_on_its_letters():
    from freefall.controls import _badge_spot

    box = (100, 100, 220, 130)
    spot = _badge_spot(box, 16, 17, 800, 600, [], [])
    assert spot[2] <= box[0]                             # wholly left of the control
    # A neighbour on the left takes that room: the badge goes above instead.
    spot = _badge_spot(box, 16, 17, 800, 600, [(40, 100, 98, 130)], [])
    assert spot[3] <= box[1]
    # Boxed in on every side: inside the corner, as before.
    walls = [(40, 100, 98, 130), (100, 60, 220, 98), (100, 132, 220, 160), (222, 100, 300, 130)]
    assert _badge_spot(box, 16, 17, 800, 600, walls, [])[:2] == (100, 100)
    # Two badges never share a spot.
    first = _badge_spot(box, 16, 17, 800, 600, [], [])
    assert _badge_spot(box, 16, 17, 800, 600, [], [first]) != first

    # Never off the window in front (it was cut off at the window's left edge) ...
    spot = _badge_spot((12, 100, 48, 130), 16, 17, 800, 600, [], [], bounds=(8, 8, 792, 592))
    assert spot[0] >= 8 and spot[3] <= 100
    # ... and never on words: a field's label sits left of the field.
    spot = _badge_spot(box, 16, 17, 800, 600, [], [], busy=lambda s, most=0.02: s[2] <= box[0])
    assert spot[3] <= box[1]
    # A box you type in: at its far end, inside (its label and its words are on the left).
    spot = _badge_spot((400, 300, 800, 340), 16, 17, 900, 600, [], [], role="text box")
    assert spot == (783, 301, 799, 318)
    # A big row: inside its own top-left corner, so it cannot be read as a neighbour's number.
    assert _badge_spot((69, 188, 351, 270), 16, 17, 900, 600, [], [], role="list item") == (70, 189, 86, 206)
