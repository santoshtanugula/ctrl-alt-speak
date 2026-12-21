"""Live mode's Windows host, offline: a fake live model, a fake brain, no network, no screen."""
import array
import asyncio
import math
from io import BytesIO

from PIL import Image

from freefall.capture.ring import FrameRing
from freefall.clock import SessionClock
from freefall.controls import Control
from freefall.live import LiveAgent, Resolver
from freefall.live.fake import FakeLiveBackend
from freefall.live.winhost import FrontRing, WinLiveSession, ax_elements, crop_to, latency
from freefall.types import DisplayGeometry, Frame

GEO = DisplayGeometry(1, 0.0, 0.0, 1920.0, 1080.0, 1.0)


def jpeg(w, h, color="white"):
    b = BytesIO()
    Image.new("RGB", (w, h), color).save(b, "JPEG")
    return b.getvalue()


def frame(t=0.0):
    return Frame(jpeg(1280, 720), 1280, 720, t, display=GEO)


def tone(seconds, rate=16000):
    return array.array("h", (int(0.3 * 32767 * math.sin(2 * math.pi * 220 * i / rate))
                             for i in range(int(seconds * rate)))).tobytes()


def quiet(seconds, rate=16000):
    return b"\0" * (int(seconds * rate) * 2)


def test_ui_automation_controls_become_resolver_candidates_in_frame_pixels():
    c = [Control("button", "Search", (960, 540, 1110, 600)), Control("text box", "Search Wikipedia", (300, 0, 900, 60))]
    got = ax_elements(c, frame())
    assert got[0]["role"] == "AXButton" and got[0]["label"] == "Search"
    assert (got[0]["x"], got[0]["y"]) == (640, 360) and got[0]["w"] == 100   # 1920 px screen -> 1280 px frame
    assert got[1]["role"] == "AXTextField"


def test_the_model_sees_only_the_window_in_front_and_nothing_else():
    ring = FrameRing()
    ring.push(frame())
    front = {"v": ("Web · Practice", (0.0, 0.0, 960.0, 540.0))}
    fr = FrontRing(ring, lambda: front["v"], lambda title: title == "Web · Practice")
    cut = fr.newest()
    assert (cut.width, cut.height) == (640, 360)                 # the window, not the screen
    ring.push(frame(1.0))
    front["v"] = ("Someone's mail", (0.0, 0.0, 960.0, 540.0))  # not a practice window: withheld
    assert fr.newest() is None and fr.withheld == 1
    front["v"] = None                                            # never-look app in front
    ring.push(frame(2.0))
    assert fr.newest() is None


def test_crop_off_the_screen_is_none():
    assert crop_to(frame(), (3000.0, 0.0, 3500.0, 400.0)) is None


class FakeBrain:
    def __init__(self):
        self.lines = []

    async def raw(self, lines):
        self.lines += lines
        return [f"{line} (ok)" for line in lines]


def test_live_agent_acts_through_the_windows_session():
    async def run():
        clock = SessionClock()
        ring = FrameRing()
        ring.push(frame())
        brain = FakeBrain()
        statuses = []
        session = WinLiveSession(brain, ring, clock, on_status=lambda t, d="": statuses.append((t, d)))
        backend = FakeLiveBackend(script=[[("act", {"lines": ['click @"search box"', 'type "Hyderabad"', "press enter"]})]])

        async def ax():
            return ax_elements([Control("text box", "Search Wikipedia", (300, 0, 900, 60))], ring.newest())

        agent = LiveAgent(session, backend, Resolver(ax, None, ring.newest), None)
        agent.in_rate = 16000
        await agent.start()
        for pcm in (tone(0.6), quiet(0.5)):
            for i in range(0, len(pcm), 960):
                agent.feed_audio(pcm[i:i + 960])
                await asyncio.sleep(0)
        for _ in range(200):
            if backend.results:
                break
            await asyncio.sleep(0.01)
        await agent.close()
        return brain, backend, session, statuses

    brain, backend, session, statuses = asyncio.run(run())
    assert brain.lines[0].startswith("click 400 ") and brain.lines[1:] == ['type "Hyderabad"', "press enter"]
    assert backend.results[0][1]["ok"] is True
    assert len(session.acts) == 3
    assert any(t.startswith("(utterance") or t for t, _ in statuses)


def test_latency_from_end_of_speech():
    events = [{"t": 1.0, "kind": "live.activity", "who": "user", "active": True},
              {"t": 3.0, "kind": "live.activity", "who": "user", "active": False}]
    lat = latency(events, [4.2, 4.5], [(4.0, True), (4.6, True)])
    assert lat == {"acted_before_end": False, "speech_end_to_act_ms": 1200, "speech_end_to_pixels_ms": 1600}
    early = latency(events, [2.5], [(2.9, True)])
    assert early["acted_before_end"] is True
    assert latency(events, [], [])["speech_end_to_act_ms"] is None


def test_the_mics_own_end_of_speech_wins():
    events = [{"t": 3.0, "kind": "live.activity", "who": "user", "active": False},
              {"t": 2.6, "kind": "live.activity", "who": "mic", "active": False}]
    assert latency(events, [3.6], [])["speech_end_to_act_ms"] == 1000
