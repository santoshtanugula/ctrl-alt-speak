"""The glass bar: what it shows for each state, and the controller hooks it uses
(Stop, Yes/No, typed tasks, words passed to a running task). No window is opened."""
import asyncio

from freefall import bar, orb, skin, taskwire
from freefall.orb import View
from test_orb import setup


def bv(state, caption="", was_working=False):
    return bar.bar_view(View(state, caption), "chotu", was_working)


def test_each_state_maps_to_the_approved_look():
    v, rests = bv(orb.LISTENING, 'Say "chotu"')
    assert v.state == skin.IDLE and "chotu" in v.title and not rests
    assert bv(orb.HEARD, "“type hello”")[0] == skin.BarView(skin.LISTENING, "type hello", "Got it")
    v = bv(orb.WORKING, "Typing in Test pad\nStep 2")[0]
    assert (v.state, v.title, v.detail) == (skin.WORKING, "Typing in Test pad", "Step 2")
    v = bv(orb.WORKING, 'Working… say "stop"')[0]
    assert v.title == "Working on it" and "stop" in v.detail
    v = bv(orb.ASKING, 'Send this to Ravi?  Say "yes" or "no"')[0]
    assert (v.state, v.title) == (skin.ASKING, "Send this to Ravi?")
    v, rests = bv(orb.LISTENING, "Done. Typed it.", was_working=True)
    assert v.state == skin.DONE and rests
    assert bv(orb.LISTENING, "Stopped.", was_working=True)[0].state == skin.STOPPED
    assert bv(orb.LISTENING, "That did not work.", was_working=True)[0].state == skin.STOPPED
    assert bv(orb.ASLEEP)[0].state == skin.IDLE


def test_typed_task_runs_like_a_spoken_one_and_words_reach_a_running_task(tmp_path):
    c, views, tasks, started = setup()
    c.wire_dir = tmp_path

    async def go():
        c._loop = asyncio.get_running_loop()
        await c.command("type hello in the test pad")
        assert started == ["type hello in the test pad"]
        tasks[0].pid = 4242
        assert c.state == orb.WORKING
        tid = str(orb.confirm_id(c.task))
        await c.command("also type world on a new line")       # typed while it works
        assert taskwire.WordsReader(tid, tmp_path)() == ["also type world on a new line"]
        assert views[-1].caption.startswith("Got it: also type world")
        assert len(started) == 1                                   # no second task started
        await c.command("stop")
        assert c.state != orb.WORKING and tasks[0].ended

    asyncio.run(go())


def test_live_step_status_shows_on_the_bar(tmp_path):
    c, views, tasks, started = setup()
    c.wire_dir = tmp_path
    c.poll_s = 0.01

    async def go():
        c._loop = asyncio.get_running_loop()
        await c.command("type hello")
        tasks[0].pid = 4343
        tid = str(orb.confirm_id(c.task))
        taskwire.write_status(tid, "Typing in Test pad", "Step 2", 2, tmp_path)
        for _ in range(100):
            await asyncio.sleep(0.01)
            if views[-1].caption == "Typing in Test pad\nStep 2":
                break
        assert views[-1].caption == "Typing in Test pad\nStep 2"
        tasks[0].ended = True
        for _ in range(100):
            await asyncio.sleep(0.01)
            if c.state != orb.WORKING:
                break
        assert taskwire.read_status(tid, tmp_path) is None       # cleared when it ends

    asyncio.run(go())


def test_stop_and_answer_hooks_are_safe_when_idle():
    c, views, tasks, started = setup()

    async def go():
        c._loop = asyncio.get_running_loop()
        c.answer(True)            # not asking: nothing happens
        c.stop()                  # nothing running: just rests
        await asyncio.sleep(0.05)
        assert not tasks

    asyncio.run(go())


def test_the_bar_is_one_of_our_own_windows():
    from freefall import winplatform

    assert bar.TITLE in winplatform.OWN_TITLES and bar.TYPE_TITLE in winplatform.OWN_TITLES


def test_heard_command_is_acknowledged_out_loud_at_once():
    import asyncio

    from tests.test_orb import setup

    c, views, tasks, started = setup()
    said = []
    c.say = said.append
    c.heard_show_s = 0
    asyncio.run(c.command("type hello"))
    assert said == ["On it."]
    c.stop()


def test_idle_line_names_the_chosen_key_or_none():
    from freefall import bar
    from freefall.orb import LISTENING, View

    assert bar.bar_view(View(LISTENING, ""), "mama", False, "Ctrl + Alt + T")[0].detail == "or press Ctrl + Alt + T to type"
    assert bar.bar_view(View(LISTENING, ""), "mama", False, None)[0].detail == "or right-click to type"
