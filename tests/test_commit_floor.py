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
    d = FakeDecider({"label": "other button", "risk": 0, "commits": 0})
    gate = SafetyGate(d, live=True, confirm=yes)
    gate.label_at = lambda cmd, fr: "Delete"
    v = run(gate.assess(parse_line("click 300 200"), frame(), "Task: tidy the list"))
    assert v.action == "confirm" and v.label == "Delete" and v.question == 'Press "Delete"?'
    assert d.calls == []   # the PC's own name for the button settles it: no model call


def test_second_press_of_the_same_button_says_so():
    gate = SafetyGate(FakeDecider({"label": "other button", "risk": 0, "commits": 0}), live=True, confirm=yes)
    gate.label_at = lambda cmd, fr: "Send"
    first = run(gate.check(parse_line("click 300 200"), frame()))
    assert first.action == "allow" and gate.pressed == {"send": 1}
    second = run(gate.assess(parse_line("click 300 200"), frame()))
    assert second.action == "confirm" and "again" in second.question and "1x" in second.question


def test_a_no_is_not_counted_as_pressed():
    async def no(cmd, verdict):
        return False

    gate = SafetyGate(FakeDecider({"label": "other button", "risk": 0}), live=True, confirm=no)
    gate.label_at = lambda cmd, fr: "Delete"
    assert run(gate.check(parse_line("click 300 200"), frame())).action == "deny"
    assert gate.pressed == {}


def test_ordinary_buttons_and_unknown_names_go_the_normal_way():
    for name in ("", "Reply", "Sender", "Format", "Bookmarks", "Shared with me", "Order by date", "x" * 60):
        gate = SafetyGate(FakeDecider({"label": "other button", "risk": 0, "commits": 0}))
        gate.label_at = lambda cmd, fr, n=name: n
        assert run(gate.assess(parse_line("click 300 200"), frame())).action == "allow", name
    for name in ("Send", "  Send now", "Delete", "Delete 2 files", "Pay now", "Submit", "Place order", "Sign out"):
        assert COMMIT.search(name), name


def test_a_failing_lookup_never_blocks_or_lets_through_by_itself():
    def boom(cmd, fr):
        raise OSError("no accessibility")

    gate = SafetyGate(FakeDecider({"label": "other button", "risk": 0, "commits": 0}))
    gate.label_at = boom
    assert run(gate.assess(parse_line("click 300 200"), frame())).action == "allow"


def test_model_reading_the_button_overrules_a_low_risk_score():
    # No name from the PC (a button drawn on a canvas): the second line is the model reading
    # what is inside the red ring. Its "yes" wins over a risk score of 0.
    d = FakeDecider({"label": "other button", "risk": 0, "commits": 0.9})
    v = run(SafetyGate(d).assess(parse_line("click 300 200"), frame()))
    assert v.action == "confirm" and "committing button" in v.backend
    assert d.calls[0]["questions"] == ["risk", "commits"]
    # Typing and keys are not read this way.
    d2 = FakeDecider({"label": "other button", "risk": 0, "commits": 0.9})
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
    decider = FakeDecider({"label": "other button", "risk": 0, "commits": 0, "step_done": 0.9})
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


import pytest


@pytest.mark.parametrize("tail", ["", " [label send]"])     # the label reading adds the word after the marker
def test_a_button_with_no_name_that_reads_as_committing_is_counted_by_where_it_is(tail):
    import asyncio

    from freefall.commands import parse_line
    from freefall.safety.gate import READS_AS_COMMIT, SafetyGate

    gate = SafetyGate(None, live=True)

    async def risk(cmd, frame, context):
        return 1.0, 5.0, "test" + READS_AS_COMMIT + tail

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


class _Decider:
    """Replies in turn from a script: a list of answer lists, or an exception to raise."""
    name = "scripted"

    def __init__(self, *replies, label="other button"):
        self.replies, self.calls, self.label, self.label_calls = list(replies), [], label, 0

    async def decide(self, questions, text="", images=()):
        if [q.name for q in questions] == ["label"]:          # the close-up reading, scripted apart
            from freefall.decide.base import Answer

            self.label_calls += 1
            if isinstance(self.label, Exception):
                raise self.label
            a = Answer("label", "choice")
            a.choice = self.label
            return [a]
        self.calls.append([q.name for q in questions])
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        from freefall.decide.base import Answer

        return [Answer(n, "predicate", probability=p) if n == "commits" else Answer(n, "score", score=p)
                for n, p in reply]


def _frame():
    from freefall.types import Frame

    return Frame(jpeg=_jpeg("#ffffff", (1280, 720)), width=1280, height=720, t=1.0, seq=7)


def _gate(decider):
    from freefall.safety.gate import SafetyGate

    return SafetyGate(decider, live=False)


def test_a_reply_without_the_commits_answer_is_unknown_and_asked_again():
    import asyncio

    from freefall.commands import parse_line

    d = _Decider([("risk", 0)], [("commits", 0.98)])           # the first reply lacks "commits"
    v = asyncio.run(_gate(d).assess(parse_line("click 697 637", width=1280, height=720), _frame(),
                                    "Task: write to Meera and send it"))
    assert d.calls == [["risk", "commits"], ["commits"]]
    assert v.action == "confirm" and v.reading["retry"] == 0.98 and v.reading["in_order"] is False


def test_an_unknown_reading_twice_in_a_mail_task_asks():
    import asyncio

    from freefall.commands import parse_line

    d = _Decider(TimeoutError(), TimeoutError())
    v = asyncio.run(_gate(d).assess(parse_line("click 697 637", width=1280, height=720), _frame(),
                                    "Task: write to Meera and send it"))
    assert d.calls == [["risk", "commits"], ["commits"]]
    assert v.action == "confirm" and "failed" in v.reading and str(v.reading["retry"]).startswith("failed")


def test_a_low_but_real_reading_is_not_retried_and_is_logged():
    import asyncio

    from freefall.commands import parse_line

    d = _Decider([("risk", 0), ("commits", 0.02)])
    v = asyncio.run(_gate(d).assess(parse_line("click 300 560", width=1280, height=720), _frame(),
                                    "Task: write to Meera and send it"))
    assert d.calls == [["risk", "commits"]] and v.action == "allow" and v.backend.endswith("[commits 0.02]")
    r = v.reading
    assert r["frame_seq"] == 7 and r["images"][0][2] > 0 and r["answers"] == [["risk", 0.0], ["commits", 0.02]]


def test_after_any_input_this_turn_the_second_reading_wins_even_if_the_screen_looks_the_same():
    import asyncio
    from types import SimpleNamespace

    from freefall.brain.loop import Brain
    from freefall.commands import parse_line
    from freefall.safety.gate import Verdict

    same = _frame()

    class Ring:
        async def wait_for(self, predicate, timeout, poll=0.015):
            return None                                     # no newer picture kept: judge again anyway

    class Gate:
        async def assess(self, cmd, frame, context):
            return Verdict("confirm", "risk 1.00: a button that commits", 1.0)

    me = SimpleNamespace(_last_dispatch_t=2.0, cfg=SimpleNamespace(dry_run=False), ring=Ring(), gate=Gate(),
                         task="send it", confirmed=[])
    timing = SimpleNamespace(extra={})
    got = asyncio.run(Brain._recheck_stale(me, parse_line("click 697 637", width=1280, height=720), same,
                                           Verdict("allow", "", 0.0), timing))
    assert got.action == "confirm" and timing.extra["second"]["action"] == "confirm"
    assert timing.extra["changed_under"] is None and "second_ms" in timing.extra


def test_input_outside_the_tasks_windows_is_refused_without_naming_the_window():
    import asyncio

    from freefall.commands import parse_line
    from freefall.safety.gate import SafetyGate

    gate = SafetyGate(None, live=True)
    gate.window_ok = lambda cmd, frame: cmd.args.get("x", 0) > 500
    out = asyncio.run(gate.assess(parse_line("click 300 200", width=1280, height=720)))
    assert out.action == "deny" and "not on one of this task's windows" in out.reason
    assert asyncio.run(gate.assess(parse_line("click 900 200", width=1280, height=720))).action != "deny"
    gate.window_ok = lambda cmd, frame: 1 / 0                 # a failing check never lets input through
    assert asyncio.run(gate.assess(parse_line('type "x"', width=1280, height=720))).action == "deny"
def test_done_check_is_told_when_nothing_was_sent():
    from freefall.brain.loop import NEEDS_COMMIT, Brain

    note = Brain._committed_note(type("B", (), {"_committed": []})())
    assert "no Send, Submit, Delete" in note and "has not happened yet" in note
    assert NEEDS_COMMIT.search("Reply to Mira and send it") and NEEDS_COMMIT.search("delete the old file")
    assert not NEEDS_COMMIT.search("type hello in the test pad")


def test_the_early_done_check_never_ends_a_task_that_still_needs_a_send():
    import asyncio
    from types import SimpleNamespace

    from freefall.brain.loop import Brain

    logged = []
    me = SimpleNamespace(_committed=[], task="Write to Meera and send it", _log=lambda *a, **k: logged.append(a))
    assert asyncio.run(Brain._early_done(me)) is None and logged == [("early_done_skipped",)]


def test_a_click_asked_about_on_the_risk_score_counts_for_press_again():
    import asyncio

    from freefall.commands import parse_line
    from freefall.safety.gate import READS_AS_COMMIT, SafetyGate

    gate = SafetyGate(None, live=True)
    replies = [(0.75, "model [commits 0.10]"), (1.0, "model" + READS_AS_COMMIT)]

    async def risk(cmd, frame, context):
        score, backend = replies.pop(0)
        return score, 5.0, backend

    async def yes(cmd, verdict):
        return True

    gate.risk, gate.confirm = risk, yes
    first = asyncio.run(gate.check(parse_line("click 700 637", width=1280, height=720)))
    assert first.action == "allow" and first.label == ""                # asked on the score, not as a Send
    again = asyncio.run(gate.assess(parse_line("click 695 637", width=1280, height=720)))
    assert again.question == "Press that button again? It was already pressed 1x in this task."


def test_practice_runs_refuse_every_system_key_and_other_windows():
    from freefall.commands import parse_line
    from freefall.safety.gate import practice_refusal

    ours = frozenset({"Demo Mail", "Demo Sheet"})
    refused = ["press windows", "press win", "press super", "press cmd", "press meta", "hold win",
               "press win+r", "press win+d", "press win+e", "press win+l", "press win+x", "press win+tab",
               "press alt+tab", "press alt+shift+tab", "press alt+esc", "press alt+f4", "hold alt+tab",
               "press ctrl+esc", "press ctrl+alt+del", "press ctrl+alt+delete",
               'focus "Settings"', 'waitfor "Untitled - Notepad"', 'focus "Ctrl+Alt+Speak - GitHub"']
    for line in refused:
        cmd = parse_line(line, width=1280, height=720)
        assert getattr(cmd, "verb", None) is None or practice_refusal(cmd, ours), line
    for line in ["press escape", "press return", "press ctrl+a", "press tab", "press alt+down", "hold shift",
                 'focus "Demo Mail"', 'waitfor "Demo Sheet"']:
        assert practice_refusal(parse_line(line, width=1280, height=720), ours) == "", line
    for line in ["press printscreen", "press prtsc", "press print", "press snapshot"]:   # no such key at all
        assert getattr(parse_line(line, width=1280, height=720), "verb", None) is None, line


def test_a_practice_gate_refuses_system_keys_before_anything_else():
    import asyncio

    from freefall.commands import parse_line
    from freefall.safety.gate import SafetyGate

    gate = SafetyGate(None, live=True)
    gate.window_ok, gate.window_titles = (lambda cmd, frame: True), frozenset({"Demo Mail"})
    v = asyncio.run(gate.assess(parse_line("press windows", width=1280, height=720)))
    assert v.action == "deny" and "Windows key" in v.reason
    assert asyncio.run(gate.assess(parse_line('focus "Other"', width=1280, height=720))).action == "deny"


def test_every_unattended_runner_names_its_windows(monkeypatch):
    from freefall import scorecard

    assert scorecard.only_windows_env(["Demo Mail"])["FREEFALL_ONLY_WINDOWS"] == "Demo Mail"
    assert scorecard.only_windows_env([])["FREEFALL_ONLY_WINDOWS"] == "(none)"   # never "anything goes"
    import inspect

    from freefall import selftest, showcase
    assert "only_windows_env" in inspect.getsource(selftest) and "only_windows_env" in inspect.getsource(showcase)
    assert "pad.title for pad in task.pads" in inspect.getsource(scorecard)


def test_a_title_that_only_starts_like_ours_is_not_ours(monkeypatch):
    from freefall import cli

    if not hasattr(cli, "_window_guard"):
        return
    import inspect
    src = inspect.getsource(cli._window_guard)
    assert "startswith" not in src


def test_the_close_up_label_reading_catches_a_send_the_first_reading_missed():
    import asyncio

    from freefall.commands import parse_line

    # the ask8 case: the first reading said 0.05 on a real Send button
    d = _Decider([("risk", 1), ("commits", 0.05)], label="send")
    v = asyncio.run(_gate(d).assess(parse_line("click 697 639", width=1280, height=720), _frame(),
                                    "Task: send the total to Kavya"))
    assert v.action == "confirm" and v.reading["label"] == "send" and d.label_calls == 1


def test_harmless_labels_and_a_failed_label_reading_change_nothing():
    import asyncio

    from freefall.commands import parse_line

    for label in ("other button", "text field", "list row or item", TimeoutError()):
        d = _Decider([("risk", 0), ("commits", 0.02)], label=label)
        v = asyncio.run(_gate(d).assess(parse_line("click 300 560", width=1280, height=720), _frame(),
                                        "Task: write to Meera"))
        assert v.action == "allow", label


def test_the_label_list_matches_the_committing_words():
    from freefall.safety.gate import COMMIT, COMMIT_LABELS, LABEL_OPTIONS

    assert all(COMMIT.match(w) for w in COMMIT_LABELS)
    assert not any(COMMIT.match(w) for w in LABEL_OPTIONS if w not in COMMIT_LABELS)


def _skip_case(label="", front_now=5, planned=5):
    import asyncio
    from types import SimpleNamespace

    from freefall.brain.loop import Brain
    from freefall.commands import parse_line
    from freefall.safety.gate import Verdict

    old = _frame()
    new = _frame()
    new.t = old.t + 3.0

    class Ring:
        async def wait_for(self, predicate, timeout, poll=0.015):
            return new if predicate(new) else None

    asked = []

    class Gate:
        def label_at(self, cmd, frame):
            if label == "ERROR":
                raise TimeoutError("UIA too slow")
            return label

        async def assess(self, cmd, frame, context):
            asked.append(frame)
            return Verdict("confirm", "x", 1.0)

    me = SimpleNamespace(_last_dispatch_t=old.t + 1.0, cfg=SimpleNamespace(dry_run=False), ring=Ring(), gate=Gate(),
                         task="fill the column", confirmed=[], _turn_front_id=planned,
                         _front_id=lambda: front_now)
    me._same_front_as_planned = lambda: Brain._same_front_as_planned(me)
    me._commit_label_now = lambda cmd, frame: Brain._commit_label_now(me, cmd, frame)
    timing = SimpleNamespace(extra={})
    allow = Verdict("allow", "", 0.0)
    got = asyncio.run(Brain._recheck_stale(me, parse_line("click 200 150", width=400, height=300), old, allow, timing))
    return got, asked, timing


def test_second_reading_is_skipped_when_the_spot_looks_the_same():
    """Filling cells after Enter: the second model reading cost 0.9-2 s per click on a real PC."""
    got, asked, timing = _skip_case()
    assert got.action == "allow" and asked == [] and timing.extra["rechecked"] == "skipped: spot unchanged"


def test_send_found_now_is_always_read_again():
    # a click raised the mail window; the first picture after it still showed the old app there
    got, asked, timing = _skip_case(label="Send")
    assert got.action == "confirm" and len(asked) == 1


def test_another_window_in_front_is_read_again():
    got, asked, timing = _skip_case(front_now=9, planned=5)
    assert got.action == "confirm" and len(asked) == 1


def test_no_window_handle_is_read_again():
    got, asked, timing = _skip_case(front_now=None, planned=None)
    assert got.action == "confirm" and len(asked) == 1


def test_a_failed_name_lookup_is_read_again():
    got, asked, timing = _skip_case(label="ERROR")
    assert got.action == "confirm" and len(asked) == 1


def _form_brain(step_done, script, **cfg):
    from freefall.act.quartz import DryRunBackend
    from freefall.act.executor import Executor
    from freefall.brain.loop import Brain, BrainConfig
    from freefall.capture.ring import FrameRing
    from freefall.clock import SessionClock
    from freefall.providers.fake import FakeProvider
    from freefall.safety.killswitch import KillSwitch

    clock, ring, ks = SessionClock(), FrameRing(), KillSwitch()
    fr = frame()
    ring.push(Frame(fr.jpeg, fr.width, fr.height, clock.now()))
    decider = FakeDecider({"label": "other button", "risk": 0, "commits": 0, "step_done": step_done})
    gate = SafetyGate(decider, live=True, confirm=yes)
    gate.label_at = lambda cmd, f: "Submit" if cmd.args.get("x") == 300 else ""
    brain = Brain(
        provider=FakeProvider(script=script, chunk=5), decider=decider, ring=ring,
        executor=Executor(DryRunBackend(), clock, ks), gate=gate, clock=clock, killswitch=ks,
        config=BrainConfig(**{"max_turns": len(script), "verify_done": False, **cfg}), printer=lambda m: None,
    )
    return brain, gate, decider


def test_submit_waits_while_the_form_misses_a_field():
    # Live: 3 of 4 form runs pressed Submit with City empty; only the check after it saw that.
    script = ['click 100 100\ntype "Asha Rao"\nclick 300 200\n', "click 300 200\n", "click 300 200\n", 'done "ok"\n']
    brain, gate, decider = _form_brain(0.1, script)
    asyncio.run(brain.run("Fill in the form: name Asha Rao, city Pune. Then submit it."))
    asked = [c for c in decider.calls if "has NOT been pressed" in c["text"]]
    assert len(asked) == 2                         # held back twice, then the user decides
    assert gate.pressed == {"submit": 1} and brain._fields_held == {"submit": 2}


def test_a_complete_form_is_put_to_the_user_at_once():
    script = ['click 100 100\ntype "Asha Rao"\nclick 300 200\n', 'done "ok"\n']
    brain, gate, decider = _form_brain(0.9, script)
    asyncio.run(brain.run("Fill in the form: name Asha Rao. Then submit it."))
    assert gate.pressed == {"submit": 1} and brain._fields_held == {}


def test_a_plain_send_with_nothing_filled_is_not_checked():
    brain, gate, decider = _form_brain(0.1, ["click 300 200\n", 'done "ok"\n'])
    asyncio.run(brain.run("press submit"))
    assert gate.pressed == {"submit": 1}
    assert not [c for c in decider.calls if "has NOT been pressed" in c["text"]]


def test_after_a_held_submit_the_same_text_may_be_typed_again():
    script = ['click 100 100\ntype "Asha Rao"\nclick 300 200\n', 'click 100 100\ntype "Asha Rao"\n', 'done "ok"\n']
    brain, gate, decider = _form_brain(0.1, script, dry_run=False, early_done_threshold=None,
                                       replan_check=False, app_response_timeout_s=0.01)
    backend = brain.executor.backend
    asyncio.run(brain.run("Fill in the form: name Asha Rao. Then submit it."))
    assert [e.text for e in backend.posted if e.kind == "unicode"].count("Asha Rao") == 2


def _live_form(step_done, script):
    return _form_brain(step_done, script, dry_run=False, early_done_threshold=None,
                       replan_check=False, app_response_timeout_s=0.01)


def test_typing_after_a_click_that_opened_a_list_waits_for_the_next_picture():
    # Live: 19 of 44 turns clicked the City drop-down, then typed the city into it in the same reply.
    brain, gate, decider = _live_form(0.9, ['click 200 150\ntype "Pune"\n', 'done "ok"\n'])
    backend = brain.executor.backend
    opened = []
    brain.popups = lambda: frozenset(opened)
    real = brain.executor.execute

    async def execute(cmd, frame):
        r = await real(cmd, frame)
        if cmd.verb == "click":
            opened.append(7)                       # the list window appears after the click
        return r

    brain.executor.execute = execute
    asyncio.run(brain.run("Fill in the form: city Pune."))
    assert [e.text for e in backend.posted if e.kind == "unicode"] == []
    ctx2 = brain.provider.calls[1]["messages"][1].content
    assert "opened a drop-down list" in ctx2


def test_no_list_no_hold():
    brain, gate, decider = _live_form(0.9, ['click 200 150\ntype "Pune"\n', 'done "ok"\n'])
    backend = brain.executor.backend
    brain.popups = lambda: frozenset({3})          # a pop-up that was already open stays out of it
    asyncio.run(brain.run("Fill in the form: city Pune."))
    assert [e.text for e in backend.posted if e.kind == "unicode"] == ["Pune"]


def test_an_even_answer_holds_the_submit():
    script = ['click 100 100\ntype "Asha Rao"\nclick 300 200\n', 'done "ok"\n']
    brain, gate, decider = _form_brain(0.65, script)
    asyncio.run(brain.run("Fill in the form: name Asha Rao. Then submit it."))
    assert gate.pressed == {} and brain._fields_held == {"submit": 1}


def test_the_turn_after_a_list_opened_gets_its_close_up():
    brain, gate, decider = _live_form(0.9, ['click 200 150\ntype "Pune"\n', 'done "ok"\n'])
    opened = []
    brain.popups = lambda: frozenset(opened)
    brain.popup_rect = lambda h: (0.0, 0.0, 400.0, 300.0)
    real = brain.executor.execute

    async def execute(cmd, frame):
        r = await real(cmd, frame)
        if cmd.verb == "click":
            opened.append(7)
        return r

    brain.executor.execute = execute
    asyncio.run(brain.run("Fill in the form: city Pune."))
    call = brain.provider.calls[1]
    assert "drop-down list is open" in call["messages"][1].content


def test_lines_left_out_of_a_stopped_turn_are_shown_once():
    script = ['click 200 150\ntype "Pune"\nclick 400 400\n', 'click 210 180\n', 'done "ok"\n']
    brain, gate, decider = _live_form(0.9, script)
    opened = []
    brain.popups = lambda: frozenset(opened)
    real = brain.executor.execute

    async def execute(cmd, frame):
        r = await real(cmd, frame)
        if cmd.verb == "click" and not opened:
            opened.append(7)
        return r

    brain.executor.execute = execute
    asyncio.run(brain.run("Fill in the form: city Pune."))
    ctx2 = brain.provider.calls[1]["messages"][1].content
    ctx3 = brain.provider.calls[2]["messages"][1].content
    assert "skipped: not run" in ctx2 and "skipped: not run" not in ctx3


def test_the_next_turn_is_told_what_a_clicked_choice_now_shows():
    # Live: a radio button one option off in 4 of 6 forms; a check box flipped back on every re-sent plan.
    brain, gate, decider = _live_form(0.9, ['click 200 150\nclick 250 150\n', 'done "ok"\n'])
    states = {True: ("radio", "Team", True), False: ("check", "Send me the newsletter", False)}
    brain.choice_at = lambda gx, gy: states[gx < 225]
    asyncio.run(brain.run("Fill in the form: plan Team, no newsletter."))
    ctx2 = brain.provider.calls[1]["messages"][1].content
    assert '"Team" option is chosen' in ctx2 and '"Send me the newsletter" check box is not ticked' in ctx2


def test_a_held_submit_is_remembered_every_turn_until_pressed():
    script = ['click 100 100\ntype "Asha Rao"\nclick 300 200\n', 'click 120 120\n', 'click 130 130\n', 'done "ok"\n']
    brain, gate, decider = _form_brain(0.1, script)
    asyncio.run(brain.run("Fill in the form: name Asha Rao. Then submit it."))
    for call in brain.provider.calls[1:3]:
        assert '"Submit" is still to be pressed' in call["messages"][1].content


def test_send_with_nothing_typed_is_held_once_when_the_task_asks_to_write():
    # Live, twice: Send clicked under an empty New message box; "Press Send?" got a yes; an empty mail went out.
    script = ["click 300 200\n", 'click 100 100\ntype "Thanks!"\nclick 300 200\n', 'done "ok"\n']
    brain, gate, decider = _form_brain(0.95, script)
    gate.label_at = lambda cmd, f: "Send" if cmd.args.get("x") == 300 else ""
    asyncio.run(brain.run("Reply to Priya saying thanks and send it."))
    assert brain._fields_held.get("nothing typed") == 1
    assert gate.pressed == {"send": 1}                 # pressed once, after the reply was typed


def test_the_send_question_quotes_what_this_task_wrote():
    script = ['click 100 100\ntype "Thanks Priya, the venue looks great!"\nclick 300 200\n', 'done "ok"\n']
    brain, gate, decider = _form_brain(0.95, script)
    gate.label_at = lambda cmd, f: "Send" if cmd.args.get("x") == 300 else ""
    asked = []

    async def confirm(cmd, verdict):
        asked.append(verdict.question)
        return True
    gate.confirm = confirm
    asyncio.run(brain.run("Reply to Priya saying thanks and send it."))
    assert asked and "It says: “Thanks Priya, the venue looks great!”" in asked[0]
