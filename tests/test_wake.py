"""Your own wake word: matching, teaching and the listen loop. The speech model
itself is not run here (it is a 200 MB download); a scripted one stands in."""
import array
import asyncio
import io
import math
import tarfile

import pytest

from freefall.audio import localwhisper as lw
from freefall.audio.stt import make_stt
from freefall.audio.wake import WakeWords, squash
from freefall.audio.wake_cli import listen, teach, utterances
from freefall.cli import main
from freefall.config import Config

RATE = 16000


def tone(seconds, amp=8000):
    n = int(RATE * seconds)
    return array.array("h", [int(amp * math.sin(i * 0.2)) for i in range(n)]).tobytes()


def quiet(seconds):
    return bytes(int(RATE * seconds) * 2)


async def mic(*phrases):
    """Fake microphone: each phrase is a burst of sound with silence after it."""
    step = RATE // 50 * 2
    for _ in phrases:
        pcm = quiet(0.3) + tone(0.6) + quiet(0.9)
        for i in range(0, len(pcm), step):
            yield pcm[i:i + step], RATE


class Script:
    """Speech model stand-in: returns the next line each time it is asked."""
    name, last_ms, hint = "script", 12.0, ""

    def __init__(self, *lines):
        self.lines = list(lines)

    async def transcribe(self, pcm, rate):
        return self.lines.pop(0) if self.lines else ""


def test_squash_ignores_case_marks_and_doubled_letters():
    assert squash("Chottu!") == squash("chotu") == "chotu"
    assert squash("छोटू") and squash("చోటు")  # other scripts keep their letters


def test_plain_word_matches_at_the_start_only_and_gives_the_command():
    w = WakeWords()
    w.add("chotu")
    hit = w.match("Chotu, open notepad")
    assert hit.word == "chotu" and hit.command == "open notepad"
    assert w.match("Hey Chottu what is on my screen").command == "what is on my screen"
    assert w.match("please tell chotu to open notepad") is None
    assert w.match("Chat with me") is None and w.match("") is None
    assert w.match("chotu").command == ""


def test_taught_spellings_count_and_everyday_words_are_never_learned():
    w = WakeWords()
    w.add("chiccha")
    assert w.match("Shika close this window") is None
    assert w.learn("chiccha", "Shika.") == "shika"
    assert w.learn("chiccha", "Check out") is None      # two words for a one-word name
    assert w.learn("chiccha", "check") is None          # everyday word
    assert w.learn("chiccha", "") is None
    assert w.words["chiccha"] == ["shika"]
    assert w.match("Shika close this window").command == "close this window"
    assert w.match("Check the mail") is None
    # In a sentence, only the first word is the name.
    assert w.learn("chiccha", "Chica, open notepad", lead_only=True) == "chica"
    assert w.learn("chiccha", "Chica", lead_only=True) is None


def test_wake_word_rules_and_storage(tmp_path):
    w = WakeWords(path=tmp_path / "wake.json")
    with pytest.raises(ValueError):
        w.add("ok")
    with pytest.raises(ValueError):
        w.add("one two three four")
    w.add("Hey  Mama")
    w.learn("Hey Mama", "hey mamma mia"[:9])
    w.language = "te"
    w.save()
    again = WakeWords.load(tmp_path / "wake.json")
    assert list(again.words) == ["Hey Mama"] and again.language == "te"
    assert again.match("hey mama scroll down").command == "scroll down"
    assert again.hint() == "Hey Mama."
    assert WakeWords.load(tmp_path / "missing.json").words == {}


def test_utterances_splits_speech_from_a_microphone_stream():
    async def go():
        return [len(pcm) / 2 / rate async for pcm, rate in utterances(mic("a", "b", "c"))]

    spoken = asyncio.run(go())
    assert len(spoken) == 3 and all(0.5 < s < 2.0 for s in spoken)


def test_teach_learns_from_the_word_alone_then_in_a_sentence(tmp_path):
    w = WakeWords(path=tmp_path / "wake.json")
    w.add("chotu")
    stt = Script("Charu", "open the door please now", "Charu.", "Chado", "Chado, open notepad", "Chattu open notepad")
    said = []
    asyncio.run(teach("chotu", w, stt, mic(*range(6)), times=3, say=said.append))
    assert w.words["chotu"] == ["charu", "chado", "chattu"]
    assert any("Step 2 of 2" in line for line in said) and any("skipped" in line for line in said)
    assert WakeWords.load(tmp_path / "wake.json").words["chotu"] == ["charu", "chado", "chattu"]


def test_listen_reports_commands_and_ignores_other_speech():
    w = WakeWords()
    w.add("chotu")
    stt = Script("Chotu, open notepad", "I will chat with the team", "Chotu", "scroll down", "what a day")
    said = []
    hits = asyncio.run(listen(w, stt, mic(*range(5)), say=said.append, show_all=True))
    assert [(h.word, h.command) for h in hits] == [("chotu", "open notepad"), ("chotu", "scroll down")]
    assert sum("ignored" in line for line in said) == 2 and any("listening for the command" in line for line in said)


def test_mel_features_have_whisper_shape():
    np = pytest.importorskip("numpy")
    filters = lw.mel_filters(80)
    assert filters.shape == (80, 201) and (filters >= 0).all() and filters.sum(axis=1).min() > 0
    mel = lw.log_mel(np.sin(np.arange(16000) * 0.05).astype(np.float32), filters)
    assert mel.shape == (80, 100) and mel.dtype == np.float32
    assert len(lw.to_float(tone(1.0), 16000)) == 16000 and len(lw.to_float(bytes(48000 * 2), 48000)) == 16000


def test_model_download_keeps_only_the_three_files(tmp_path):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:bz2") as tar:
        for name in ("tiny-encoder.int8.onnx", "tiny-decoder.int8.onnx", "tiny-tokens.txt", "tiny-encoder.onnx"):
            data = b"x" * 10
            info = tarfile.TarInfo(f"sherpa-onnx-whisper-tiny/{name}")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    urls = []

    def opener(url):
        urls.append(url)
        return io.BytesIO(buf.getvalue())

    assert not lw.have_model("tiny", tmp_path)
    paths = lw.download_model("tiny", tmp_path, say=lambda *_: None, opener=opener)
    assert lw.have_model("tiny", tmp_path) and urls[0].endswith("sherpa-onnx-whisper-tiny.tar.bz2")
    assert sorted(p.name for p in paths[0].parent.iterdir()) == sorted(p.name for p in paths)
    lw.download_model("tiny", tmp_path, say=lambda *_: None, opener=lambda u: pytest.fail("downloaded twice"))
    with pytest.raises(ValueError):
        lw.download_model("huge", tmp_path)


def test_local_speech_to_text_is_a_choice_and_says_when_the_model_is_missing(tmp_path):
    stt = make_stt("local:whisper-tiny:hi", Config())
    assert stt.name == "local:whisper-tiny" and stt.language == "hi"
    stt.root = tmp_path
    with pytest.raises(RuntimeError, match="wake setup"):
        stt.load()


def test_cli_add_list_remove(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("freefall.audio.wake.store_path", lambda: tmp_path / "wake.json")
    assert main(["wake", "add", "chotu", "mama"]) == 0
    assert main(["wake", "add", "ab"]) == 2
    assert main(["wake", "list"]) == 0
    out = capsys.readouterr().out
    assert "chotu" in out and "mama" in out and "not taught yet" in out
    assert main(["wake", "remove", "mama"]) == 0
    assert list(WakeWords.load(tmp_path / "wake.json").words) == ["chotu"]


class FakeTask:
    def __init__(self):
        self.ended = False

    def poll(self):
        return 0 if self.ended else None

    def terminate(self):
        self.ended = True


def test_a_spoken_command_starts_a_task_and_stop_ends_it():
    w = WakeWords()
    w.add("chotu")
    started, tasks, said = [], [], []

    def runner(command):
        started.append(command)
        tasks.append(FakeTask())
        return tasks[-1]

    stt = Script("Chotu, open notepad", "Chotu, open the browser", "what a nice day", "Chotu, stop", "Chotu, scroll down")
    asyncio.run(listen(w, stt, mic(*range(5)), say=said.append, runner=runner))
    assert started == ["open notepad", "scroll down"]      # the second command waited: one task at a time
    assert tasks[0].ended and any("STOPPED" in line for line in said) and any("busy" in line for line in said)
    assert tasks[1].ended                                    # nothing is left running when listening ends


def test_stop_alone_never_starts_a_task():
    w = WakeWords()
    w.add("chotu")
    started = []
    asyncio.run(listen(w, Script("Chotu, stop"), mic(1), say=lambda *_: None, runner=started.append))
    assert started == []
