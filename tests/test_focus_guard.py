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
