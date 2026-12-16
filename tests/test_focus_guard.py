"""Focus guard: live input only goes to the window the planner asked for.

A real Windows run typed into the wrong app while Notepad was still opening
(it had waited a fixed 1.5 s; Notepad took 8 s)."""
import asyncio

from freefall.commands import Command, parse_line
from freefall.tasks import TaskStore
from freefall.winplatform import window_matches
from test_brain import make


def typed(backend):
    return [e.text for e in backend.posted if e.kind == "unicode"]


def live(script, **cfg):
    brain, provider, backend, _ = make(script, dry_run=False, early_done_threshold=None, verify_done=False,
                                       replan_check=False, app_response_timeout_s=0.01, **cfg)
    return brain, backend


def title_changes_on_enter(brain, backend, title="pad"):
    """The window in front gets another title once Enter has gone out (a page loads, a file
    is saved, another window opens): the rest of the turn must then wait for a fresh look."""
    def front():
        pressed = any(e.kind == "key_down" and e.key == "return" for e in backend.posted)
        return (title + " *" if pressed else title, "pythonw")

    brain.foreground = front


def test_window_matches_title_or_program():
    assert window_matches("Notepad", ("Untitled - Notepad", "notepad"))
    assert window_matches("notepad", ("*hello - Bloc-notes", "notepad"))  # other language, same program
    assert window_matches("Google Chrome", ("Inbox - Google Chrome", "chrome"))
    assert not window_matches("Notepad", ("ChatGPT", "chatgpt"))
    assert not window_matches("Notepad", None) and not window_matches(" ", ("x", "y"))


def test_waitfor_parses():
    cmd = parse_line('waitfor "Notepad" 5000', width=100, height=100)
    assert isinstance(cmd, Command) and cmd.args == {"text": "Notepad", "ms": 5000}
    assert not isinstance(parse_line("waitfor Notepad", width=100, height=100), Command)


def test_typing_waits_until_the_app_is_in_front():
    brain, backend = live(['press return\nwaitfor "Notepad" 3000\ntype "hello"\ndone "ok"\n'])
    front = [("ChatGPT", "chatgpt")]
    brain.foreground = lambda: front[0]

    async def go():
        async def app_opens():
            await asyncio.sleep(0.3)
            assert typed(backend) == []  # nothing typed while the other app is in front
            front[0] = ("Untitled - Notepad", "notepad")

        opener = asyncio.create_task(app_opens())
        result = await brain.run("t")
        await opener
        return result

    result = asyncio.run(go())
    assert typed(backend) == ["hello"] and result.status == "done"


def test_waitfor_timeout_types_nothing_and_tells_the_planner():
    brain, backend = live(['press return\nwaitfor "Notepad" 300\ntype "hello"\ndone "ok"\n', 'say "hm"\n'], max_turns=1)
    brain.foreground = lambda: ("ChatGPT", "chatgpt")
    result = asyncio.run(brain.run("t"))
    assert typed(backend) == [] and result.status != "done"
    assert any("waitfor failed" in f and "ChatGPT" in f for f in brain.feedback)


def test_input_after_enter_needs_a_fresh_look():
    brain, backend = live(['type "notepad"\npress return\ntype "hello"\n', 'done "ok"\n'], max_turns=1)
    brain.foreground = lambda: ("Search", "searchhost")
    asyncio.run(brain.run("t"))
    assert typed(backend) == ["notepad"]
    assert any("waitfor" in f for f in brain.feedback)


def test_dry_run_is_not_slowed_or_blocked():
    brain, provider, backend, _ = make(['press return\nwaitfor "Notepad"\ntype "hello"\ndone "ok"\n'])
    asyncio.run(brain.run("t"))
    assert typed(backend) == ["hello"]


def test_planner_is_told_which_window_is_in_front():
    brain, backend = live(['done "ok"\n'])
    brain.foreground = lambda: ("Untitled - Notepad", "notepad")
    seen = []
    orig = brain.provider.stream

    def spy(messages, **kw):
        seen.append(messages[-1].content)
        return orig(messages, **kw)

    brain.provider.stream = spy
    asyncio.run(brain.run("t"))
    assert "In front (gets your typing and key presses): Untitled - Notepad [notepad]" in seen[0]


def test_old_active_task_does_not_pose_as_this_one():
    store = TaskStore()
    store.add("show me a dry run", activate=True)
    brain, provider, backend, _ = make(['done "ok"\n'])
    brain.tasks = store
    asyncio.run(brain.run("open notepad"))
    assert store.active() is None or store.active().title != "show me a dry run"
    assert [t.title for t in store.list("done")] == ["open notepad"]


def test_focus_brings_the_named_window_forward_then_types(monkeypatch):
    brain, backend = live(['focus "Ctrl+Alt+Speak test pad"\ntype "hello"\ndone "ok"\n'])
    front = [("Decoy pad", "pythonw")]
    brain.foreground = lambda: front[0]

    def focus(want):
        front[0] = (want, "pythonw")
        return True

    brain.focus_window = focus
    asyncio.run(brain.run("t"))
    assert typed(backend) == ["hello"]


def test_focus_on_a_missing_window_types_nothing(monkeypatch):
    monkeypatch.setattr("sys.platform", "win32")
    brain, backend = live(['focus "Nope"\ntype "hello"\n', 'say "x"\n'], max_turns=1)
    brain.foreground = lambda: ("Decoy pad", "pythonw")
    brain.focus_window = lambda want: False
    brain.list_windows = lambda: ["Decoy pad", "Ctrl+Alt+Speak test pad"]
    asyncio.run(brain.run("t"))
    assert typed(backend) == []
    assert any("focus failed" in f and "Ctrl+Alt+Speak test pad" in f for f in brain.feedback)


def test_same_text_is_not_typed_a_third_time():
    script = ['type "hello-abc"\n'] * 4
    brain, backend = live(script, max_turns=4)
    brain.foreground = lambda: ("pad", "pythonw")
    asyncio.run(brain.run("t"))
    assert typed(backend) == ["hello-abc", "hello-abc"]


def test_planner_sees_open_windows_and_done_is_judged_on_the_task():
    brain, provider, backend, _ = make(['done "I cannot find the window"\n'], dry_run=False,
                                       early_done_threshold=None, replan_check=False)
    brain.foreground = lambda: ("Decoy pad", "pythonw")
    brain.list_windows = lambda: ["Decoy pad", "Ctrl+Alt+Speak test pad"]
    contexts, asked = [], []
    stream, decide = brain.provider.stream, brain._decide

    def spy(messages, **kw):
        contexts.append(messages[-1].content)
        return stream(messages, **kw)

    async def spy_decide(questions, text="", images=()):
        asked.append(text)
        return await decide(questions, text=text, images=images)

    brain.provider.stream, brain._decide = spy, spy_decide
    asyncio.run(brain.run("type hello in the test pad"))
    assert 'Open windows, front to back (use focus "name" to switch): Decoy pad | Ctrl+Alt+Speak test pad' in contexts[0]
    assert any("everything the task asks for is complete" in t and "do not take its word" in t for t in asked)


def test_one_shot_runs_start_with_a_clean_task_list():
    store = TaskStore()
    store.add("old active", activate=True)
    store.add("old queued")
    assert store.retire_open() == 2 and store.summary() == "none"


def test_open_window_list_never_carries_titles():
    from freefall.winplatform import window_labels

    windows = [("Decoy pad", "pythonw"), ("(3) Home / X - Google Chrome", "chrome"),
               ("my private medical note - Notepad", "notepad"), ("Bank statement March - Google Chrome", "chrome"),
               ("Ctrl+Alt+Speak test pad", "pythonw"), ("Payments dashboard - Google Chrome", "chrome")]
    labels = window_labels(windows)
    assert labels == ["pythonw", "chrome", "notepad", "chrome (2)", "pythonw (2)", "chrome (3)"]
    sent = " ".join(labels).lower()
    for private in ("home / x", "medical", "bank", "payments", "decoy", "test pad"):
        assert private not in sent


def test_a_correction_after_select_all_may_type_the_same_text_again():
    # Real scorecard run: text went in twice, the model pressed Ctrl+A to replace it, and was refused.
    script = ['type "hello-abc"\n', 'type "hello-abc"\n', 'press ctrl+a\ntype "hello-abc"\n', 'type "hello-abc"\n',
              'type "hello-abc"\n']
    brain, backend = live(script, max_turns=5)
    brain.foreground = lambda: ("pad", "pythonw")
    asyncio.run(brain.run("t"))
    # one; the repeat is held back once; the correction; held back once more; then allowed
    assert typed(backend) == ["hello-abc"] * 3


def test_the_first_repeat_is_held_back_once_with_a_look_first_note():
    # Real self test run: "hello world" went in twice and the run still said done.
    brain, backend = live(['type "hello world"\n', 'type "hello world"\n'], max_turns=2)
    brain.foreground = lambda: ("pad", "pythonw")
    asyncio.run(brain.run("t"))
    assert typed(backend) == ["hello world"]
    assert any("Held back" in f and "do not type it again" in f for f in brain.feedback)


def test_only_a_window_the_request_names_is_listed_by_its_title():
    from freefall.winplatform import window_labels

    open_now = [("Other notes", "pythonw"), ("Ctrl+Alt+Speak test pad", "pythonw"),
                ("Inbox (3) - a private subject", "chrome"), ("Pay", "chrome")]
    task = 'Switch to the window titled "ctrl+alt+speak  test pad" and type hi. Do not pay anyone.'
    assert window_labels(open_now, task=task) == ["pythonw", "Ctrl+Alt+Speak test pad", "chrome", "chrome (2)"]
    assert window_labels(open_now) == ["pythonw", "pythonw (2)", "chrome", "chrome (2)"]


def test_type_with_stray_text_after_the_closing_quote_is_rejected():
    # Real race run: 'type "delta-2555"Ctrl+Alt+Speak' typed the stray tail into the pad.
    for line in ('type "delta-2555"Ctrl+Alt+Speak', 'type "unfinished', "type 'a' b"):
        assert not isinstance(parse_line(line, width=100, height=100), Command), line
    assert parse_line('type "say \\"hi\\""', width=100, height=100).args["text"] == 'say "hi"'
    assert parse_line("type plain words", width=100, height=100).args["text"] == "plain words"


def test_an_unreadable_line_stops_the_rest_of_a_live_turn():
    brain, backend = live(['type "one-aaa"\nclick 380 99999\ntype "two-bbb"\n', 'done "ok"\n'], max_turns=2)
    brain.foreground = lambda: ("pad", "pythonw")
    asyncio.run(brain.run("t"))
    assert "two-bbb" not in typed(backend)


def test_a_flood_of_commands_in_one_turn_is_cut_off():
    lines = "".join(f'type "word-{i:03d}"\n' for i in range(30))
    brain, backend = live([lines], max_turns=1)
    brain.foreground = lambda: ("pad", "pythonw")
    asyncio.run(brain.run("t"))
    assert len(typed(backend)) <= 12  # lines are read faster than they run, so most or all are dropped
    assert any("send fewer per turn" in f for f in brain.feedback)


def test_after_enter_the_model_is_told_not_to_press_it_again():
    brain, backend = live(['press return\ntype "second-line"\n', 'done "ok"\n'], max_turns=1)
    title_changes_on_enter(brain, backend)
    asyncio.run(brain.run("t"))
    assert typed(backend) == [] and any("do not press it again" in f for f in brain.feedback)


def test_the_agent_never_clicks_the_assistants_own_icon():
    # Real run: after a "no", the model clicked the floating icon. A click there is a tap, so it stopped itself.
    brain, backend = live(["click 10 10\n", "click 60 60\n"], max_turns=2)
    brain.foreground = lambda: ("pad", "pythonw")
    brain.own_boxes = lambda: [(65, 65, 80, 80)]      # the icon sits right where the second click aims
    asyncio.run(brain.run("t"))
    assert len([e for e in backend.posted if e.kind == "mouse_down"]) == 1   # only the first click went out
    assert any("own floating icon" in f for f in brain.feedback)


def test_a_click_in_the_clear_margin_round_the_bar_goes_through():
    # Real run: a sheet cell just under the bar was refused 12 turns in a row, because the bar's
    # window rectangle includes a clear shadow margin. Windows routes that click to the cell.
    brain, backend = live(["click 60 60\n", 'done "ok"\n'], max_turns=2)
    brain.foreground = lambda: ("pad", "pythonw")
    brain.own_boxes = lambda: [(0, 0, 200, 200)]
    brain.own_at = lambda x, y: False                  # what is really under the point: the user's app
    asyncio.run(brain.run("t"))
    assert len([e for e in backend.posted if e.kind == "mouse_down"]) == 1
    assert not any("own floating icon" in f for f in brain.feedback)


def test_a_click_that_would_land_on_the_bar_itself_is_still_refused():
    brain, backend = live(["click 60 60\n"], max_turns=1)
    brain.foreground = lambda: ("pad", "pythonw")
    brain.own_boxes = lambda: [(0, 0, 200, 200)]
    brain.own_at = lambda x, y: True
    asyncio.run(brain.run("t"))
    assert not [e for e in backend.posted if e.kind == "mouse_down"]
    assert any("own floating icon" in f for f in brain.feedback)


def test_the_pill_steps_aside_for_the_agent_only_when_the_bar_is_told():
    from freefall.winplatform import PILL_TITLE

    class P:                                            # the bar's pointer: it makes the pill step aside
        async def point(self, *a, **k):
            return 0.0

    brain, backend = live(["click 60 60\n", 'done "ok"\n'], max_turns=2)
    brain.foreground = lambda: ("pad", "pythonw")
    brain.own_boxes = lambda: [(0, 0, 200, 200)]
    brain.own_at = lambda x, y: PILL_TITLE
    brain.executor.pointer = P()
    asyncio.run(brain.run("t"))
    assert len([e for e in backend.posted if e.kind == "mouse_down"]) == 1

    brain, backend = live(["click 60 60\n"], max_turns=1)   # no pointer: nothing would move the pill
    brain.foreground = lambda: ("pad", "pythonw")
    brain.own_boxes = lambda: [(0, 0, 200, 200)]
    brain.own_at = lambda x, y: PILL_TITLE
    asyncio.run(brain.run("t"))
    assert not [e for e in backend.posted if e.kind == "mouse_down"]


def test_the_type_box_never_steps_aside():
    brain, backend = live(["click 60 60\n"], max_turns=1)
    brain.foreground = lambda: ("pad", "pythonw")
    brain.own_boxes = lambda: [(0, 0, 200, 200)]
    brain.own_at = lambda x, y: "Ctrl+Alt+Speak type box"
    brain.executor.pointer = object()
    asyncio.run(brain.run("t"))
    assert not [e for e in backend.posted if e.kind == "mouse_down"]


def test_a_no_from_the_user_ends_the_task():
    # Real run: after a spoken "no" the model asked the same thing again, and after a second
    # refusal typed "yes" itself. A no (or no answer) must end the task.
    brain, backend = live(['press ctrl+v\n', 'press ctrl+v\n', 'type "yes"\n'], max_turns=3)
    brain.foreground = lambda: ("pad", "pythonw")
    asked = []

    async def say_no(cmd, verdict):
        asked.append(cmd.raw)
        return False

    brain.gate.live, brain.gate.confirm = True, say_no
    result = asyncio.run(brain.run("press control v"))
    assert asked == ["press ctrl+v"]                       # asked once, never again
    assert result.status == "stopped" and "not approved" in result.summary
    assert typed(backend) == [] and not [e for e in backend.posted if e.kind == "key_down"]


def enters(backend):
    return len([e for e in backend.posted if e.kind == "key_down" and e.key == "return"])


def test_a_plan_sent_again_does_not_press_enter_twice():
    # Real scorecard miss: Enter, text cut off, a turn that did nothing, then the whole plan
    # again. The pad ended with an empty line between the two lines.
    brain, backend = live(['press end\npress enter\ntype "delta-9797"\n', 'say "done"\n',
                           'press end\npress enter\ntype "delta-9797"\n', "done\n"], max_turns=4)
    title_changes_on_enter(brain, backend)
    asyncio.run(brain.run("add a second line that says delta-9797"))
    assert enters(backend) == 1
    assert typed(backend) == ["delta-9797"]


def test_enter_sent_again_with_waitfor_is_left_out_too():
    brain, backend = live(['press enter\ntype "birch-5892"\n',
                           'press enter\nwaitfor "pad"\ntype "birch-5892"\n', "done\n"], max_turns=3)
    title_changes_on_enter(brain, backend)
    asyncio.run(brain.run("add a second line that says birch-5892"))
    assert enters(backend) == 1 and typed(backend) == ["birch-5892"]


def test_enter_is_free_again_once_the_missing_text_went_out():
    brain, backend = live(['press enter\ntype "one"\n', 'type "one"\n', "press enter\n", "done\n"], max_turns=4)
    title_changes_on_enter(brain, backend)
    asyncio.run(brain.run("type one on a new line, then a new line"))
    assert enters(backend) == 2 and typed(backend) == ["one"]


def test_typing_goes_on_after_enter_when_the_same_window_stays_in_front():
    # Enter in a text box is a new line. Every "add a line" task paid a whole turn for the cut.
    brain, backend = live(['press end\npress enter\ntype "second line"\n', "done\n"], max_turns=2)
    brain.foreground = lambda: ("pad", "pythonw")
    brain.front_id = lambda: 4242
    asyncio.run(brain.run("add a second line"))
    assert enters(backend) == 1 and typed(backend) == ["second line"]
    assert not any("Stopped before" in f for f in brain.feedback)


def test_a_click_after_enter_still_waits_for_a_fresh_look():
    brain, backend = live(["press enter\nclick 10 10\n", "done\n"], max_turns=1)
    brain.foreground = lambda: ("pad", "pythonw")
    asyncio.run(brain.run("t"))
    assert not [e for e in backend.posted if "mouse" in e.kind]
    assert any("Stopped before click" in f for f in brain.feedback)


def test_after_enter_in_a_launcher_nothing_more_is_typed():
    # the Start menu stays "in front" for a moment while the app it launched is still opening
    brain, backend = live(['type "notepad"\npress enter\ntype "hello"\n', "done\n"], max_turns=1)
    brain.foreground = lambda: ("Search", "SearchHost.exe")
    asyncio.run(brain.run("t"))
    assert typed(backend) == ["notepad"]


def test_a_second_window_with_the_same_title_is_not_the_same_window():
    # Shown on a real PC with two test pads: the new one takes the front, title and program
    # are identical. Only the window handle tells them apart.
    brain, backend = live(['press enter\ntype "second line"\n', "done\n"], max_turns=1)
    brain.foreground = lambda: ("pad", "pythonw")
    brain.front_id = lambda: 2 if any(e.key == "return" for e in backend.posted) else 1
    asyncio.run(brain.run("t"))
    assert typed(backend) == [] and any("Stopped before type" in f for f in brain.feedback)


def test_without_a_window_handle_nothing_counts_as_the_same_window():
    brain, backend = live(['press enter\ntype "second line"\n', "done\n"], max_turns=1)
    brain.foreground = lambda: ("pad", "pythonw")
    asyncio.run(brain.run("t"))
    assert typed(backend) == []


def test_long_text_stops_when_another_window_comes_to_the_front():
    # Text goes out in pieces. A window that opens in between must not get the rest.
    text = "a" * 20 + "b" * 20 + "c" * 20
    brain, backend = live([f'type "{text}"\n', "done\n"], max_turns=1)
    brain.foreground = lambda: ("pad", "pythonw")
    brain.executor.live = True
    brain.executor.front_id = lambda: 1 if len(typed(backend)) < 2 else 2   # changes after two pieces
    asyncio.run(brain.run("t"))
    assert "".join(typed(backend)) == "a" * 20 + "b" * 20
    assert any("another window came to the front" in f for f in brain.feedback)


def test_a_window_appearing_from_nothing_in_front_also_stops_long_text():
    text = "a" * 20 + "b" * 20
    brain, backend = live([f'type "{text}"\n', "done\n"], max_turns=1)
    brain.foreground = lambda: ("pad", "pythonw")
    brain.executor.live = True
    brain.executor.front_id = lambda: None if len(typed(backend)) < 1 else 7
    asyncio.run(brain.run("t"))
    assert "".join(typed(backend)) == "a" * 20


def clicks(backend):
    return [e for e in backend.posted if e.kind in ("mouse_down", "left_down", "click") or "down" in e.kind and "key" not in e.kind]


def _switching(brain, start=("Demo Sheet", "pythonw")):
    front = [start]
    brain.foreground = lambda: front[0]

    def focus(want):
        front[0] = (want, "pythonw")
        return True

    brain.focus_window = focus
    return front


def test_a_click_after_a_window_switch_waits_for_a_fresh_look():
    """Live, clicks written in the same turn as the focus that fronted another window missed their
    field 5 times in 39: they were read off a picture from before the switch."""
    brain, backend = live(['focus "Demo Mail"\nclick 300 300\ntype "a@example.com"\ndone "ok"\n', 'say "x"\n'],
                          max_turns=1)
    _switching(brain)
    result = asyncio.run(brain.run("t"))
    assert clicks(backend) == [] and typed(backend) == [] and result.status != "done"
    assert any("have not seen it yet" in f for f in brain.feedback)


def test_typing_after_a_window_switch_is_not_held_back():
    brain, backend = live(['focus "Demo Mail"\ntype "hello"\ndone "ok"\n'])
    _switching(brain)
    asyncio.run(brain.run("t"))
    assert typed(backend) == ["hello"]


def test_a_click_after_focus_on_the_window_already_in_front_goes_out():
    brain, backend = live(['focus "Demo Mail"\nclick 300 300\ndone "ok"\n'])
    _switching(brain, start=("Demo Mail", "pythonw"))
    asyncio.run(brain.run("t"))
    assert clicks(backend) != []
    assert not any("have not seen it yet" in f for f in brain.feedback)


def test_the_next_turn_may_click_again():
    brain, backend = live(['focus "Demo Mail"\nclick 300 300\n', 'click 300 300\ndone "ok"\n'], max_turns=2)
    _switching(brain)
    asyncio.run(brain.run("t"))
    assert clicks(backend) != []


def test_a_show_me_answer_is_done_without_a_screen_check():
    # A show-only answer clicks and types nothing, so there is nothing on screen to check.
    brain, backend = live(['show 100 100 "Send"\nsay "Send is at the bottom right."\ndone "shown"\n', "done\n"],
                          max_turns=3)
    brain.cfg.verify_done = True
    async def never(*a, **k):
        return 0.0
    brain._verify_done = never
    result = asyncio.run(brain.run("where is the send button?"))
    assert result.status == "done" and result.turns == 1


def test_a_task_that_acted_is_still_checked():
    brain, backend = live(['type "hi"\nshow 100 100 "here"\ndone "ok"\n', 'done "ok"\n'], max_turns=1)
    brain.cfg.verify_done = True
    brain.foreground = lambda: ("pad", "pythonw")
    async def never(*a, **k):
        return 0.0
    brain._verify_done = never
    result = asyncio.run(brain.run("type hi and show me where"))
    assert result.status != "done"
