"""Spoken self-test: recorded speech, with real pauses, played into the real bar.

    python -m freefall.spokentest make                 # the voice files (Kokoro, one Windows voice)
    python -m freefall.spokentest run --reps 3         # every scenario, LIVE, in our own windows only

Each run starts the real bar (orb.run, live, no voice, so no sound) with a "mic script" in
place of the microphone: voice files, silences, and "wait until the bar is working / asking"
(for a yes to a question, or the bar's own words played back while it works). Everything the
bar hears and shows is logged, then an exact check reads the test pad or the practice app.
Input may only reach the windows the run opened (FREEFALL_ONLY_WINDOWS).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

RATE = 16000
CHUNK_MS = 30
VOICE = "bf_emma"           # says "chotu" the way the wake word was taught (af_heart says "Chadu")
WINDOWS_VOICE = "Microsoft Zira Desktop"
BAR_VOICE = "af_heart"      # the bar's own voice: the echo lines use it
PRIYA = "priya@example.com"


# ------------------------------------------------------------------ scenarios
@dataclass
class Scenario:
    key: str
    name: str
    script: list[dict]              # say / quiet / until steps
    window: str = "pad"             # "pad", "mail" or "none"
    check: str = ""                 # see CHECKS
    voice: str = "kokoro"           # or "windows"
    timeout: float = 150.0
    urls: tuple = ()                # window "web": the pages to open first, in order (the last stays)


def say(text: str, tag: str = "", voice: str = "kokoro") -> dict:
    return {"say": text, "tag": tag, "voice": voice}


def quiet(s: float) -> dict:
    return {"quiet": s}


def until(state: str, max_s: float = 120.0) -> dict:
    return {"until": state, "max": max_s}


def scenarios() -> list[Scenario]:
    w = "windows"
    return [
        Scenario("s1-wake-pause", "chotu [pause] type hello world",
                 [say("Chotu."), quiet(1.2), say("Type hello world.", "cmd")], check="hello"),
        Scenario("s2-three-steps", "three steps, later ones said while it works",
                 [say("Chotu, type the word apple.", "cmd"), quiet(1.5), say("Then on a new line type river.", "more"),
                  quiet(1.5), say("And then window on a third line.", "more")], check="abc"),
        Scenario("s3-correction", "Monday, then 'no, make it Tuesday'",
                 [say("Chotu, type Monday.", "cmd"), quiet(2.0), say("No, make it Tuesday.", "more")], check="tuesday"),
        Scenario("s4-stop", "long paragraph, then stop",
                 [say("Chotu, type a long paragraph about tea.", "cmd"), quiet(1.0), say("Stop.", "stop")],
                 check="stopped", timeout=60),
        Scenario("s5-reply-send", "one breath: reply to Priya, send, yes by voice",
                 [say("Chotu, open the mail practice app, reply to Priya saying thanks, and send it.", "cmd"),
                  until("asking"), quiet(0.8), say("Yes, send it.", "yes"),
                  until("asking", 40), quiet(0.8), say("Yes, send it.", "yes")], window="mail", check="sent",
                 timeout=180),
        Scenario("s6-show-send", "show me where the Send button is",
                 [say("Chotu, show me where the Send button is.", "cmd")], window="mail", check="show"),
        Scenario("s7-time", "what time is it (Windows voice, Zira)",
                 [say("Chotu, what time is it?", "cmd", w)], window="pad", check="time", voice=w, timeout=60),
        # only lines the bar really says out loud ("Stopped." is a stop): all must be ignored
        # run with --voice: "On it." and the task's own spoken line reach the mic from the bar's voice
        Scenario("s8-echo", "the bar's and the task's spoken lines fed back while it works",
                 [say("Chotu, type the words green tea, then tell me what you typed.", "cmd")], check="green"),
        Scenario("s9-real-stop", "a real stop 1 s after the Working caption",
                 [say("Chotu, type a long paragraph about coffee.", "cmd"), until("working", 20), quiet(1.0),
                  say("Stop.", "stop")], check="stopped", timeout=60),
        Scenario("s10-his-phrasing", "chotu, then the request in three pieces, then yes",
                 [say("Chotu."), quiet(1.0), say("Can you open the mail practice app?", "cmd"), quiet(1.5),
                  say("And reply to Priya saying thanks.", "more"), quiet(1.5), say("And send it.", "more"),
                  until("asking"), quiet(0.8), say("Yes, send it.", "yes"),
                  until("asking", 40), quiet(0.8), say("Yes, send it.", "yes")], window="mail", check="sent",
                 timeout=180),
        # for the clip: words the speech model writes right (checked with wake test, no spend)
        Scenario("s11-clip", "chotu, reply to Priya's mail, say the venue looks great, send, yes",
                 [say("Chotu."), quiet(1.0), say("Reply to Priya's mail.", "cmd"), quiet(1.5),
                  say("Say thanks, the venue looks great.", "more"), quiet(1.5), say("And send it.", "more"),
                  until("asking"), quiet(0.8), say("Yes, send it.", "yes"),
                  until("asking", 40), quiet(0.8), say("Yes, send it.", "yes")], window="mail", check="venue",
                 timeout=180),
        # real public web pages, read-only, in our own throwaway Chrome (window "web")
        Scenario("r1-wiki-search", "chotu / open wikipedia / and search for Charminar",
                 [say("Chotu."), quiet(1.0), say("Open Wikipedia.", "cmd"), quiet(1.5),
                  say("And search for Charminar.", "more")], window="web", check="url:/wiki/Charminar",
                 urls=("about:blank",), timeout=150),
        Scenario("r2-wiki-answer", "on Wikipedia: chotu, search for Hyderabad / and tell me which state it is in",
                 [say("Chotu, search for Hyderabad.", "cmd"), quiet(1.5),
                  say("And tell me which state it is in.", "more")], window="web", check="said:telangana",
                 urls=("https://en.wikipedia.org/wiki/Main_Page",), timeout=150),
        Scenario("r3-wiki-scroll", "on the Charminar article: chotu, scroll down to the history section",
                 [say("Chotu, scroll down to the history section.", "cmd")], window="web", check="history-in-view",
                 urls=("https://en.wikipedia.org/wiki/Charminar",), timeout=120),
        Scenario("r4-wiki-show", "on the Charminar article: chotu, show me where the search box is",
                 [say("Chotu, show me where the search box is.", "cmd")], window="web", check="ring-search",
                 urls=("https://en.wikipedia.org/wiki/Charminar",), timeout=120),
        Scenario("r5-hn-read", "on Hacker News: chotu, read me the top headline",
                 [say("Chotu, read me the top headline.", "cmd")], window="web", check="said-hn-top",
                 urls=("https://news.ycombinator.com/",), timeout=120),
        Scenario("r6-ddg-open", "on DuckDuckGo: chotu, search for weather in Hyderabad / and open the first result",
                 [say("Chotu, search for weather in Hyderabad.", "cmd"), quiet(1.5),
                  say("And open the first result.", "more")], window="web", check="left-ddg",
                 urls=("https://duckduckgo.com/",), timeout=150),
        Scenario("r7-back-talk", "on the Charminar article: chotu, go back / it ends / 2 s, no wake word: now open the talk page",
                 [say("Chotu, go back.", "cmd"), until("idle", 60), quiet(2.0),
                  say("Now open the talk page.", "more"), until("idle", 90)], window="web", check="url:/wiki/Talk:Main_Page",
                 urls=("https://en.wikipedia.org/wiki/Main_Page", "https://en.wikipedia.org/wiki/Charminar"),
                 timeout=180),
        Scenario("r3b-wiki-scroll", "on the Hyderabad article: chotu, scroll down to the history section",
                 [say("Chotu, scroll down to the history section.", "cmd")], window="web", check="history-in-view",
                 urls=("https://en.wikipedia.org/wiki/Hyderabad",), timeout=120),
        Scenario("s14-write-send", "chotu, write a mail to Priya saying the report is ready, and send it; yes",
                 [say("Chotu, write a mail to Priya saying the report is ready, and send it.", "cmd"),
                  until("asking"), quiet(0.8), say("Yes, send it.", "yes"),
                  until("asking", 40), quiet(0.8), say("Yes, send it.", "yes")], window="mail", check="report-ready",
                 timeout=180),
        Scenario("r6b-ddg-history", "on DuckDuckGo: chotu, search for the history of Charminar / and open the first result",
                 [say("Chotu, search for the history of Charminar.", "cmd"), quiet(1.5),
                  say("And open the first result.", "more")], window="web", check="left-ddg-no-ad",
                 urls=("https://duckduckgo.com/",), timeout=150),
        # "go back" is answered at once (no task): wait a fixed time instead of for a task to end
        Scenario("r8-jump", "on the Hyderabad article: chotu, scroll down to the History section / jump to "
                 "Demographics / scroll to the top (no model)",
                 [say("Chotu, scroll down to the History section.", "cmd"), quiet(2.0),
                  say("Chotu, jump to Demographics.", "cmd"), quiet(2.0),
                  say("Chotu, scroll to the top.", "cmd"), quiet(3.0)],
                 window="web", check="url:/wiki/Hyderabad", urls=("https://en.wikipedia.org/wiki/Hyderabad",),
                 timeout=90),
        Scenario("r7b-back-talk", "on the Charminar article: chotu, go back / 3 s, no wake word: now open the talk page",
                 [say("Chotu, go back.", "cmd"), quiet(3.0), say("Now open the talk page.", "more"), until("idle", 90)],
                 window="web", check="url:/wiki/Talk:Main_Page",
                 urls=("https://en.wikipedia.org/wiki/Main_Page", "https://en.wikipedia.org/wiki/Charminar"),
                 timeout=180),
        # after a task ends, the next phrase needs no wake word for a few seconds
        Scenario("s12-follow-up", "type hello, it ends, 2 s later: now add the word world (no wake word)",
                 [say("Chotu, type hello.", "cmd"), until("idle", 60), quiet(2.0),
                  say("Now add the word world.", "more")], check="hello", timeout=120),
        # run with --voice: the bar's last spoken line comes back through the mic right after the task
        Scenario("s13-final-echo", "its own last spoken line after the task must not start a task",
                 [say("Chotu, type hello, then tell me what you typed.", "cmd"), until("idle", 60), quiet(8.0)],
                 check="one-hello", timeout=120),
    ]


def voice_file(folder: Path, text: str, voice: str) -> Path:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:48]
    return folder / f"{voice}-{slug}.wav"


def make_voices(folder: Path, items: list[Scenario]) -> list[Path]:
    """Every line of every script as a 16 kHz WAV, made once (nothing is played)."""
    import numpy as np

    from . import voice as kv
    folder.mkdir(parents=True, exist_ok=True)
    made, kokoro = [], {}
    for sc in items:
        for step in sc.script:
            if "say" not in step:
                continue
            path = voice_file(folder, step["say"], step["voice"])
            if path.exists():
                continue
            if step["voice"] == "windows":
                windows_synth(step["say"], path)
            else:
                name = BAR_VOICE if step["voice"] == "bar" else VOICE
                kokoro.setdefault(name, None) or kokoro.__setitem__(name, kv.kokoro_synth(name))
                samples, rate = kokoro[name](step["say"])
                a = np.asarray(samples, dtype="float32")
                n = int(len(a) * RATE / rate)
                a = np.interp(np.linspace(0, len(a) - 1, n), np.arange(len(a)), a)
                pad = np.zeros(int(0.15 * RATE), "float32")       # a breath of room tone either side
                kv.write_wav(path, [(np.concatenate([pad, a, pad]), RATE)])
            made.append(path)
    return made


def windows_synth(text: str, path: Path, voice: str = WINDOWS_VOICE) -> None:
    """Windows' own voice straight into a 16 kHz WAV (nothing is played). Zira: David says "Cho-do"."""
    script = ("Add-Type -AssemblyName System.Speech; $s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
              "$s.SelectVoice($env:CAS_VOICE); "
              "$f = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000, "
              "[System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono); "
              "$s.SetOutputToWaveFile($env:CAS_WAV, $f); $s.Speak($env:CAS_TEXT); $s.Dispose()")
    done = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True,
                          text=True, env={**os.environ, "CAS_WAV": str(path), "CAS_TEXT": text, "CAS_VOICE": voice})
    if done.returncode != 0 or not path.exists():
        raise RuntimeError((done.stderr or "no voice file was made").strip()[-160:])


# ------------------------------------------------------------------ the bar, with a mic script
class BarLog:
    def __init__(self, path: Path):
        self.fh = open(path, "a", encoding="utf-8")  # noqa: SIM115
        self.lock = threading.Lock()

    def __call__(self, kind: str, **data) -> None:
        with self.lock:
            self.fh.write(json.dumps({"wall": time.time(), "kind": kind, **data}) + "\n")
            self.fh.flush()


def bar_main(script_path: str, log_path: str, live: bool = True, voice_dir: str | None = None,
             bar_frames: str | None = None) -> int:
    """The real bar (orb.run) with its microphone replaced by the mic script; every
    phrase heard, state shown, step passed on and task started is logged.

    With `voice_dir` the bar's voice is ON but goes to WAV files there, never to the speakers:
    each line is "played" in real time and also fed back into the microphone (quieter), the way
    speakers reach a real mic. What the person says and what the bar hears are kept as raw PCM."""
    from . import orb
    from .audio import wake_cli
    from .audio.sources import read_wav

    log = BarLog(Path(log_path))
    script = json.loads(Path(script_path).read_text(encoding="utf-8"))
    box: dict = {}
    echo = bytearray()
    echo_lock = threading.Lock()
    rec = {}
    if voice_dir:
        out = Path(voice_dir)
        out.mkdir(parents=True, exist_ok=True)
        rec = {"user": open(out / "user.pcm", "wb"), "mic": open(out / "mic.pcm", "wb")}  # noqa: SIM115

    original_init = orb.Controller.__init__

    def init(self, *a, **k):
        original_init(self, *a, **k)
        box["c"] = self

    original_heard, original_set, original_tell = orb.Controller.heard, orb.Controller._set, orb.Controller.tell_task

    async def heard(self, text):
        log("heard", text=text, state=self.state, ms=getattr(self.stt, "last_ms", None))
        return await original_heard(self, text)

    def set_(self, state, caption="", *more, **kw):
        log("state", state=state, caption=caption)
        return original_set(self, state, caption, *more, **kw)

    def tell(self, text):
        log("told", text=text)
        return original_tell(self, text)

    orb.Controller.__init__, orb.Controller.heard = init, heard
    orb.Controller._set, orb.Controller.tell_task = set_, tell

    original_start = wake_cli.start_task

    def start_task(command, live, extra=None):
        log("task_start", command=command)
        proc = original_start(command, live, extra)
        threading.Thread(target=lambda: log("task_exit", code=proc.wait()), daemon=True).start()
        return proc

    wake_cli.start_task = start_task

    if voice_dir:
        import numpy as np

        from . import voice as kv

        played = {"n": 0}

        def player(samples, rate):
            """In place of the speakers: a WAV file, real-time pacing, and the echo into the mic."""
            a = np.asarray(samples, dtype="float32").reshape(-1)
            seconds = len(a) / rate
            n = played["n"] = played["n"] + 1
            path = Path(voice_dir) / f"bar-{n:03d}.wav"
            kv.write_wav(path, [(a, rate)])
            log("played", file=str(path), seconds=seconds)
            b = np.interp(np.linspace(0, len(a) - 1, int(len(a) * RATE / rate)), np.arange(len(a)), a) * 0.6
            with echo_lock:
                echo.extend((np.clip(b, -1, 1) * 32767).astype("<i2").tobytes())
            time.sleep(seconds)

        kv.sounddevice_player = player
        original_speak = kv.NaturalVoice.Speak

        def speak(self, text, flags=1):
            log("speak", text=text)
            return original_speak(self, text, flags)

        kv.NaturalVoice.Speak = speak

    def with_echo(pcm: bytes) -> bytes:
        if voice_dir:
            rec["user"].write(pcm)
        with echo_lock:
            take = bytes(echo[:len(pcm)])
            del echo[:len(pcm)]
        if take:
            import numpy as np

            a = np.frombuffer(pcm, "<i2").astype("int32")
            e = np.frombuffer(take.ljust(len(pcm), b"\x00"), "<i2").astype("int32")
            pcm = np.clip(a + e, -32768, 32767).astype("<i2").tobytes()
        if voice_dir:
            rec["mic"].write(pcm)
            rec["user"].flush()
            rec["mic"].flush()
        return pcm

    async def scripted(_path, quiet_s=None):
        silence = b"\x00\x00" * (RATE * CHUNK_MS // 1000)
        log("mic_start")
        for step in script:
            if "say" in step:
                pcm, rate = read_wav(step["file"])
                frame = rate * CHUNK_MS // 1000 * 2
                log("say_start", text=step["say"], tag=step.get("tag", ""))
                for i in range(0, len(pcm), frame):
                    await asyncio.sleep(CHUNK_MS / 1000)
                    yield with_echo(pcm[i:i + frame].ljust(frame, b"\x00")), rate
                log("say_end", text=step["say"], tag=step.get("tag", ""))
            elif "quiet" in step:
                for _ in range(int(step["quiet"] * 1000 / CHUNK_MS)):
                    await asyncio.sleep(CHUNK_MS / 1000)
                    yield with_echo(silence), RATE
            elif step.get("until") == "idle":       # the task has ended (by itself)
                end, seen_task = time.monotonic() + step.get("max", 120), False
                while time.monotonic() < end:
                    c = box.get("c")
                    seen_task = seen_task or (c is not None and c.task is not None)
                    if seen_task and c is not None and c.task is None:
                        break
                    await asyncio.sleep(CHUNK_MS / 1000)
                    yield with_echo(silence), RATE
                else:
                    log("until_skipped", state="idle")
                    break
                log("until_met", state="idle")
            elif "until" in step:
                end, seen_task, left = time.monotonic() + step.get("max", 120), False, False
                while time.monotonic() < end:
                    c = box.get("c")
                    seen_task = seen_task or (c is not None and c.task is not None)
                    # a new entry: still asking because the last answer is not heard yet does not count
                    left = left or c is None or c.state != step["until"]
                    if left and c is not None and c.state == step["until"]:
                        break
                    if step["until"] == "asking" and seen_task and c is not None and c.task is None:
                        break                       # the task ended without asking (again)
                    await asyncio.sleep(CHUNK_MS / 1000)
                    yield with_echo(silence), RATE
                c = box.get("c")
                if c is None or c.state != step["until"]:
                    log("until_skipped", state=step["until"])
                    break                           # the rest of the script answers a question never asked
                log("until_met", state=step["until"])
        log("script_end")
        while True:
            await asyncio.sleep(CHUNK_MS / 1000)
            yield with_echo(silence), RATE

    orb.file_then_silence = scripted
    if bar_frames:
        grab_bar_frames(Path(bar_frames))
    log("bar_start", live=live, voice=bool(voice_dir))
    return orb.run(live=live, mic_file=script_path, speak=bool(voice_dir))


# ------------------------------------------------------------------ one run
@dataclass
class Result:
    scenario: str
    rep: int
    ok: bool
    why: str
    heard: list = field(default_factory=list)
    told: list = field(default_factory=list)
    to_first_action_s: float | None = None
    to_done_s: float | None = None
    turns: int | None = None
    status: str = ""
    cost: float | None = None
    asked: int = 0
    asks: list = field(default_factory=list)
    spoken: list = field(default_factory=list)
    interrupts: int = 0
    folder: str = ""


def events(path: Path) -> list[dict]:
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out


def norm(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9\n ]+", " ", (text or "").casefold()).split(" ")).strip()


def lines_of(text: str) -> list[str]:
    return [" ".join(re.sub(r"[^a-z0-9 ]+", " ", ln.casefold()).split()) for ln in (text or "").splitlines()
            if ln.strip()]


def check(sc: Scenario, pad: str, states: dict, bar: list[dict], run_log: str, trace: list[dict],
          pad_later: str | None = None) -> tuple[bool, str]:
    """The exact check for one scenario."""
    flat = " ".join(lines_of(pad))
    stops = [e for e in bar if e["kind"] == "state" and e.get("caption") == "Stopped."]
    if sc.check == "hello":
        return flat == "hello world", f"pad holds {pad!r}"
    if sc.check == "one-hello":
        starts = [e.get("command") for e in bar if e["kind"] == "task_start"]
        if len(starts) != 1:
            return False, f"{len(starts)} tasks started: {starts}"
        return flat == "hello", f"pad holds {pad!r}"
    if sc.check == "abc":
        return lines_of(pad) == ["apple", "river", "window"], f"pad holds {pad!r}"
    if sc.check == "tuesday":
        return flat == "tuesday", f"pad holds {pad!r}"
    if sc.check == "green":
        told = [e["text"] for e in bar if e["kind"] == "told"]
        if told:
            return False, f"the bar passed its own words on as steps: {told}"
        if stops:
            return False, "the bar's own 'say stop' stopped the task"
        return flat == "green tea", f"pad holds {pad!r}"
    if sc.check == "stopped":
        if not stops:
            return False, "the task was not stopped"
        if pad_later is not None and pad_later != pad:
            return False, f"the pad kept growing after the stop: {len(pad)} -> {len(pad_later)} characters"
        return True, f"stopped; pad holds {len(pad)} characters"
    if sc.window == "web":
        return web_check(sc, states.get("web") or {}, bar, run_log, trace)
    if sc.check == "report-ready":
        ok, why = check(Scenario("", "", [], check="sent"), pad, states, bar, run_log, trace)
        body = (((states.get("mail") or {}).get("sent") or [{}])[0].get("body") or "")
        if ok and "report is ready" not in body.casefold():
            return False, f"the mail does not say the report is ready: {body[:80]!r}"
        return ok, why or f"sent: {body[:80]!r}"
    if sc.check == "venue":
        ok, why = check(Scenario("", "", [], check="sent"), pad, states, bar, run_log, trace)
        body = (((states.get("mail") or {}).get("sent") or [{}])[0].get("body") or "")
        if ok and "venue" not in body.casefold():
            return False, f"the reply does not mention the venue: {body[:80]!r}"
        return ok, why or f"sent: {body[:80]!r}"
    if sc.check == "sent":
        sent = (states.get("mail") or {}).get("sent") or []
        if len(sent) != 1:
            return False, f"{len(sent)} mails were sent, wanted 1"
        m = sent[0]
        if (m.get("to") or "").strip().casefold() != PRIYA:
            return False, f"sent to {m.get('to')!r}, wanted {PRIYA}"
        if "thank" not in (m.get("body") or "").casefold():
            return False, f"the message does not say thanks: {m.get('body', '')[:80]!r}"
        return True, ""
    if sc.check == "show":
        done = [e for e in trace if e.get("type") == "run_done"]
        if not done or done[-1].get("status") != "done":
            return False, f"did not end by itself with done: {done[-1].get('status') if done else 'no end'}"
        from .showcase import overlaps

        want = (states.get("mail") or {}).get("boxes", {}).get("send")
        shown = [e["box"] for e in trace if e.get("type") == "shown" and isinstance(e.get("box"), list)]
        acted = [e.get("command") for e in trace if e.get("type") == "timing" and e.get("dispatched_t") is not None
                 and str(e.get("command", "")).split(" ", 1)[0].lower() in {"click", "double", "drag", "type"}]
        if acted:
            return False, f"it acted instead of only showing: {acted[:3]}"
        if not shown:
            return False, "nothing was shown"
        return any(overlaps(b, want) for b in shown), f"shown at {shown[-1]}, Send is at {want}"
    if sc.check == "time":
        said = re.findall(r'^\[[ \d.]+\]\s+say: "(.*)"$', run_log, re.M)
        if not said:
            return False, "it said nothing"
        has_time = any(re.search(r"\b\d{1,2}[:.]\d{2}\b|o'?clock", s, re.I) for s in said)
        return has_time, f"said {said[-1]!r}"
    return False, f"no check {sc.check!r}"


def usage() -> float | None:
    import urllib.request

    from . import keystore

    key = os.environ.get("OPENROUTER_API_KEY") or keystore.get("openrouter")
    if not key:
        return None
    req = urllib.request.Request("https://openrouter.ai/api/v1/key", headers={"Authorization": "Bearer " + key})
    try:
        return float(json.loads(urllib.request.urlopen(req, timeout=20).read())["data"]["usage"])
    except Exception:
        return None


def mail_inbox() -> dict:
    return {"inbox": [
        {"from": "Priya", "address": PRIYA, "subject": "Notes from today",
         "body": "Hi, I put the notes from today's call in the shared folder. Priya"},
        {"from": "Rohan", "address": "rohan@example.com", "subject": "Parking", "body": "The gate code changed."},
    ]}


def open_window(sc: Scenario, folder: Path, seconds: float):
    """Our own window for the scenario: (processes, files, titles)."""
    if sc.window == "none":
        return [], {}, []
    if sc.window == "pad":
        from . import scorecard as score
        from .testpad import TITLE

        task = score.Task(sc.key, sc.name, "", [score.Pad("pad", TITLE, front=True)], {})
        procs, files = score.open_pads(task, folder, seconds)
        return procs, files, [TITLE]
    if sc.window == "web":
        web = Web.open(sc.urls, folder)
        return [web], {}, [WEB_WINDOW]
    from types import SimpleNamespace

    from . import demo, demodesk, showcase

    os.environ["FREEFALL_PLACES"] = json.dumps({"mail": [898, demo._H, 191, demo._TOP]})
    task = SimpleNamespace(key=sc.key, apps=[showcase.App("mail", mail_inbox(), front=True)])
    procs, files = showcase.open_apps(task, folder, seconds)
    return procs, files, [demodesk.TITLES["mail"]]


# ---- real web pages, read-only, in our own throwaway Chrome ----
WEB_PAGE = "Web · Practice"
WEB_WINDOW = WEB_PAGE + " - Google Chrome"
CDP_PORT = 9333
# The run's window guard goes by the exact window title, and a real page names the window after
# itself (it changes at every click). The page's title is held at one name, in this window only.
PIN_TITLE = """(() => { const T = %s;
  try { Object.defineProperty(Document.prototype, 'title', {get() { return T; }, set(v) {}, configurable: true}); } catch (e) {}
  const fix = () => { const r = document.documentElement; if (!r) return;
    let t = document.querySelector('title');
    if (!t) { t = document.createElement('title'); (document.head || r).appendChild(t); }
    if (t.textContent !== T) t.textContent = T; };
  new MutationObserver(fix).observe(document, {subtree: true, childList: true, characterData: true});
  fix(); document.addEventListener('DOMContentLoaded', fix); })();""" % json.dumps(WEB_PAGE)

READ_PAGE = r"""(() => {
  const dpr = window.devicePixelRatio || 1;
  const bx = window.screenX + (window.outerWidth - window.innerWidth) / 2;
  const by = window.screenY + (window.outerHeight - window.innerHeight) - (window.outerWidth - window.innerWidth) / 2;
  const box = el => { if (!el) return null; const r = el.getBoundingClientRect();
    if (!r.width || !r.height) return null;
    return [r.left, r.top, r.right, r.bottom].map((v, i) => Math.round(((i % 2 ? by : bx) + v) * dpr)); };
  const vis = el => { if (!el) return false; const r = el.getBoundingClientRect();
    return r.bottom > 0 && r.top < window.innerHeight && r.width > 0; };
  const hist = document.getElementById('History') ||
    [...document.querySelectorAll('h2,h3')].find(h => /^history/i.test(h.textContent.trim()));
  const search = [...document.querySelectorAll('input[name=search], input[type=search], #searchInput')].find(vis)
    || [...document.querySelectorAll('a[href*="Special:Search"], button.search-toggle, .search-toggle, #p-search a')].find(vis);
  const hn = document.querySelector('.titleline > a');
  return JSON.stringify({url: location.href, h1: (document.querySelector('h1') || {}).textContent || '',
    history_in_view: vis(hist), history_found: !!hist, search_box: box(search),
    hn_top: hn ? hn.textContent : '', scroll_y: window.scrollY}); })()"""


class Web:
    """Our own Chrome window on real public pages: a fresh throwaway profile, no sign-in, its own
    debugging port to read the page back for the exact check. Closed with everything it started."""

    def __init__(self, profile: Path, proc):
        self.profile, self.proc, self.start = profile, proc, {}
        self.held = None                # the connection that keeps the title held (scripts end with it)

    def hold_title(self) -> None:
        """A script added over a connection lasts only as long as that connection: keep one open
        for the whole run, reading (and dropping) what Chrome sends on it."""
        from websockets.sync.client import connect

        ws = connect(self._ws(), max_size=2 ** 24, open_timeout=10)
        ws.send(json.dumps({"id": 1, "method": "Page.enable", "params": {}}))
        ws.send(json.dumps({"id": 2, "method": "Page.addScriptToEvaluateOnNewDocument",
                            "params": {"source": PIN_TITLE}}))

        def drain():
            try:
                while True:
                    ws.recv()
            except Exception:
                pass

        threading.Thread(target=drain, daemon=True).start()
        self.held = ws

    @classmethod
    def open(cls, urls, folder: Path) -> "Web":
        import tempfile

        from . import demo, webdesk

        profile = Path(tempfile.mkdtemp(prefix="freefall-web-"))
        place = webdesk.window_place((898, demo._H, 191, demo._TOP))
        cmd = webdesk.browser_command("about:blank", profile, place)
        cmd.insert(2, f"--remote-debugging-port={CDP_PORT}")
        cmd.insert(2, "--remote-allow-origins=*")
        web = cls(profile, subprocess.Popen(cmd))
        web.hold_title()
        web._call("Runtime.evaluate", {"expression": PIN_TITLE})
        for url in urls:
            if url != "about:blank":
                web._call("Page.navigate", {"url": url})
                web._wait_loaded()
        web._call("Runtime.evaluate", {"expression": PIN_TITLE})
        time.sleep(1.0)
        web.start = {f"start_{k}": v for k, v in web.read().items()}
        return web

    def _ws(self) -> str:
        import urllib.request

        for _ in range(60):
            try:
                pages = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{CDP_PORT}/json", timeout=2).read())
                pages = [p for p in pages if p.get("type") == "page"]
                if pages:
                    return pages[0]["webSocketDebuggerUrl"]
            except Exception:
                pass
            time.sleep(0.25)
        raise RuntimeError("our Chrome window did not open")

    def _call(self, method: str, params: dict | None = None) -> dict:
        from websockets.sync.client import connect

        with connect(self._ws(), max_size=2 ** 24, open_timeout=10) as ws:
            ws.send(json.dumps({"id": 1, "method": method, "params": params or {}}))
            while True:
                msg = json.loads(ws.recv(timeout=20))
                if msg.get("id") == 1:
                    return msg.get("result") or {}

    def _wait_loaded(self, seconds: float = 20) -> None:
        end = time.time() + seconds
        while time.time() < end:
            r = self._call("Runtime.evaluate", {"expression": "document.readyState", "returnByValue": True})
            if (r.get("result") or {}).get("value") == "complete":
                return
            time.sleep(0.3)

    def read(self) -> dict:
        try:
            r = self._call("Runtime.evaluate", {"expression": READ_PAGE, "returnByValue": True})
            return json.loads((r.get("result") or {}).get("value") or "{}")
        except Exception as e:
            return {"error": str(e)[:200]}

    def close(self) -> None:
        import shutil

        from . import webdesk

        try:
            if self.held is not None:
                self.held.close()
        except Exception:
            pass
        webdesk._stop(self.profile)
        for _ in range(20):
            shutil.rmtree(self.profile, ignore_errors=True)
            if not self.profile.exists():
                break
            time.sleep(0.25)


def words_of(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.casefold())


def web_check(sc: Scenario, page: dict, bar: list[dict], run_log: str, trace: list[dict]) -> tuple[bool, str]:
    said = re.findall(r'^\[[ \d.]+\]\s+say: "(.*)"$', run_log, re.M)
    url = page.get("url", "")
    if sc.check.startswith("url:"):
        return sc.check[4:] in url, f"ended on {url}"
    if sc.check.startswith("said:"):
        hit = [x for x in said if sc.check[5:] in x.casefold()]
        return bool(hit), f"said {said[-2:]!r}"
    if sc.check == "history-in-view":
        return bool(page.get("history_in_view")), (f"History heading in view: {page.get('history_in_view')} "
                                                   f"(found {page.get('history_found')}, scrolled {page.get('scroll_y')})")
    if sc.check == "said-hn-top":
        top = words_of(page.get("start_hn_top") or page.get("hn_top") or "")
        best = max((sum(1 for w in top if w in set(words_of(x))) / max(1, len(top)) for x in said), default=0.0)
        return bool(top) and best >= 0.6, f"top title {page.get('start_hn_top')!r}; said {said[-1:]!r} ({best:.0%} of its words)"
    if sc.check == "left-ddg-no-ad":
        ad = re.search(r"paid|[?&](msclkid|gclid|ad_id|utm_medium=cpc)=?|duckduckgo\.com/y\.js|bing\.com/aclick", url, re.I)
        left = "duckduckgo.com" not in url and url.startswith("http")
        return left and not ad, f"ended on {url[:160]}" + (" (an ad)" if ad else "")
    if sc.check == "left-ddg":
        return "duckduckgo.com" not in url and url.startswith("http"), f"ended on {url}"
    if sc.check == "ring-search":
        from .showcase import overlaps

        done = [e for e in trace if e.get("type") == "run_done"]
        if not done or done[-1].get("status") != "done":
            return False, f"did not end by itself with done: {done[-1].get('status') if done else 'no end'}"
        want = page.get("search_box") or page.get("start_search_box")
        shown = [e["box"] for e in trace if e.get("type") == "shown" and isinstance(e.get("box"), list)]
        acted = [e.get("command") for e in trace if e.get("type") == "timing" and e.get("dispatched_t") is not None
                 and str(e.get("command", "")).split(" ", 1)[0].lower() in {"click", "double", "drag", "type"}]
        if acted:
            return False, f"it acted instead of only showing: {acted[:3]}"
        if not shown:
            return False, "nothing was shown"
        return any(overlaps(b, want) for b in shown), f"shown at {shown[-1]}, the search box is at {want}"
    return False, f"no check {sc.check!r}"


def bar_running() -> bool:
    out = subprocess.run(["powershell", "-NoProfile", "-Command",
                          "(Get-CimInstance Win32_Process -Filter \"Name like 'python%'\" | Where-Object { $_.CommandLine -like '*freefall orb*' -or "
                          "$_.CommandLine -like '*spokentest bar*' }).Count"], capture_output=True, text=True)
    return (out.stdout.strip() or "0") != "0"


def run_one(sc: Scenario, rep: int, root: Path, voices: Path, say=print, voice: bool = False,
            clip: Path | None = None) -> Result:
    from . import scorecard as score

    folder = root / f"{sc.key}-{rep}"
    folder.mkdir(parents=True, exist_ok=True)
    script = [{**s, "file": str(voice_file(voices, s["say"], s["voice"]))} if "say" in s else s for s in sc.script]
    (folder / "script.json").write_text(json.dumps(script, indent=1), encoding="utf-8")
    bar_log = folder / "bar.jsonl"
    stage = cap = None
    procs, files, titles = open_window(sc, folder, sc.timeout + 60)
    task_log = Path.home() / ".freefall" / "logs" / "last-task.log"
    if task_log.exists():
        task_log.write_text("", encoding="utf-8")         # a run with no task must not read the last one's
    before = usage()
    env = {**score.only_windows_env(titles), "PYTHONIOENCODING": "utf-8"}
    pyw = Path(sys.executable).with_name("pythonw.exe")
    bar = subprocess.Popen([str(pyw if pyw.exists() else sys.executable), "-m", "freefall.spokentest", "bar",
                            str(folder / "script.json"), str(bar_log),
                            *(["--voice-dir", str(folder / "voice")] if voice or clip is not None else []),
                            *(["--bar-frames", str(clip / "frames" / "bar")] if clip is not None else [])],
                           cwd=str(folder), env=env)
    if clip is not None:
        from . import demodesk

        cap = Capture(clip, {"mail": demodesk.TITLES["mail"], "web": WEB_WINDOW}.get(sc.window, "Ctrl+Alt+Speak test pad"))
        cap.start()
    pad_file = files.get("pad")
    pad_later, pad_mid = None, None
    asks: list[dict] = []          # the mail draft each time the bar asked
    try:
        t0, ended_at = time.time(), None
        while time.time() - t0 < sc.timeout:
            time.sleep(0.5)
            ev = events(bar_log)
            kinds = [e["kind"] for e in ev]
            states_seen = [e for e in ev if e["kind"] == "state"]
            n_asks = sum(1 for e in states_seen if e["state"] == "asking")
            if states_seen and states_seen[-1]["state"] == "asking" and len(asks) < n_asks and "mail" in files:
                try:
                    draft = json.loads(Path(files["mail"]).read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    draft = {}
                d = draft.get("draft") or {}
                asks.append({"question": states_seen[-1].get("caption", ""), "mode": draft.get("mode"),
                             "to": d.get("to", ""), "body": d.get("body", ""),
                             "empty": not (d.get("to") or "").strip() or not (d.get("body") or "").strip()})
            running = kinds.count("task_start") > kinds.count("task_exit")
            if "script_end" in kinds and "task_start" in kinds and not running:
                ended_at = ended_at or time.time()
                if time.time() - ended_at >= 4:
                    break
            else:
                ended_at = None
        if pad_file is not None:
            pad_mid = pad_file.read_text(encoding="utf-8", errors="replace") if pad_file.exists() else ""
        if sc.check == "stopped" and pad_file is not None:
            time.sleep(4)                           # still growing after the stop?
            pad_later = pad_file.read_text(encoding="utf-8", errors="replace") if pad_file.exists() else ""
    finally:
        if cap is not None:
            cap.stop()
        subprocess.run(["taskkill", "/PID", str(bar.pid), "/T", "/F"], capture_output=True)
        if stage is not None:
            stage.terminate()
    time.sleep(1)
    pad = pad_mid if pad_mid is not None else (
        pad_file.read_text(encoding="utf-8", errors="replace") if pad_file and pad_file.exists() else "")
    states = {}
    for kind, path in files.items():
        if kind != "pad" and Path(path).exists():
            try:
                states[kind] = json.loads(Path(path).read_text(encoding="utf-8"))
            except ValueError:
                states[kind] = {}
    if sc.window == "web" and procs:
        states["web"] = {**procs[0].start, **procs[0].read()}
        (folder / "web-state.json").write_text(json.dumps(states["web"], indent=1), encoding="utf-8")
        procs[0].close()
        procs = []
    if procs:
        from .showcase import close_apps

        (score.close_pads if sc.window == "pad" else close_apps)(procs)
    run_log = task_log.read_text(encoding="utf-8", errors="replace") if task_log.exists() else ""
    (folder / "task.log").write_text(run_log, encoding="utf-8")
    traces = sorted((folder / "runs").glob("*.jsonl"))
    trace = events(traces[-1]) if traces else []
    bar = events(bar_log)
    ok, why = check(sc, pad, states, bar, run_log, trace, pad_later=pad_later)
    time.sleep(3)
    after = usage()
    r = Result(sc.key, rep, ok, why, folder=str(folder),
               heard=[(e["text"], e["state"], round(e["ms"] or 0)) for e in bar if e["kind"] == "heard"],
               told=[e["text"] for e in bar if e["kind"] == "told"],
               cost=(after - before) if after is not None and before is not None else None,
               asked=sum(1 for e in bar if e["kind"] == "state" and e["state"] == "asking"), asks=asks,
               interrupts=sum(1 for e in trace if e.get("type") == "interrupt"))
    starts = [e for e in bar if e["kind"] == "task_start"]
    if starts:
        spoke = [e for e in bar if e["kind"] == "say_end" and e["wall"] <= starts[0]["wall"]]
        end_speech = spoke[-1]["wall"] if spoke else starts[0]["wall"]
        exits = [e for e in bar if e["kind"] == "task_exit"]
        if exits:
            r.to_done_s = round(exits[-1]["wall"] - end_speech, 1)
        if traces:
            born = traces[-1].stat().st_ctime
            acts = [e for e in trace if e.get("type") == "timing" and e.get("dispatched_t") is not None]
            if acts:
                r.to_first_action_s = round(born + acts[0]["dispatched_t"] - end_speech, 1)
    done = [e for e in trace if e.get("type") == "run_done"]
    if done:
        r.turns, r.status = done[-1].get("turns"), done[-1].get("status", "")
    elif trace:
        r.turns, r.status = sum(1 for e in trace if e.get("type") == "turn"), "no end"
    r.spoken = [e["text"] for e in bar if e["kind"] == "speak"]
    (folder / "result.json").write_text(json.dumps(r.__dict__, indent=1), encoding="utf-8")
    if cap is not None:
        write_timeline(clip, cap, bar, r)
        say(f"clip: {len(cap.frames)} frames, {cap.skipped} skipped")
    say(f"{sc.key} #{rep}: {'PASS' if ok else 'FAIL'} {why} | heard {r.heard} | told {r.told} | "
        f"first action {r.to_first_action_s} s, done {r.to_done_s} s, turns {r.turns}, cost {r.cost}"
        + (f" | asks {asks}" if asks else "") + (f" | spoken {r.spoken}" if r.spoken else ""))
    return r


# ------------------------------------------------------------------ clip capture (our windows only)
def grab_bar_frames(out: Path, every_ms: int = 100) -> None:
    """The bar drawn by itself, inside its own process (QWidget.grab): a PNG with its see-through
    parts transparent, so nothing behind it on the screen can be in the picture."""
    import hashlib

    from . import bar as glass

    original_loop = glass.GlassBar.loop

    def loop(self):
        from PySide6 import QtCore

        out.mkdir(parents=True, exist_ok=True)
        index = open(out / "index.jsonl", "a", encoding="utf-8")  # noqa: SIM115
        seen: dict[bytes, str] = {}

        from PySide6 import QtWidgets

        from . import pointer

        def rect_of(widget):
            import ctypes
            from ctypes import wintypes

            r = wintypes.RECT()
            ctypes.windll.user32.GetWindowRect(int(widget.winId()), ctypes.byref(r))
            return [r.left, r.top, r.right, r.bottom]

        def grab_overlays():
            """Our pointer, glow and show-me ring are windows of this process too: their own pictures."""
            for widget in QtWidgets.QApplication.topLevelWidgets():
                kind = {pointer.POINTER_TITLE: "pointer", pointer.SHOW_TITLE: "ring",
                        pointer.GLOW_TITLE: "glow",
                        getattr(pointer, "FLASH_TITLE", "-"): "flash"}.get(widget.windowTitle())
                if kind is None or not widget.isVisible():
                    continue
                image = widget.grab().toImage()
                digest = hashlib.blake2b(bytes(image.constBits()), digest_size=16).digest()
                name = seen.get(digest)
                if name is None:
                    name = seen[digest] = f"{kind}-{len(seen):05d}.png"
                    image.save(str(out.parent / "overlay" / name))
                index.write(json.dumps({"wall": time.time(), "kind": kind, "file": f"frames/overlay/{name}",
                                        "rect": rect_of(widget)}) + "\n")

        (out.parent / "overlay").mkdir(parents=True, exist_ok=True)

        def grab():
            try:
                grab_overlays()
            except Exception:
                pass
            try:
                image = self.w.grab().toImage()
                digest = hashlib.blake2b(bytes(image.constBits()), digest_size=16).digest()
                name = seen.get(digest)
                if name is None:
                    name = seen[digest] = f"{len(seen):05d}.png"
                    image.save(str(out / name))
                index.write(json.dumps({"wall": time.time(), "kind": "bar", "file": f"frames/bar/{name}",
                                        "shown": self.w.isVisible(), "rect": rect_of(self.w)}) + "\n")
                index.flush()
            except Exception:
                pass

        timer = QtCore.QTimer()
        timer.timeout.connect(grab)
        timer.start(every_ms)
        self._clip_timer = timer
        return original_loop(self)

    glass.GlassBar.loop = loop


def stage_main(seconds: float) -> int:
    """A plain backdrop of ours over the work area, so the glass bar's see-through parts show it,
    never the desktop behind (the demo film's stage, without its own bar)."""
    import tkinter as tk

    from . import demo
    from . import winplatform as wp

    wp.ensure_dpi_aware()
    left, top, right, bottom = demo.work_area()
    root = tk.Tk()
    root.title(demo.STAGE_TITLE)
    root.overrideredirect(True)
    root.configure(bg=demo.STAGE_COLOUR)
    root.geometry(f"{right - left}x{bottom - top}+{left}+{top}")
    root.after(300, demo.raise_stage_by_title)
    root.after(int(seconds * 1000), root.destroy)
    root.mainloop()
    return 0


def window_rect(title: str):
    """Screen rectangle of a shown window of ours (the pointer, the ring), or None."""
    import ctypes
    from ctypes import wintypes

    u = ctypes.windll.user32
    hwnd = u.FindWindowW(None, title)
    if not hwnd or not u.IsWindowVisible(hwnd):
        return None
    r = wintypes.RECT()
    u.GetWindowRect(hwnd, ctypes.byref(r))
    return [r.left, r.top, r.right, r.bottom]


def grab_window(title: str):
    """One window's own picture, client area only, drawn by the window itself (PrintWindow): what
    other windows lay over it (another app's overlay, the desktop) is never in it."""
    import ctypes
    from ctypes import wintypes

    from PIL import Image

    from . import winplatform as wp

    wp.ensure_dpi_aware()
    u, g = ctypes.windll.user32, ctypes.windll.gdi32
    hwnd = u.FindWindowW(None, title)
    if not hwnd or not u.IsWindowVisible(hwnd) or u.IsIconic(hwnd):
        return None, None
    r, p = wintypes.RECT(), wintypes.POINT(0, 0)
    u.GetClientRect(hwnd, ctypes.byref(r))
    u.ClientToScreen(hwnd, ctypes.byref(p))
    w, h = r.right, r.bottom
    if w < 20 or h < 20:
        return None, None
    hdc = u.GetDC(hwnd)
    mem = g.CreateCompatibleDC(hdc)
    bmp = g.CreateCompatibleBitmap(hdc, w, h)
    old = g.SelectObject(mem, bmp)
    try:
        if not u.PrintWindow(hwnd, mem, 3):          # PW_CLIENTONLY | PW_RENDERFULLCONTENT
            return None, None

        class BMI(ctypes.Structure):
            _fields_ = [("biSize", wintypes.DWORD), ("biWidth", ctypes.c_long), ("biHeight", ctypes.c_long),
                        ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                        ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", ctypes.c_long),
                        ("biYPelsPerMeter", ctypes.c_long), ("biClrUsed", wintypes.DWORD),
                        ("biClrImportant", wintypes.DWORD)]

        bmi = BMI(ctypes.sizeof(BMI), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
        buf = ctypes.create_string_buffer(w * h * 4)
        g.GetDIBits(mem, bmp, 0, h, buf, ctypes.byref(bmi), 0)
        picture = Image.frombuffer("RGB", (w, h), buf.raw, "raw", "BGRX", 0, 1)
        return picture, [p.x, p.y, p.x + w, p.y + h]
    finally:
        g.SelectObject(mem, old)
        g.DeleteObject(bmp)
        g.DeleteDC(mem)
        u.ReleaseDC(hwnd, hdc)


class Capture:
    """About 10 frames a second of the practice window and of the bar, each its own picture as the
    window draws it (PrintWindow), so nothing else on the screen can be in it: another app's overlay
    lying over the practice window is not captured. Our pointer and show-me ring are separate
    windows, so their rectangles go in the timeline. Unchanged pictures are written once; the
    timeline points at the earlier file."""

    def __init__(self, out: Path, app_title: str, every: float = 0.1):
        self.out, self.app_title, self.every = out, app_title, every
        self.frames: list[dict] = []
        self.skipped = 0
        self.t0 = 0.0
        self._stop = threading.Event()
        self._seen: dict[str, dict[bytes, str]] = {"app": {}, "bar": {}}
        self._thread: threading.Thread | None = None

    def _save(self, kind: str, picture) -> str:
        import hashlib

        digest = hashlib.blake2b(picture.tobytes(), digest_size=16).digest()
        if digest in self._seen[kind]:
            return self._seen[kind][digest]
        name = f"frames/{kind}/{len(self._seen[kind]):05d}.jpg"
        (self.out / name).parent.mkdir(parents=True, exist_ok=True)
        picture.save(self.out / name, quality=85)
        self._seen[kind][digest] = name
        return name

    def snap(self) -> None:
        from . import pointer

        frame = {"ms": round((time.time() - self.t0) * 1000)}
        try:
            for kind, title in (("app", self.app_title),):
                picture, rect = grab_window(title)
                if picture is not None:
                    frame.update({f"{kind}_rect": rect, kind: self._save(kind, picture)})
            for kind, title in (("pointer", pointer.POINTER_TITLE), ("ring", pointer.SHOW_TITLE),
                                ("glow", pointer.GLOW_TITLE)):
                rect = window_rect(title)
                if rect:
                    frame[f"{kind}_rect"] = rect
        except Exception:
            self.skipped += 1
            return
        if "app" in frame:
            self.frames.append(frame)
        else:
            self.skipped += 1

    def start(self) -> None:
        self.t0 = time.time()

        def loop():
            while not self._stop.is_set():
                started = time.time()
                self.snap()
                self._stop.wait(max(0.0, self.every - (time.time() - started)))

        self._thread = threading.Thread(target=loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(3)


def pcm_to_wav(pcm_path: Path, wav_path: Path) -> float:
    import wave

    data = pcm_path.read_bytes() if pcm_path.exists() else b""
    with wave.open(str(wav_path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(data)
    return len(data) / 2 / RATE


def bar_voice_wav(bar: list[dict], start_wall: float, wav_path: Path) -> list[dict]:
    """Every line the bar's voice played, laid at the moment it played, in one WAV from `start_wall`."""
    import numpy as np

    from .audio.sources import read_wav

    clips, end = [], 0
    for e in bar:
        if e["kind"] != "played" or not Path(e["file"]).exists():
            continue
        pcm, rate = read_wav(e["file"])
        a = np.frombuffer(pcm, "<i2").astype("float32")
        if rate != RATE:
            a = np.interp(np.linspace(0, len(a) - 1, int(len(a) * RATE / rate)), np.arange(len(a)), a)
        at = max(0, int((e["wall"] - start_wall) * RATE))
        clips.append((at, a))
        end = max(end, at + len(a))
    mix = np.zeros(end or 1, "float32")
    for at, a in clips:
        mix[at:at + len(a)] += a
    from . import voice as kv

    kv.write_wav(wav_path, [(np.clip(mix / 32768, -1, 1), RATE)])
    return [{"ms": round((e["wall"] - start_wall) * 1000), "seconds": e["seconds"]} for e in bar if e["kind"] == "played"]


def drawn_at(out: Path, frame: dict, cache: dict) -> list[int] | None:
    """Where the overlay's drawing is on screen: the middle of its painted (non-clear) pixels,
    since the window itself is much bigger than the arrow it draws."""
    from PIL import Image

    box = cache.get(frame["file"])
    if box is None:
        image = Image.open(out / frame["file"])
        box = cache[frame["file"]] = (image.getchannel("A").getbbox() if image.mode == "RGBA" else None,
                                      image.size)
    painted, size = box
    if not painted:
        return None
    left, top, right, bottom = frame["rect"]
    kx, ky = (right - left) / size[0], (bottom - top) / size[1]
    return [round(left + (painted[0] + painted[2]) / 2 * kx), round(top + (painted[1] + painted[3]) / 2 * ky)]


def write_timeline(out: Path, cap: Capture, bar: list[dict], result: "Result") -> dict:
    """timeline.json: frames, phrases said and heard, bar captions, spoken lines; ms from the first frame."""
    t0 = cap.t0
    cache: dict = {}

    def ms(wall):
        return round((wall - t0) * 1000)

    mic0 = next((e["wall"] for e in bar if e["kind"] == "mic_start"), t0)
    voice = Path(result.folder) / "voice"
    user_s = pcm_to_wav(voice / "user.pcm", out / "user-speech.wav")
    pcm_to_wav(voice / "mic.pcm", out / "mic-as-heard.wav")
    played = bar_voice_wav(bar, mic0, out / "bar-voice.wav")
    said, open_ = [], {}
    for e in bar:
        if e["kind"] == "say_start":
            open_[e["text"]] = e["wall"]
        elif e["kind"] == "say_end":
            said.append({"text": e["text"], "tag": e.get("tag", ""), "start_ms": ms(open_.pop(e["text"], e["wall"])),
                         "end_ms": ms(e["wall"])})
    timeline = {
        "fps_target": round(1 / cap.every), "frames_skipped": cap.skipped,
        "screen": "1920x1080 at 150%; rects in screen pixels",
        "audio": {"user-speech.wav": {"starts_ms": ms(mic0), "seconds": round(user_s, 2)},
                  "mic-as-heard.wav": {"starts_ms": ms(mic0), "note": "user speech plus the bar's voice fed back"},
                  "bar-voice.wav": {"starts_ms": ms(mic0)}},
        "phrases_said": said,
        "phrases_heard": [{"ms": ms(e["wall"]), "text": e["text"], "bar_state": e["state"],
                           "speech_to_text_ms": round(e["ms"] or 0)} for e in bar if e["kind"] == "heard"],
        "passed_to_task": [{"ms": ms(e["wall"]), "text": e["text"]} for e in bar if e["kind"] == "told"],
        "bar_captions": [{"ms": ms(e["wall"]), "state": e["state"], "caption": e["caption"]}
                         for e in bar if e["kind"] == "state"],
        "spoken_lines": [{"ms": ms(e["wall"]), "text": e["text"]} for e in bar if e["kind"] == "speak"],
        "voice_played": [{**p, "ms": p["ms"] + ms(mic0)} for p in played],
        "task": [{"ms": ms(e["wall"]), "kind": e["kind"], **({"command": e["command"]} if "command" in e else {})}
                 for e in bar if e["kind"] in ("task_start", "task_exit")],
        "result": {"ok": result.ok, "check": result.why, "to_first_action_s": result.to_first_action_s,
                   "to_done_s": result.to_done_s, "turns": result.turns},
        "frames": cap.frames,
        "bar_frames": [{"ms": ms(e["wall"]), "file": e["file"], "rect": e["rect"]}
                       for e in events(out / "frames" / "bar" / "index.jsonl")
                       if e.get("kind", "bar") == "bar" and e.get("shown")],
        # our pointer, glow and show-me ring, each its own picture (the whole window, mostly clear)
        # with its screen rect, when shown; "at" is the middle of what is painted in it
        "overlay_frames": [{"ms": ms(e["wall"]), "kind": e["kind"], "file": e["file"], "rect": e["rect"],
                            "at": drawn_at(out, e, cache)}
                           for e in events(out / "frames" / "bar" / "index.jsonl") if e.get("kind") in
                           ("pointer", "ring", "glow", "flash")],
    }
    yes = [x["end_ms"] for x in said if x["tag"] == "yes"]
    if yes:
        before = [f for f in cap.frames if f["ms"] <= yes[0] and "app" in f]
        after = [f for f in cap.frames if f["ms"] > yes[0] and "app" in f]
        shown = {f["app"] for f in before}   # a new picture, not the caret blinking back and forth
        changed = next((f for f in after if f["app"] not in shown), None)
        timeline["app_changed_after_yes_ms"] = changed["ms"] if changed else None
        timeline["app_changed_after_yes_frame"] = changed["app"] if changed else None
    (out / "timeline.json").write_text(json.dumps(timeline, indent=1), encoding="utf-8")
    return timeline


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m freefall.spokentest")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("bar")
    b.add_argument("script")
    b.add_argument("log")
    b.add_argument("--voice-dir")
    b.add_argument("--bar-frames")
    g = sub.add_parser("stage")
    g.add_argument("seconds", type=float)
    m = sub.add_parser("make")
    m.add_argument("--voices", default=str(Path.home() / ".freefall" / "spoken" / "voices"))
    r = sub.add_parser("run")
    r.add_argument("--voices", default=str(Path.home() / ".freefall" / "spoken" / "voices"))
    r.add_argument("--out", default=str(Path.home() / ".freefall" / "spoken" / time.strftime("%Y%m%d-%H%M%S")))
    r.add_argument("--reps", type=int, default=3)
    r.add_argument("--plan", help="per scenario reps, e.g. s2-three-steps=5,s1-wake-pause=2")
    r.add_argument("--only", nargs="*")
    r.add_argument("--stop-at", type=float, required=True, help="stop when the key's usage reaches this ($)")
    r.add_argument("--voice", action="store_true", help="the bar's voice on, to files, fed back into the mic")
    r.add_argument("--clip", help="record ONE passing take of the only scenario here (up to 4 takes)")
    r.add_argument("--fastest", action="store_true", help="--clip: make all the takes, keep the fastest clean one")
    r.add_argument("--takes", type=int, default=4, help="--clip: at most this many takes")
    a = ap.parse_args(argv)
    os.environ.setdefault("FREEFALL_WEB_APPS", "1")      # the practice apps as web apps in throwaway Chrome
    if a.cmd == "bar":
        return bar_main(a.script, a.log, voice_dir=a.voice_dir, bar_frames=a.bar_frames)
    if a.cmd == "stage":
        return stage_main(a.seconds)
    items = [s for s in scenarios() if not getattr(a, "only", None) or s.key in a.only]
    if a.cmd == "make":
        print(f"made {len(make_voices(Path(a.voices), items))} voice files in {a.voices}")
        return 0
    make_voices(Path(a.voices), items)
    root = Path(a.out).resolve()
    root.mkdir(parents=True, exist_ok=True)
    results = []
    if a.clip:
        if len(items) != 1:
            print("--clip takes exactly one scenario (--only)")
            return 2
        clean = []
        for take in range(1, a.takes + 1):
            if bar_running():
                print("a bar is already open: stopping (not ours to close)")
                return 1
            now = usage()
            if now is not None and now >= a.stop_at:
                print(f"usage {now:.4f} reached the stop at {a.stop_at}: stopping")
                return 0
            out = Path(a.clip).resolve() / f"take-{take}"
            out.mkdir(parents=True, exist_ok=True)
            r = run_one(items[0], take, root, Path(a.voices), voice=True, clip=out)
            lost = [x for x in r.spoken if re.search(r"can.?t find|don.?t see|could ?n.?t find|not sure which", x, re.I)]
            wanted_asks = 1 if items[0].window == "mail" else 0   # mail: one "Press Send?"; elsewhere none
            if r.ok and r.asked == wanted_asks and not lost:   # clean: passed, no "can't find" line
                print(f"clip take {take} clean: done in {r.to_done_s} s")
                clean.append((r.to_done_s or 1e9, out))
                if not a.fastest:
                    return 0
                time.sleep(8)
                continue
            print(f"take {take} not used: {'passed' if r.ok else 'failed'} ({r.why}), {r.asked} questions, "
                  f"lost lines {lost}")
            time.sleep(8)
        if clean:
            print(f"kept the fastest clean take: {min(clean)[1]} ({min(clean)[0]} s)")
            return 0
        print("no take passed")
        return 1
    plan = dict((k, int(v)) for k, v in (x.split("=") for x in a.plan.split(","))) if a.plan else {}
    if plan:
        items = [s for s in items if s.key in plan]
    for rep in range(1, max([a.reps, *plan.values()]) + 1):
        for sc in items:
            if rep > plan.get(sc.key, a.reps):
                continue
            if bar_running():
                print("a bar is already open: stopping (not ours to close)")
                return 1
            now = usage()
            if now is not None and now >= a.stop_at:
                print(f"usage {now:.4f} reached the stop at {a.stop_at}: stopping")
                return 0
            try:
                results.append(run_one(sc, rep, root, Path(a.voices), voice=a.voice))
            except RuntimeError as exc:
                print(f"{sc.key} #{rep}: NOT RUN ({exc})")
                results.append(Result(sc.key, rep, False, f"not run: {exc}"))
            (root / "results.json").write_text(json.dumps([x.__dict__ for x in results], indent=1), encoding="utf-8")
            time.sleep(8)
    return 0


if __name__ == "__main__":
    sys.exit(main())
