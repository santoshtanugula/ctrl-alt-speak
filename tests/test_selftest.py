"""The self test: each stage passes or fails on its own, and a failure stops the chain."""
import sys
from types import SimpleNamespace

import pytest

from freefall import selftest as st
from freefall.audio.wake import WakeWords


def fake_voice(text, path):
    path.write_bytes(b"RIFF" + text.encode())


def test_all_stages_pass_and_the_real_wake_matcher_is_used(tmp_path):
    wake = WakeWords(words={"chotu": []})
    lines = []
    stages = st.run_selftest("chotu", lambda wav: "Chotu, type hello world in the test pad.", wake.match,
                             make_voice=fake_voice, act=lambda command: "Hello world\n", folder=tmp_path,
                             say=lines.append)
    assert [s.passed for s in stages] == [True] * 4 and len(lines) == 4
    assert "All 4 stages passed" in st.summary(stages, live=True)
    assert (tmp_path / "sentence.wav").read_bytes().endswith(b"chotu, type hello world in the test pad.")


def test_without_live_nothing_is_done_on_screen(tmp_path):
    wake = WakeWords(words={"chotu": []})
    stages = st.run_selftest("chotu", lambda wav: "chotu type hello world in the test pad", wake.match,
                             make_voice=fake_voice, folder=tmp_path, say=lambda _: None)
    assert len(stages) == 3 and "All 3" in st.summary(stages, live=False)


def test_a_missed_wake_word_stops_the_chain_and_names_the_stage(tmp_path):
    wake = WakeWords(words={"chotu": []})
    did = []
    stages = st.run_selftest("chotu", lambda wav: "Show two type hello world", wake.match, make_voice=fake_voice,
                             act=lambda c: did.append(c) or "", folder=tmp_path, say=lambda _: None)
    assert [s.passed for s in stages] == [True, False] and not did
    assert "Stopped at: Wake word heard" in st.summary(stages, live=True)


def test_wrong_text_on_screen_and_a_broken_voice_both_fail_plainly(tmp_path):
    hit = lambda text: SimpleNamespace(command="type hello world in the test pad")  # noqa: E731
    stages = st.run_selftest("chotu", lambda wav: "x", hit, make_voice=fake_voice, act=lambda c: "hello wor",
                             folder=tmp_path, say=lambda _: None)
    assert [s.passed for s in stages] == [True, True, True, False]
    twice = st.run_selftest("chotu", lambda wav: "x", hit, make_voice=fake_voice,
                            act=lambda c: "hello worldhello world", folder=tmp_path, say=lambda _: None)
    assert not twice[-1].passed  # typed twice is a failure

    def broken(text, path):
        raise RuntimeError("no voice installed")

    stages = st.run_selftest("chotu", lambda wav: "x", hit, make_voice=broken, folder=tmp_path, say=lambda _: None)
    assert len(stages) == 1 and "no voice installed" in stages[0].detail


@pytest.mark.skipif(sys.platform != "win32", reason="Windows' own voice")
def test_windows_voice_makes_a_real_wav_without_playing_it(tmp_path):
    from freefall.audio.sources import read_wav

    path = tmp_path / "s.wav"
    st.synth("chotu, type hello world in the test pad.", path)
    pcm, rate = read_wav(path)
    assert rate == 16000 and len(pcm) > rate  # more than half a second of 16-bit sound
