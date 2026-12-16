"""A button that ended the last turn is not pressed again blindly.

A real run clicked Calendar's Add twice: the new event was below the visible rows,
the next picture looked the same, and the event was added twice."""
import asyncio

from test_brain import make


def live(script, react=True, **cfg):
    """react: every click makes the screen change (a fresh, different picture), as a working button does."""
    brain, provider, backend, _ = make(script, dry_run=False, early_done_threshold=None, verify_done=False,
                                       replan_check=False, app_response_timeout_s=0.05, **cfg)
    if react:
        from freefall.types import Frame

        real = brain.executor.execute
        n = [0]

        async def execute(cmd, frame):
            res = await real(cmd, frame)
            if cmd.verb in ("click", "double"):
                n[0] += 1
                old = brain.ring.newest()
                f = Frame(b"\xff\xd8jpeg" + bytes([n[0]]), old.width, old.height, brain.clock.now() + 0.001,
                          display=old.display)
                f.changed = True
                brain.ring.push(f)
            return res

        brain.executor.execute = execute
    return brain, backend


def clicks(backend):
    return [(e.x, e.y) for e in backend.posted if e.kind == "mouse_down"]


def test_second_press_of_the_same_button_waits_once():
    brain, backend = live(["click 600 400\n", "click 602 401\n", "click 600 400\n", 'done "ok"\n'], max_turns=4)
    asyncio.run(brain.run("add the meeting"))
    assert len(clicks(backend)) == 2          # turn 2 held back, turn 3 (sent again) went out


def test_typing_in_between_is_a_new_entry():
    brain, backend = live(['click 600 400\n', 'type "x"\nclick 600 400\ndone "ok"\n'], max_turns=2)
    asyncio.run(brain.run("add two rows"))
    assert len(clicks(backend)) == 2


def test_a_named_button_like_next_is_never_held():
    brain, backend = live(["click 600 400\n", "click 600 400\n", 'done "ok"\n'], max_turns=3)
    brain.gate.label_at = lambda cmd, frame: "Next page"
    asyncio.run(brain.run("go two pages on"))
    assert len(clicks(backend)) == 2


def test_add_button_is_held():
    brain, backend = live(["click 600 400\n", "click 600 400\n"], max_turns=2)
    brain.gate.label_at = lambda cmd, frame: "Add"
    asyncio.run(brain.run("add the meeting"))
    assert len(clicks(backend)) == 1


def test_a_click_earlier_in_the_turn_is_not_compared():
    brain, backend = live(["click 600 400\nclick 100 100\n", "click 600 400\n", 'done "ok"\n'], max_turns=3)
    asyncio.run(brain.run("t"))
    assert len(clicks(backend)) == 3          # 600,400 was not the last input of turn 1


def test_first_press_that_did_nothing_may_be_retried():
    brain, backend = live(["click 600 400\n", "click 600 400\n", 'done "ok"\n'], react=False, max_turns=3)
    brain.gate.label_at = lambda cmd, frame: "Add"
    asyncio.run(brain.run("add the meeting"))
    assert len(clicks(backend)) == 2


def test_clicks_that_work_get_no_nudge():
    brain, backend = live(["click 10 10\n", "click 200 10\n", "click 400 10\n", "click 600 10\n"], max_turns=4)
    seen = []
    orig = brain._rotate_clicks

    def spy(hints_out):
        orig(hints_out)
        seen.extend(hints_out)

    brain._rotate_clicks = spy
    asyncio.run(brain.run("t"))
    assert not any("changed nothing" in h for h in seen)


def test_clicking_only_for_three_turns_gets_a_nudge():
    brain, backend = live(["click 10 10\n", "click 200 10\n", "click 400 10\n", "click 600 10\n"], react=False,
                          max_turns=4)
    seen = []
    orig = brain._rotate_clicks

    def spy(hints_out):
        orig(hints_out)
        seen.extend(hints_out)

    brain._rotate_clicks = spy
    asyncio.run(brain.run("t"))
    assert any("changed nothing on screen for 3 turns" in h for h in seen)


def test_dry_run_holds_nothing():
    brain, provider, backend, _ = make(["click 600 400\n", "click 600 400\n", 'done "ok"\n'], max_turns=3)
    asyncio.run(brain.run("t"))
    assert not any("pressed that same button" in f for f in brain.feedback)
