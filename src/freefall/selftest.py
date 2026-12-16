"""One command that proves the whole chain on this PC, with no microphone and no sound:

    python -m freefall selftest            (voice file -> wake word -> command, nothing is clicked)
    python -m freefall selftest --live     (also does the command in our own test window and checks it)

A sentence is spoken into a file by Windows' own voice (silently), written down
by the local speech model, matched against your wake word, and (with --live)
carried out in a blank test window whose text is then compared. Each stage
says pass or fail and how long it took, so a failure points at one part.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

WORDS = "hello world"
COMMAND = f"type {WORDS} in the test pad"


@dataclass
class Stage:
    name: str
    passed: bool
    seconds: float
    detail: str = ""


def plain(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9 ]+", " ", text.lower()).split())


def sentence(word: str) -> str:
    return f"{word}, {COMMAND}."


def synth(text: str, path: Path, timeout: float = 60.0) -> None:
    """Windows' own voice, straight into a WAV file: nothing is played."""
    if sys.platform != "win32":
        raise RuntimeError("the voice file is made with Windows' own voice")
    script = ("Add-Type -AssemblyName System.Speech; "
              "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
              "$f = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000, "
              "[System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono); "
              "$s.SetOutputToWaveFile($env:CAS_WAV, $f); $s.Speak($env:CAS_TEXT); $s.Dispose()")
    done = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                          env={**os.environ, "CAS_WAV": str(path), "CAS_TEXT": text},
                          capture_output=True, text=True, timeout=timeout)
    if done.returncode != 0 or not path.exists() or path.stat().st_size < 2000:
        raise RuntimeError((done.stderr or "no voice file was made").strip().splitlines()[-1][:160])


def act_in_pad(command: str, model: str | None, folder: Path, timeout: float = 120.0,
               record: Path | None = None, caption: str = "") -> str:
    """Do the command for real in a fresh test window; return what the window holds after.
    With `record`, a GIF of that test window alone is saved (see record.py)."""
    from . import scorecard as sc
    from .testpad import TITLE

    task = sc.Task("selftest", "self test", command, [sc.Pad("pad", TITLE, front=True)], {})
    procs, files = sc.open_pads(task, folder, timeout + 30)
    recorder = None
    if record is not None:
        from .record import WindowRecorder

        recorder = WindowRecorder(TITLE)
        recorder.start()
    try:
        cmd = [sc._python(False), "-m", "freefall", "run", "--text", command, "--live", "--yes-live", "--quiet",
               "--runs-dir", str(folder / "runs")]
        if model:
            cmd += ["--provider", model]
        try:
            subprocess.run(cmd, capture_output=True, timeout=timeout, env=sc.only_windows_env([TITLE]))
        except subprocess.TimeoutExpired:
            pass
        time.sleep(0.5)
        if recorder is not None:
            total = recorder.stop()
            saved = recorder.save(record, caption or command, total)
            print(f"  recording: {record if saved else 'no frames (the test window was never in front)'}"
                  + (f" ({recorder.skipped} frames skipped: another window was in front)" if recorder.skipped else ""))
        return files["pad"].read_text(encoding="utf-8", errors="replace") if files["pad"].exists() else ""
    finally:
        sc.close_pads(procs)


def run_selftest(word: str, transcribe: Callable[[Path], str], match: Callable[[str], object], *,
                 make_voice: Callable[[str, Path], None] = synth, act: Callable[[str], str] | None = None,
                 folder: Path | None = None, say: Callable[[str], None] = print) -> list[Stage]:
    folder = folder or Path(tempfile.mkdtemp(prefix="ctrl-alt-speak-selftest-"))
    stages: list[Stage] = []

    def stage(name: str, work: Callable[[], tuple[bool, str]]) -> bool:
        t = time.monotonic()
        try:
            ok, detail = work()
        except Exception as exc:
            ok, detail = False, f"{type(exc).__name__}: {str(exc)[:140]}"
        stages.append(Stage(name, ok, round(time.monotonic() - t, 2), detail))
        say(f"  {'PASS' if ok else 'FAIL'}  {name:28} {stages[-1].seconds:6.2f} s  {detail}")
        return ok

    wav = folder / "sentence.wav"
    box: dict = {}

    def voice():
        make_voice(sentence(word), wav)
        return True, f'"{sentence(word)}"'

    def hear():
        box["heard"] = transcribe(wav)
        box["hit"] = match(box["heard"])
        return box["hit"] is not None, f'heard "{box["heard"]}"'

    def understand():
        command = getattr(box["hit"], "command", "") or ""
        box["command"] = command
        return WORDS in plain(command), f'command "{command}"'

    def do():
        got = act(box["command"])
        # exactly once: typing it twice is a failure, not a pass
        return plain(got) == WORDS, f'the test window holds "{got.strip()[:60]}"'

    if stage("Voice file (silent)", voice) and stage("Wake word heard", hear) and stage("Command understood", understand):
        if act is not None:
            stage("Done on screen and checked", do)
    return stages


def summary(stages: list[Stage], live: bool) -> str:
    want = 4 if live else 3
    good = sum(s.passed for s in stages)
    if good == want:
        return f"All {want} stages passed in {sum(s.seconds for s in stages):.1f} s."
    failed = next((s for s in stages if not s.passed), None)
    return f"{good} of {want} stages passed. Stopped at: {failed.name if failed else 'an earlier stage'}."
