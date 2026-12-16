"""A yes must never read as a no because the answer file was caught half written."""
import asyncio
import threading
import time
from types import SimpleNamespace

from freefall.safety import voiceconfirm as vc


def test_a_half_written_answer_is_waited_for_not_taken_as_no(tmp_path, monkeypatch):
    monkeypatch.setenv(vc.ID_ENV, "t1")

    def person():
        time.sleep(0.15)
        (tmp_path / "t1.answer").write_text("", encoding="utf-8")       # created, not yet filled in
        time.sleep(0.2)
        (tmp_path / "t1.answer").write_text("yes", encoding="utf-8")

    threading.Thread(target=person, daemon=True).start()
    cmd = SimpleNamespace(raw="click 1 2")
    ok = asyncio.run(vc.file_confirm(cmd, SimpleNamespace(reason="", question="Send?"), timeout=3,
                                     folder=tmp_path, poll_s=0.02))
    assert ok is True


def test_answers_are_written_whole(tmp_path):
    vc.answer("t2", True, tmp_path)
    assert (tmp_path / "t2.answer").read_text(encoding="utf-8") == "yes"
    assert not list(tmp_path.glob("*.tmp"))
    vc.answer("t2", False, tmp_path)
    assert (tmp_path / "t2.answer").read_text(encoding="utf-8") == "no"
