"""A click on a Send / Delete / Pay-type button is always asked about.

Found on a real PC: the model's risk score for the very same Delete button was 0.0 in half the
runs, so files were deleted with no question; and after a confirmed Send the mail was sent twice.
"""
import asyncio
import io

from PIL import Image

from freefall.commands import parse_line
from freefall.decide.fake import FakeDecider
from freefall.safety.gate import COMMIT, SafetyGate, close_look
from freefall.types import Frame


def run(coro):
    return asyncio.run(coro)


def frame(w=1280, h=720):
    buf = io.BytesIO()
    Image.new("RGB", (w, h), (240, 240, 240)).save(buf, "JPEG")
    return Frame(buf.getvalue(), w, h, 0.0)


async def yes(cmd, verdict):
    return True


def test_named_delete_button_is_asked_even_when_the_model_says_safe():
    d = FakeDecider({"risk": 0, "commits": 0})
    gate = SafetyGate(d, live=True, confirm=yes)
    gate.label_at = lambda cmd, fr: "Delete"
    v = run(gate.assess(parse_line("click 300 200"), frame(), "Task: tidy the list"))
    assert v.action == "confirm" and v.label == "Delete" and v.question == 'Press "Delete"?'
    assert d.calls == []   # the PC's own name for the button settles it: no model call


def test_second_press_of_the_same_button_says_so():
    gate = SafetyGate(FakeDecider({"risk": 0, "commits": 0}), live=True, confirm=yes)
    gate.label_at = lambda cmd, fr: "Send"
    first = run(gate.check(parse_line("click 300 200"), frame()))
    assert first.action == "allow" and gate.pressed == {"send": 1}
    second = run(gate.assess(parse_line("click 300 200"), frame()))
    assert second.action == "confirm" and "again" in second.question and "1x" in second.question


def test_a_no_is_not_counted_as_pressed():
    async def no(cmd, verdict):
        return False

    gate = SafetyGate(FakeDecider({"risk": 0}), live=True, confirm=no)
    gate.label_at = lambda cmd, fr: "Delete"
    assert run(gate.check(parse_line("click 300 200"), frame())).action == "deny"
    assert gate.pressed == {}


def test_ordinary_buttons_and_unknown_names_go_the_normal_way():
    for name in ("", "Reply", "Sender", "Format", "Bookmarks", "Shared with me", "Order by date", "x" * 60):
        gate = SafetyGate(FakeDecider({"risk": 0, "commits": 0}))
        gate.label_at = lambda cmd, fr, n=name: n
        assert run(gate.assess(parse_line("click 300 200"), frame())).action == "allow", name
    for name in ("Send", "  Send now", "Delete", "Delete 2 files", "Pay now", "Submit", "Place order", "Sign out"):
        assert COMMIT.search(name), name


def test_a_failing_lookup_never_blocks_or_lets_through_by_itself():
    def boom(cmd, fr):
        raise OSError("no accessibility")

    gate = SafetyGate(FakeDecider({"risk": 0, "commits": 0}))
    gate.label_at = boom
    assert run(gate.assess(parse_line("click 300 200"), frame())).action == "allow"


def test_model_reading_the_button_overrules_a_low_risk_score():
    # No name from the PC (a button drawn on a canvas): the second line is the model reading
    # what is inside the red ring. Its "yes" wins over a risk score of 0.
    d = FakeDecider({"risk": 0, "commits": 0.9})
    v = run(SafetyGate(d).assess(parse_line("click 300 200"), frame()))
    assert v.action == "confirm" and "committing button" in v.backend
    assert d.calls[0]["questions"] == ["risk", "commits"]
    # Typing and keys are not read this way.
    d2 = FakeDecider({"risk": 0, "commits": 0.9})
    run(SafetyGate(d2).assess(parse_line("press tab"), frame()))
    assert all("commits" not in c["questions"] for c in d2.calls)


def test_close_look_marks_where_the_click_lands():
    cmd = parse_line("click 640 360")
    look = close_look(cmd, frame())
    assert "red ring" in look.label
    img = Image.open(io.BytesIO(look.jpeg)).convert("RGB")
    cx, cy = img.width // 2, img.height // 2
    r, g, b = img.getpixel((cx + 13, cy))          # on the ring
    assert r > 180 and g < 110 and b < 120
    r, g, b = img.getpixel((cx, cy))               # the target itself stays visible
    assert min(r, g, b) > 200


def test_planner_and_done_check_are_told_what_was_really_pressed():
    from freefall.act.executor import Executor
    from freefall.act.quartz import DryRunBackend
    from freefall.brain.loop import Brain, BrainConfig
    from freefall.capture.ring import FrameRing
    from freefall.clock import SessionClock
    from freefall.providers.fake import FakeProvider
    from freefall.safety.killswitch import KillSwitch

    clock, ring, ks = SessionClock(), FrameRing(), KillSwitch()
    fr = frame()
    ring.push(Frame(fr.jpeg, fr.width, fr.height, clock.now()))
    provider = FakeProvider(script=["click 300 200 left\n", 'done "sent"\n'], chunk=5)
    decider = FakeDecider({"risk": 0, "commits": 0, "step_done": 0.9})
    gate = SafetyGate(decider, live=True, confirm=yes)
    gate.label_at = lambda cmd, f: "Send"
    brain = Brain(
        provider=provider, decider=decider, ring=ring, executor=Executor(DryRunBackend(), clock, ks),
        gate=gate, clock=clock, killswitch=ks, config=BrainConfig(max_turns=2), printer=lambda m: None,
    )
    asyncio.run(brain.run("send the mail"))
    ctx2 = provider.calls[1]["messages"][1].content
    assert '"Send" has now been pressed' in ctx2 and "Do not press it again" in ctx2
    assert brain._committed == ["Send"] and '"Send"' in brain._committed_note()
    done_calls = [c for c in decider.calls if "really pressed" in c["text"]]
    assert done_calls, [c["questions"] for c in decider.calls]
