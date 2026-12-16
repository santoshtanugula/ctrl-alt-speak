"""Demo video parts: the end card never invents a score, spoken questions read as sentences,
and the speech track places each line when it was said without overlapping."""
import wave

import pytest

np = pytest.importorskip("numpy")          # the Linux job installs no numpy
from PIL import Image

from freefall import demo


def test_the_end_card_shows_a_score_only_when_given():
    blank = demo.end_card((1920, 1126), None)
    scored = demo.end_card((1920, 1126), "87 of 102 tasks passed live")
    assert blank.size == scored.size == (1920, 1126)
    band = (0, 410, 1920, 490)                                   # where the score line goes
    assert blank.crop(band).getextrema() != scored.crop(band).getextrema()


def test_log_questions_become_plain_sentences():
    assert demo.spoken('Press "Send"?') == 'Press "Send"?'
    assert demo.spoken("click 698 630 left  (risk 1.00: a button that commits)") == "Should I go ahead with this step?"
    assert demo.spoken("press delete  (risk 1.00 >= 0.6)") == "Should I go ahead with this step?"   # never "sends"
    assert demo.spoken("Delete the note Groceries?") == "Delete the note Groceries?"            # its own words
    assert demo.spoken("Press that button again? It was already pressed 1x in this task.") == \
        "Press that button again? It was already pressed 1x in this task."


def test_the_speech_track_places_lines_at_their_time_and_never_overlaps(tmp_path):
    synth = lambda text: (np.ones(24000, dtype="float32") * 0.5, 24000)      # 1 s of "speech" per line
    path = demo.speech_track([(2.0, "a"), (2.5, "b")], 5.0, tmp_path / "s.wav", synth=synth)
    with wave.open(str(path)) as w:
        rate = w.getframerate()
        a = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2")
    loud = np.flatnonzero(a > 1000) / rate
    assert abs(loud[0] - 2.0) < 0.01                             # first line at 2.0 s
    assert loud.max() < 2.0 + 1 + 0.15 + 1 + 0.01                # second waits for the first, then 0.15 s
    assert np.abs(a).max() <= 0.5 * 32767 + 1                    # never two lines at once


def test_no_events_no_track(tmp_path):
    assert demo.speech_track([], 5.0, tmp_path / "s.wav", synth=lambda t: ([], 24000)) is None


def test_only_the_chosen_scenes_are_recorded():
    assert [s.key for s, _ in demo.scenes(only=["reply", "show-send"])] == ["show-send", "reply"]
    assert len(demo.scenes()) == len(demo.SCENES)
