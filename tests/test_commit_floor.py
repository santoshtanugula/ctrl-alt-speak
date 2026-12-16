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


def test_a_button_with_no_name_that_reads_as_committing_is_counted_by_where_it_is():
    import asyncio

    from freefall.commands import parse_line
    from freefall.safety.gate import READS_AS_COMMIT, SafetyGate

    gate = SafetyGate(None, live=True)

    async def risk(cmd, frame, context):
        return 1.0, 5.0, "test" + READS_AS_COMMIT

    async def yes(cmd, verdict):
        return True

    gate.risk, gate.confirm = risk, yes
    first = asyncio.run(gate.check(parse_line("click 698 630", width=1280, height=720)))
    assert first.action == "allow" and first.label == "the button at (698,630)" and first.question == ""
    again = asyncio.run(gate.assess(parse_line("click 703 628", width=1280, height=720)))
    assert again.action == "confirm" and again.question == "Press that button again? It was already pressed 1x in this task."
    other = asyncio.run(gate.assess(parse_line("click 300 200", width=1280, height=720)))
    assert other.question == ""                                   # a different button is a first press


def test_the_scripted_user_says_no_to_pressing_send_again_past_what_the_task_wants():
    from freefall.showcase import Hard, wants

    one = Hard("x", "x", "x", [], lambda s: (True, ""), answer=True)
    two = Hard("y", "y", "y", [], lambda s: (True, ""), answer=True, presses=2)
    q1 = "Press that button again? It was already pressed 1x in this task."
    assert wants(one, "Send this mail?") and not wants(one, q1)
    assert wants(two, q1) and not wants(two, q1.replace("1x", "2x"))
    assert not wants(Hard("z", "z", "z", [], lambda s: (True, ""), answer=False), "Send this mail?")


def _jpeg(colour, size=(400, 300)):
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", size, colour).save(buf, "JPEG")
    return buf.getvalue()


def test_a_click_planned_on_an_old_picture_is_judged_again_when_the_screen_under_it_changed():
    import asyncio
    from types import SimpleNamespace

    from freefall.brain.loop import Brain, region_changed
    from freefall.commands import parse_line
    from freefall.safety.gate import Verdict
    from freefall.types import Frame

    old = Frame(jpeg=_jpeg("#ffffff"), width=400, height=300, t=1.0)
    new = Frame(jpeg=_jpeg("#2050ff"), width=400, height=300, t=2.5)
    assert region_changed(old, new, 200, 150) and not region_changed(old, old, 200, 150)

    class Ring:
        async def wait_for(self, predicate, timeout, poll=0.015):
            return new if predicate(new) else None

    seen = []

    class Gate:
        async def assess(self, cmd, frame, context):
            seen.append(frame)
            return Verdict("confirm", "risk 1.00: a button that commits", 1.0)

    def me(last):
        return SimpleNamespace(_last_dispatch_t=last, cfg=SimpleNamespace(dry_run=False), ring=Ring(), gate=Gate(),
                               task="send it", confirmed=[])

    cmd = parse_line("click 200 150", width=400, height=300)
    allow = Verdict("allow", "", 0.0)
    timing = SimpleNamespace(extra={})
    got = asyncio.run(Brain._recheck_stale(me(2.0), cmd, old, allow, timing))
    assert got.action == "confirm" and seen == [new] and timing.extra["rechecked"] == "confirm"
    seen.clear()                                    # nothing was pressed since the picture: no second look
    assert asyncio.run(Brain._recheck_stale(me(0.5), cmd, old, allow, timing)) is allow and seen == []
