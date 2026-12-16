"""The natural voice: phrase splitting, the speak/wait contract, the shared voice
service, the saved choice and the fallback. Silent: nothing here plays sound."""
import json
import threading
import time
import wave
from argparse import Namespace

import pytest

from freefall import voice as V
from freefall.speak import Speaker


def test_phrases_start_short_and_never_run_long():
    assert V.phrases("Done. I typed your note into the test pad.") == ["Done.", "I typed your note into the test pad."]
    assert V.phrases("") == []
    long = "I opened the settings window, found the display section, and changed the scale to 150 percent for you"
    parts = V.phrases(long)
    assert len(parts[0]) <= 40 and " ".join(parts) == long
    assert all(len(p) <= 160 for p in V.phrases("word " * 120))
    assert V.phrases("Send it? Say yes or no.") == ["Send it?", "Say yes or no."]


def fake(record, delay=0.0):
    def load():
        def make(text):
            time.sleep(delay)
            return ([0.0] * 10, 24000)
        return make

    def play(samples, rate):
        record.append(rate)

    return load, play


def test_speak_returns_at_once_and_wait_until_done_waits_for_every_phrase():
    played = []
    load, play = fake(played, delay=0.02)
    v = V.NaturalVoice(load=load, play=play)
    t = time.perf_counter()
    v.Speak("Done. I typed it. All good.", 1)
    assert time.perf_counter() - t < 0.05          # the work goes on while it talks
    assert v.WaitUntilDone(5000) is True
    assert played == [24000, 24000, 24000]          # three phrases, all played
    assert v.WaitUntilDone(10) is True              # idle: nothing left


def test_a_voice_that_fails_to_load_is_silent_and_never_hangs():
    def load():
        raise OSError("blocked")

    v = V.NaturalVoice(load=load, play=lambda *a: pytest.fail("must not play"))
    v.Speak("hello", 1)
    assert v.WaitUntilDone(2000) is True
    assert "blocked" in v.failed
    with pytest.raises(RuntimeError):
        v.make("hello")


def test_service_lets_another_process_speak_with_the_bars_voice(tmp_path):
    played = []
    load, play = fake(played)
    own = V.NaturalVoice(load=load, play=play)
    path = tmp_path / "svc.json"
    svc = V.VoiceService(own, path)
    try:
        remote = V.remote_voice(path)
        assert remote is not None
        remote.Speak("Done. Typed it.", 1)
        assert remote.WaitUntilDone(5000) is True
        assert len(played) == 2
        # a wrong token is dropped
        bad = V.RemoteVoice(svc.port, "nope")
        with pytest.raises((OSError, ValueError)):
            bad._ask({"say": "x"}, 1.0) or (_ for _ in ()).throw(OSError("closed"))
        assert len(played) == 2
    finally:
        svc.close()
    assert not path.exists()
    assert V.remote_voice(path) is None             # bar closed: no shared voice


def test_stale_service_file_falls_back(tmp_path):
    path = tmp_path / "svc.json"
    path.write_text(json.dumps({"port": 1, "token": "x"}))
    assert V.remote_voice(path) is None


def test_pick_voice_order():
    win, nat, rem = object(), object(), object()
    c = V.Choice()
    # a task: the bar's voice first, then Windows' (never loads the model itself)
    assert V.pick_voice(c, natural=lambda: nat, windows=lambda: win, have=lambda: True, remote=lambda: rem) is rem
    assert V.pick_voice(c, natural=lambda: nat, windows=lambda: win, have=lambda: True, remote=lambda: None) is win
    # the bar: its own natural voice when downloaded, else Windows'
    assert V.pick_voice(c, natural=lambda: nat, windows=lambda: win, have=lambda: True, own=True) is nat
    assert V.pick_voice(c, natural=lambda: nat, windows=lambda: win, have=lambda: False, own=True) is win
    assert V.pick_voice(V.Choice(engine="windows"), natural=lambda: nat, windows=lambda: win,
                        have=lambda: True, remote=lambda: rem, own=True) is win
    assert V.pick_voice(V.Choice(engine="off"), windows=lambda: win) is None

    def broken():
        raise OSError("no sapi")
    assert V.pick_voice(c, windows=broken, have=lambda: False, remote=lambda: None) is None


def test_choice_saves_and_loads(tmp_path):
    p = tmp_path / "voice.json"
    V.Choice("auto", "bm_george", 1.2).save(p)
    assert V.Choice.load(p) == V.Choice("auto", "bm_george", 1.2)
    p.write_text("{broken")
    assert V.Choice.load(p) == V.Choice()


def test_command_use_list_and_try(tmp_path, monkeypatch):
    from freefall import settings

    monkeypatch.setattr(V, "settings_path", lambda: tmp_path / "voice.json")
    monkeypatch.setattr(settings, "settings_path", lambda: tmp_path / "settings.json")
    monkeypatch.setattr(V, "have_model", lambda root=None: True)
    out = []
    assert V.cmd_voice(Namespace(action="use", words=["bm_george"], speed=1.3, out=None), out.append) == 0
    assert V.Choice.load(tmp_path / "voice.json") == V.Choice("auto", "bm_george", 1.3)
    assert settings.load(tmp_path / "settings.json")["voice"] == "bm_george"   # the panel shows the same
    assert V.cmd_voice(Namespace(action="use", words=["klingon"], speed=None, out=None), out.append) == 2
    out.clear()
    V.cmd_voice(Namespace(action="list", words=[], speed=None, out=None), out.append)
    assert any(line.startswith("* bm_george") for line in out)

    class Quiet(V.NaturalVoice):
        def __init__(self, voice, speed, play=None):
            super().__init__(voice, speed, load=lambda: (lambda t: ([0.1] * 2400, 24000)), play=play)
    monkeypatch.setattr(V, "NaturalVoice", Quiet)
    target = tmp_path / "try.wav"
    assert V.cmd_voice(Namespace(action="try", words=["Done.", "Typed", "it."], speed=None, out=str(target)),
                       out.append) == 0
    with wave.open(str(target)) as w:
        assert w.getframerate() == 24000 and w.getnframes() == 4800   # two phrases


def test_download_fetches_both_files_once(tmp_path):
    asked = []

    class Resp:
        def __init__(self, url):
            asked.append(url)
            self.left = b"x" * 2_000_000

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, n):
            chunk, self.left = self.left[:n], self.left[n:]
            return chunk

    import hashlib

    good = hashlib.sha256(b"x" * 2_000_000).hexdigest()
    sums = {V.MODEL: good, V.VOICES: good}
    V.download(tmp_path, say=lambda *_: None, opener=Resp, sums=sums)
    assert V.have_model(tmp_path) and len(asked) == 2
    V.download(tmp_path, say=lambda *_: None, opener=Resp, sums=sums)
    assert len(asked) == 2                          # already there and checked: nothing fetched


def test_download_refuses_a_file_that_does_not_match(tmp_path):
    class Resp:
        def __init__(self, url):
            self.left = b"tampered" * 1000

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, n):
            chunk, self.left = self.left[:n], self.left[n:]
            return chunk

    with pytest.raises(RuntimeError, match="not the expected file"):
        V.download(tmp_path, say=lambda *_: None, opener=Resp)
    assert not V.have_model(tmp_path)
    assert not list(V.model_dir(tmp_path).glob("*"))   # nothing left behind, not even a .part
    assert set(V.SHA256) >= {V.MODEL, V.VOICES} and all(len(v) == 64 for v in V.SHA256.values())


def test_speaker_uses_the_picked_voice(monkeypatch):
    import sys

    spoken = []

    class Obj:
        def Speak(self, text, flags):
            spoken.append(text)

        def WaitUntilDone(self, ms):
            return True

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(V, "pick_voice", lambda *a, **k: Obj())
    s = Speaker()
    s.say("Done.")
    assert spoken == ["Done."]


def test_quick_lines_are_made_once_ahead():
    made, played = [], []

    def load():
        return lambda text: (made.append(text) or [0.0], 24000)

    v = V.NaturalVoice(load=load, play=lambda a, r: played.append(a))
    for _ in range(200):
        if len(made) >= len(V.QUICK):
            break
        time.sleep(0.01)
    before = len(made)
    v.Speak("On it.")
    assert v.WaitUntilDone(2000)
    assert played and len(made) == before          # played from the cache, nothing made again
