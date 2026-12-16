"""A run the network stopped is not a result: wait, retry once, else "not run" (grey, not counted)."""
from pathlib import Path

from freefall import board, scorecard, showcase


def fake_task():
    return next(t for t in showcase.build() if t.key == "compose")


def run(infos, tmp_path, waits):
    seq = iter(infos)
    return showcase.run_showcase(
        ["openrouter:qwen/x"], [fake_task()], tmp_path, pause=0, say=lambda *a: None,
        open_apps=lambda task, folder, t: ([], {}), close_apps=lambda procs: None,
        run_agent=lambda *a: next(seq), wait_net=lambda model, say=None: waits.append(model) or True)


NET = {"status": "error", "tokens_in": 0, "tokens_out": 0, "turns": 1}
REAL = {"status": "done", "tokens_in": 900, "tokens_out": 40, "turns": 3}


def test_a_network_error_waits_and_runs_the_task_again(tmp_path):
    waits = []
    s = run([NET, REAL], tmp_path, waits)
    assert waits == ["openrouter:qwen/x"] and len(s) == 1 and s[0].status == "done"


def test_still_unreachable_is_not_run_and_not_counted(tmp_path):
    s = run([NET, NET], tmp_path, [])
    assert s[0].status == showcase.NOT_RUN and "network" in s[0].why
    assert "0/0 passed (1 not run: network)" in scorecard.table(s)
    tiles = board.tiles([{"task": "compose", "passed": False, "status": "not run"}])
    assert next(t for t in tiles if t.key == "compose").state == "idle"


def test_an_agent_error_after_it_spoke_is_a_real_fail(tmp_path):
    s = run([{"status": "error", "tokens_in": 500, "tokens_out": 20, "turns": 2}], tmp_path, [])
    assert s[0].status == "error" and not s[0].passed


def test_wait_for_network_backs_off_then_gives_up():
    slept = []
    ok = showcase.wait_for_network("openrouter:x", max_s=30, probe=lambda u: False, sleep=slept.append,
                                   say=lambda *a: None)
    assert not ok and slept == [5.0, 10.0, 20.0]
    assert showcase.wait_for_network("fake:demo", probe=lambda u: False) is True     # no internet model


def test_reading_app_state_tries_again_when_the_file_is_busy(tmp_path, monkeypatch):
    from freefall import demodesk

    f = tmp_path / "s.json"
    f.write_text('{"boxes": {"send": [1, 2, 3, 4]}}', encoding="utf-8")
    real, calls = Path.read_text, []

    def flaky(self, *a, **k):
        calls.append(1)
        if len(calls) < 3:
            raise PermissionError("in use")                       # the app is replacing it
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "read_text", flaky)
    assert demodesk.read_state(f, wait=0) == {"boxes": {"send": [1, 2, 3, 4]}}
    assert demodesk.read_state(tmp_path / "missing.json") == {}


def test_the_bar_is_on_screen_for_the_runs_unless_switched_off(monkeypatch):
    import sys as _sys

    monkeypatch.setattr(_sys, "platform", "win32")
    started, up = [], [False]

    class Proc:
        def terminate(self):
            started.append("stopped")

    def start(secs):
        started.append(secs)
        up[0] = True
        return Proc()

    with showcase.bar_on_screen(True, 100, start=start, up=lambda: up[0], sleep=lambda s: None) as b:
        assert started == [100] and not b.reused
    assert started == [100, "stopped"]
    with showcase.bar_on_screen(False, 100, start=lambda s: started.append("no"), up=lambda: False):
        pass
    assert "no" not in started


def test_the_users_own_bar_is_used_as_it_is(monkeypatch):
    import sys as _sys

    monkeypatch.setattr(_sys, "platform", "win32")
    started = []
    with showcase.bar_on_screen(True, 100, start=lambda s: started.append(s), up=lambda: True) as b:
        assert b.reused
    assert started == []                                        # never a second copy, never stopped


def test_no_bar_coming_up_stops_the_run_with_a_plain_message(monkeypatch):
    import sys as _sys

    import pytest

    monkeypatch.setattr(_sys, "platform", "win32")
    stopped = []

    class Proc:
        def terminate(self):
            stopped.append(1)

    with pytest.raises(showcase.BarMissing, match="did not come up"):
        with showcase.bar_on_screen(True, 100, start=lambda s: Proc(), up=lambda: False, wait_s=1,
                                    sleep=lambda s: None):
            raise AssertionError("the run must not start")
    assert stopped == [1]
