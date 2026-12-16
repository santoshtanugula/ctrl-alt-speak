"""Our own pointer: clicks wait for the arrow (at most GLIDE_S), typing never waits."""
import asyncio
import json
import time

from freefall import pointer
from freefall.act.executor import Executor
from freefall.act.quartz import DryRunBackend
from freefall.clock import SessionClock
from freefall.commands import parse_line
from freefall.types import Frame


class FakePointer:
    def __init__(self):
        self.points = []

    async def point(self, x, y, wait=True, hold=None):
        self.points.append((round(x), round(y), wait))
        self.holds = getattr(self, "holds", []) + [hold]
        if wait:
            await asyncio.sleep(0.01)
            return 0.01
        return 0.0

    def acted(self):
        self.acts = getattr(self, "acts", 0) + 1


FRAME = Frame(b"", 1000, 800, 0.0)        # screen pixels = picture pixels (+0.5 centre)


def run(ex, line):
    return asyncio.run(ex.execute(parse_line(line), FRAME))


def test_clicks_point_first_typing_never_waits():
    ex = Executor(DryRunBackend(), SessionClock(), live=True)
    ex.backend = DryRunBackend()
    ex.pointer = FakePointer()
    run(ex, "click 300 200")
    run(ex, 'type "hello"')
    run(ex, "press return")
    run(ex, "move 50 60")
    assert ex.pointer.points == [(300, 200, True), (50, 60, False)]
    assert ex.pointer_waits == [0.01]


def test_no_bar_no_pointer_and_dry_runs_never_point():
    ex = Executor(DryRunBackend(), SessionClock(), live=False)
    ex.pointer = FakePointer()
    run(ex, "click 10 10")
    assert ex.pointer.points == []
    assert pointer.connect(path=__import__("pathlib").Path("does-not-exist.json")) is None


def test_a_broken_pointer_is_dropped_and_the_click_still_happens():
    class Broken:
        async def point(self, *a, **k):
            raise OSError("bar gone")

    backend = DryRunBackend()
    ex = Executor(backend, SessionClock(), live=True)
    ex.pointer = Broken()
    run(ex, "click 10 10")
    assert ex.pointer is None and any(e.kind == "mouse_down" for e in backend.posted)


def test_service_and_client_talk_and_only_with_the_token(tmp_path):
    got = []
    svc = pointer.PointerService(got.append, tmp_path / "svc.json")
    try:
        c = pointer.connect(tmp_path / "svc.json")
        c.window_at = lambda x, y: [0, 0, 100, 80]
        c.glide_s = 0.05
        t0 = time.perf_counter()
        waited = asyncio.run(c.point(12, 34))
        assert 0.04 <= waited <= 0.5 and time.perf_counter() - t0 < 0.6
        c.done()
        for _ in range(100):
            if len(got) >= 2:
                break
            time.sleep(0.01)
        assert got[0] == {"point": (12.0, 34.0), "glow": (0, 0, 100, 80)} and got[1] == {"hide": True}
        import socket

        info = json.loads((tmp_path / "svc.json").read_text())
        s = socket.create_connection(("127.0.0.1", info["port"]))
        s.sendall(b'{"token": "wrong", "point": [1, 2]}\n{"token": "' + info["token"].encode() + b'", "point": [3, 4]}\n')
        s.close()
        time.sleep(0.2)
        assert len(got) == 2                              # a wrong token ends the conversation
    finally:
        svc.close()
    assert not (tmp_path / "svc.json").exists()


def test_the_glide_eases_out_and_lands_exactly():
    assert pointer.glide_path(None, (5, 5), 0.0) == (5, 5)
    assert pointer.glide_path((0, 0), (100, 0), 1.0) == (100, 0)
    assert pointer.glide_path((0, 0), (100, 0), 2.0) == (100, 0)
    half = pointer.glide_path((0, 0), (100, 0), 0.5)[0]
    assert 80 < half < 95                                  # most of the way by half time
    assert pointer.ANIM_S < pointer.GLIDE_S <= 0.15        # it lands before the click; clicks wait no more


def test_show_rings_reach_the_bar_cleaned(tmp_path):
    got = []
    svc = pointer.PointerService(got.append, tmp_path / "svc.json")
    try:
        c = pointer.connect(tmp_path / "svc.json")
        assert c.show(100, 200, 51, "Send")
        assert c.show(1, 2, 99999, "x" * 500)
        for _ in range(100):
            if len(got) >= 2:
                break
            time.sleep(0.01)
        assert got[0] == {"show": (100.0, 200.0, 51.0), "label": "Send"}
        assert got[1]["show"][2] == 400.0 and len(got[1]["label"]) == 60
    finally:
        svc.close()


def test_the_show_command_is_parsed_and_never_acts():
    from freefall.commands import MUTATING, parse_all, parse_line

    cmd = parse_line('show 120 340 "Save button"', width=1280, height=720)
    assert cmd.verb == "show" and cmd.args == {"x": 120, "y": 340, "label": "Save button"}
    assert "show" not in MUTATING
    assert parse_line("Show me the way", width=1280, height=720) is None       # prose stays prose
    grid = parse_all('show 500 500 "Save"', width=1280, height=720, space="norm1000")[0]
    assert (grid.args["x"], grid.args["y"]) == (640, 360)


def test_show_outlines_fit_a_box_or_draw_a_circle():
    circle = pointer.outline_points(100, 100, 30, 30)
    assert all(abs(((x - 100) ** 2 + (y - 100) ** 2) ** 0.5 - 30) < 1e-6 for x, y in circle)
    rect = pointer.outline_points(100, 50, 80, 20, round_r=10)
    xs, ys = [p[0] for p in rect], [p[1] for p in rect]
    assert min(xs) >= 20 - 1e-6 and max(xs) <= 180 + 1e-6 and min(ys) >= 30 - 1e-6 and max(ys) <= 70 + 1e-6
    assert rect[0] == rect[-1]                       # a closed loop


def test_a_fitted_box_reaches_the_bar_and_silly_boxes_do_not(tmp_path):
    got = []
    svc = pointer.PointerService(got.append, tmp_path / "svc.json")
    try:
        c = pointer.connect(tmp_path / "svc.json")
        c.show(100, 200, 51, "Send", box=[60, 180, 140, 220])
        c.show(100, 200, 51, "Send", box=[60, 180, 61, 181])
        for _ in range(100):
            if len(got) >= 2:
                break
            time.sleep(0.01)
        assert got[0]["box"] == (60.0, 180.0, 140.0, 220.0)
        assert "box" not in got[1]
    finally:
        svc.close()


def test_ui_automation_boxes_are_only_taken_when_they_fit_the_point():
    from freefall import uia

    area = 1920 * 1080
    assert uia.plausible([10, 10, 110, 40], 50, 20, area)
    assert not uia.plausible([10, 10, 110, 40], 500, 20, area)          # not under the point
    assert not uia.plausible([0, 0, 1920, 1040], 50, 20, area)          # a whole window
    assert not uia.plausible([10, 10, 12, 40], 11, 20, area)            # a sliver
    assert not uia.plausible(None, 1, 1, area)


def test_scrolls_point_too_and_a_drag_asks_the_pill_to_stay_aside_longer():
    # the bar's pill steps aside when the agent acts under it: every pointed action tells it first
    ex = Executor(DryRunBackend(), SessionClock(), live=True)
    ex.pointer = FakePointer()
    run(ex, "scroll 300 200 0 -3")
    run(ex, "drag 10 10 400 300")
    assert [p[:2] for p in ex.pointer.points] == [(300, 200), (10, 10)]
    assert ex.pointer.holds == [None, 2.0]


def test_the_hold_reaches_the_bar_cleaned(tmp_path):
    got = []
    svc = pointer.PointerService(got.append, tmp_path / "svc.json")
    try:
        c = pointer.connect(tmp_path / "svc.json")
        c.window_at = lambda x, y: None
        asyncio.run(c.point(5, 6, wait=False, hold=2.0))
        asyncio.run(c.point(7, 8, wait=False, hold=99))
        for _ in range(100):
            if len(got) >= 2:
                break
            time.sleep(0.01)
        assert got[0]["hold"] == 2.0 and "hold" not in got[1]          # silly holds are dropped
    finally:
        svc.close()


def test_the_bar_hears_at_once_when_the_action_went_out():
    ex = Executor(DryRunBackend(), SessionClock(), live=True)
    ex.pointer = FakePointer()
    run(ex, "click 300 200")
    run(ex, "move 50 60")                          # a move only shows the arrow: no duck, nothing to end
    assert ex.pointer.acts == 1
