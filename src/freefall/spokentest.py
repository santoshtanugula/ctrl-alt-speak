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
        Scenario("s8-echo", "the bar's own spoken lines played back while it works",
                 [say("Chotu, type the words green tea.", "cmd"), until("working", 20), quiet(0.3),
                  say("On it.", "echo", "bar"), quiet(0.8), say("Got it.", "echo", "bar"), quiet(0.8),
                  say("I typed green tea in the test pad.", "echo", "bar")], check="green"),
        Scenario("s9-real-stop", "a real stop 1 s after the Working caption",
                 [say("Chotu, type a long paragraph about coffee.", "cmd"), until("working", 20), quiet(1.0),
                  say("Stop.", "stop")], check="stopped", timeout=60),
        Scenario("s10-his-phrasing", "chotu, then the request in three pieces, then yes",
                 [say("Chotu."), quiet(1.0), say("Can you open the mail practice app?", "cmd"), quiet(1.5),
                  say("And reply to Priya saying thanks.", "more"), quiet(1.5), say("And send it.", "more"),
                  until("asking"), quiet(0.8), say("Yes, send it.", "yes"),
                  until("asking", 40), quiet(0.8), say("Yes, send it.", "yes")], window="mail", check="sent",
                 timeout=180),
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


def bar_main(script_path: str, log_path: str, live: bool = True) -> int:
    """The real bar (orb.run) with its microphone replaced by the mic script; every
    phrase heard, state shown, step passed on and task started is logged."""
    from . import orb
    from .audio import wake_cli
    from .audio.sources import read_wav

    log = BarLog(Path(log_path))
    script = json.loads(Path(script_path).read_text(encoding="utf-8"))
    box: dict = {}

    original_init = orb.Controller.__init__

    def init(self, *a, **k):
        original_init(self, *a, **k)
        box["c"] = self

    original_heard, original_set, original_tell = orb.Controller.heard, orb.Controller._set, orb.Controller.tell_task

    async def heard(self, text):
        log("heard", text=text, state=self.state, ms=getattr(self.stt, "last_ms", None))
        return await original_heard(self, text)

    def set_(self, state, caption=""):
        log("state", state=state, caption=caption)
        return original_set(self, state, caption)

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

    async def scripted(_path, quiet_s=None):
        silence = b"\x00\x00" * (RATE * CHUNK_MS // 1000)
        for step in script:
            if "say" in step:
                pcm, rate = read_wav(step["file"])
                frame = rate * CHUNK_MS // 1000 * 2
                log("say_start", text=step["say"], tag=step.get("tag", ""))
                for i in range(0, len(pcm), frame):
                    await asyncio.sleep(CHUNK_MS / 1000)
                    yield pcm[i:i + frame], rate
                log("say_end", text=step["say"], tag=step.get("tag", ""))
            elif "quiet" in step:
                for _ in range(int(step["quiet"] * 1000 / CHUNK_MS)):
                    await asyncio.sleep(CHUNK_MS / 1000)
                    yield silence, RATE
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
                    yield silence, RATE
                c = box.get("c")
                if c is None or c.state != step["until"]:
                    log("until_skipped", state=step["until"])
                    break                           # the rest of the script answers a question never asked
                log("until_met", state=step["until"])
        log("script_end")
        while True:
            await asyncio.sleep(CHUNK_MS / 1000)
            yield silence, RATE

    orb.file_then_silence = scripted
    log("bar_start", live=live)
    return orb.run(live=live, mic_file=script_path, speak=False)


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
    from types import SimpleNamespace

    from . import demo, demodesk, showcase

    os.environ["FREEFALL_PLACES"] = json.dumps({"mail": [898, demo._H, 191, demo._TOP]})
    task = SimpleNamespace(key=sc.key, apps=[showcase.App("mail", mail_inbox(), front=True)])
    procs, files = showcase.open_apps(task, folder, seconds)
    return procs, files, [demodesk.TITLES["mail"]]


def bar_running() -> bool:
    out = subprocess.run(["powershell", "-NoProfile", "-Command",
                          "(Get-CimInstance Win32_Process -Filter \"Name like 'python%'\" | Where-Object { $_.CommandLine -like '*freefall orb*' -or "
                          "$_.CommandLine -like '*spokentest bar*' }).Count"], capture_output=True, text=True)
    return (out.stdout.strip() or "0") != "0"


def run_one(sc: Scenario, rep: int, root: Path, voices: Path, say=print) -> Result:
    from . import scorecard as score

    folder = root / f"{sc.key}-{rep}"
    folder.mkdir(parents=True, exist_ok=True)
    script = [{**s, "file": str(voice_file(voices, s["say"], s["voice"]))} if "say" in s else s for s in sc.script]
    (folder / "script.json").write_text(json.dumps(script, indent=1), encoding="utf-8")
    bar_log = folder / "bar.jsonl"
    procs, files, titles = open_window(sc, folder, sc.timeout + 60)
    task_log = Path.home() / ".freefall" / "logs" / "last-task.log"
    if task_log.exists():
        task_log.write_text("", encoding="utf-8")         # a run with no task must not read the last one's
    before = usage()
    env = {**score.only_windows_env(titles), "PYTHONIOENCODING": "utf-8"}
    pyw = Path(sys.executable).with_name("pythonw.exe")
    bar = subprocess.Popen([str(pyw if pyw.exists() else sys.executable), "-m", "freefall.spokentest", "bar",
                            str(folder / "script.json"), str(bar_log)], cwd=str(folder), env=env)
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
        subprocess.run(["taskkill", "/PID", str(bar.pid), "/T", "/F"], capture_output=True)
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
    (folder / "result.json").write_text(json.dumps(r.__dict__, indent=1), encoding="utf-8")
    say(f"{sc.key} #{rep}: {'PASS' if ok else 'FAIL'} {why} | heard {r.heard} | told {r.told} | "
        f"first action {r.to_first_action_s} s, done {r.to_done_s} s, turns {r.turns}, cost {r.cost}"
        + (f" | asks {asks}" if asks else ""))
    return r


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m freefall.spokentest")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("bar")
    b.add_argument("script")
    b.add_argument("log")
    m = sub.add_parser("make")
    m.add_argument("--voices", default=str(Path.home() / ".freefall" / "spoken" / "voices"))
    r = sub.add_parser("run")
    r.add_argument("--voices", default=str(Path.home() / ".freefall" / "spoken" / "voices"))
    r.add_argument("--out", default=str(Path.home() / ".freefall" / "spoken" / time.strftime("%Y%m%d-%H%M%S")))
    r.add_argument("--reps", type=int, default=3)
    r.add_argument("--plan", help="per scenario reps, e.g. s2-three-steps=5,s1-wake-pause=2")
    r.add_argument("--only", nargs="*")
    r.add_argument("--stop-at", type=float, required=True, help="stop when the key's usage reaches this ($)")
    a = ap.parse_args(argv)
    os.environ.setdefault("FREEFALL_WEB_APPS", "1")      # the practice apps as web apps in throwaway Chrome
    if a.cmd == "bar":
        return bar_main(a.script, a.log)
    items = [s for s in scenarios() if not getattr(a, "only", None) or s.key in a.only]
    if a.cmd == "make":
        print(f"made {len(make_voices(Path(a.voices), items))} voice files in {a.voices}")
        return 0
    make_voices(Path(a.voices), items)
    root = Path(a.out).resolve()
    root.mkdir(parents=True, exist_ok=True)
    results = []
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
                results.append(run_one(sc, rep, root, Path(a.voices)))
            except RuntimeError as exc:
                print(f"{sc.key} #{rep}: NOT RUN ({exc})")
                results.append(Result(sc.key, rep, False, f"not run: {exc}"))
            (root / "results.json").write_text(json.dumps([x.__dict__ for x in results], indent=1), encoding="utf-8")
            time.sleep(8)
    return 0


if __name__ == "__main__":
    sys.exit(main())
