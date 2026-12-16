"""A small, exact scorecard: five fixed tasks in our own test windows.

    python -m freefall scorecard --model openrouter:qwen/qwen4-35b-a3b --live --yes-live

Each task opens fresh test pads (see testpad.py), asks the agent to do one
thing, then compares the pads' mirror files with the expected text, character
for character. No screenshots are judged and no real document is touched.
Every task runs as its own `python -m freefall run` process, so a score is
what a user of that command would get.
"""
from __future__ import annotations

import json
import os
import random
import re
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .testpad import TITLE

DECOY = "Other notes"
SOURCE = "Source pad"
WORDS = ("amber", "birch", "cedar", "delta", "ember", "fjord", "grove", "harbor", "iris", "juniper")


@dataclass
class Pad:
    key: str            # "pad" is the real test pad; anything else is a second window
    title: str
    text: str = ""      # what it holds when the task starts
    front: bool = False  # this pad is in front when the task starts


@dataclass
class Task:
    key: str
    name: str            # plain words, shown in the table
    prompt: str
    pads: list[Pad]
    expect: dict[str, str]  # pad key -> exact text it must hold at the end


@dataclass
class Score:
    model: str
    task: str
    name: str
    passed: bool
    seconds: float
    turns: int | None = None
    status: str = ""
    tokens_in: int = 0
    tokens_out: int = 0
    why: str = ""
    got: dict[str, str] = field(default_factory=dict)


def token(rng: random.Random) -> str:
    return f"{rng.choice(WORDS)}-{rng.randint(1000, 9999)}"


def build_tasks(rng: random.Random | None = None) -> list[Task]:
    """The five tasks. Tokens are random per run so a stale screen can never pass."""
    rng = rng or random.Random()
    a, b, c, d, e = (token(rng) for _ in range(5))
    pad = f'the window titled "{TITLE}"'
    return [
        Task("type", "Type into the window in front",
             f"Type exactly this into the text box of {pad}, then stop: {a}",
             [Pad("pad", TITLE, front=True)], {"pad": a}),
        Task("switch", "Switch away from a decoy, then type",
             f'Another window titled "{DECOY}" is in front. Do not type in it. '
             f"Switch to {pad} and type exactly this into its text box, then stop: {b}",
             [Pad("pad", TITLE), Pad("decoy", DECOY, front=True)], {"pad": b, "decoy": ""}),
        Task("replace", "Replace the text that is there",
             f"The text box of {pad} holds an old draft. Replace all of it so the box holds exactly this "
             f"and nothing else, then stop: {c}",
             [Pad("pad", TITLE, text="old draft, please remove", front=True)], {"pad": c}),
        Task("append", "Add a second line, keep the first",
             f"The text box of {pad} holds one line. Keep that line and add a second line below it that says "
             f"exactly this, then stop: {d}",
             [Pad("pad", TITLE, text="line one", front=True)], {"pad": f"line one\n{d}"}),
        Task("read", "Read a code in one window, type it in another",
             f'The window titled "{SOURCE}" shows a code. Read it, then type that code into the text box of '
             f"{pad}. Do not change the {SOURCE} window. Then stop.",
             [Pad("pad", TITLE), Pad("source", SOURCE, text=e, front=True)], {"pad": e, "source": e}),
    ]


def clean(text: str) -> str:
    """Trailing spaces and blank lines are not errors; anything else is."""
    return text.replace("\r\n", "\n").rstrip()


def check(expect: dict[str, str], got: dict[str, str]) -> tuple[bool, str]:
    for key, want in expect.items():
        have = clean(got.get(key, ""))
        if have != want:
            where = "test pad" if key == "pad" else f"{key} window"
            return False, f"{where} holds {have[:60]!r}, wanted {want[:60]!r}"
    return True, ""


# ------------------------------------------------------------------ real runs
def _python(windowed: bool) -> str:
    pyw = Path(sys.executable).with_name("pythonw.exe")
    return str(pyw) if windowed and pyw.exists() else sys.executable  # python.exe's console steals focus


def open_pads(task: Task, folder: Path, seconds: float) -> tuple[list[subprocess.Popen], dict[str, Path]]:
    from . import winplatform as wp

    procs, files = [], {}
    for p in sorted(task.pads, key=lambda p: p.front):  # the one in front opens last
        files[p.key] = folder / f"{task.key}-{p.key}.txt"
        cmd = [_python(True), "-m", "freefall", "testpad", "--seconds", str(seconds), "--out", str(files[p.key]),
               "--title", p.title, "--focus"]
        if p.text:
            cmd += ["--text", p.text]
        procs.append(subprocess.Popen(cmd))
        until = time.time() + 20
        while time.time() < until and (wp.foreground_window() or ("", ""))[0] != p.title:
            time.sleep(0.1)
            if p.title in wp.window_titles(50):
                wp.focus_window(p.title)
        if (wp.foreground_window() or ("", ""))[0] != p.title:
            close_pads(procs)
            raise RuntimeError(f"the test window {p.title!r} did not come to the front")
    time.sleep(0.6)  # let the mirror files settle
    return procs, files


def close_pads(procs: list[subprocess.Popen]) -> None:
    for p in procs:  # only the windows this scorecard opened
        p.terminate()
    for p in procs:
        try:
            p.wait(5)
        except subprocess.TimeoutExpired:
            p.kill()


def only_windows_env(titles: list[str]) -> dict:
    """The environment for an unattended live run: input may only reach these windows
    (the gate refuses the rest). With no titles, nothing at all may be clicked or typed."""
    return {**os.environ, "FREEFALL_ONLY_WINDOWS": "|".join(titles) or "(none)"}


def run_agent(model: str, prompt: str, runs_dir: Path, timeout: float, extra: list[str],
              windows: list[str] | None = None) -> dict:
    cmd = [_python(False), "-m", "freefall", "run", "--provider", model, "--text", prompt, "--live", "--yes-live",
           "--quiet", "--runs-dir", str(runs_dir), *extra]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, encoding="utf-8",
                             errors="replace", env=only_windows_env(windows or [])).stdout
    except subprocess.TimeoutExpired as exc:
        out = (exc.stdout or b"").decode("utf-8", "replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        return {"status": "timeout", "turns": None, **read_tokens(out)}
    return parse_run(out)


def parse_run(out: str) -> dict:
    m = re.search(r"^.*result: (\w+) after (\d+) turn", out, re.M)
    info = {"status": m.group(1) if m else "error", "turns": int(m.group(2)) if m else None}
    if not m:
        info["why"] = (out.strip().splitlines() or ["no output"])[-1][-200:]
    return {**info, **read_tokens(out)}


def read_tokens(out: str) -> dict:
    """Add up the planner's token counts from the run's own log."""
    tin = tout = 0
    m = re.search(r"^log: (.+)$", out, re.M)
    path = Path(m.group(1).strip()) if m else None
    if path and path.exists():
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if rec.get("type") == "turn_done":
                tin += rec.get("input_tokens") or 0
                tout += rec.get("output_tokens") or 0
    return {"tokens_in": tin, "tokens_out": tout}


def run_scorecard(models: list[str], tasks: list[Task], folder: Path, *, timeout: float = 150.0,
                  extra: list[str] | None = None, pause: float = 1.5, say=print,
                  open_pads=open_pads, close_pads=close_pads, run_agent=run_agent) -> list[Score]:
    folder.mkdir(parents=True, exist_ok=True)
    scores: list[Score] = []
    for model in models:
        for task in tasks:
            say(f"{model} | {task.name} ...")
            t0 = time.time()
            try:
                procs, files = open_pads(task, folder, timeout + 30)
            except Exception as exc:
                scores.append(Score(model, task.key, task.name, False, 0.0, status="setup", why=str(exc)[:200]))
                say(f"  could not set up: {exc}")
                continue
            try:
                t0 = time.time()
                info = run_agent(model, task.prompt, folder / "runs", timeout, extra or [],
                                 [pad.title for pad in task.pads])
                seconds = time.time() - t0
                time.sleep(0.5)
                got = {k: (f.read_text(encoding="utf-8") if f.exists() else "") for k, f in files.items()}
            finally:
                close_pads(procs)
            ok, why = check(task.expect, got)
            s = Score(model, task.key, task.name, ok, round(seconds, 1), info.get("turns"), info.get("status", ""),
                      info.get("tokens_in", 0), info.get("tokens_out", 0), why or info.get("why", ""),
                      {k: clean(v)[:200] for k, v in got.items()})
            scores.append(s)
            say(f"  {'PASS' if ok else 'FAIL'} in {s.seconds:.1f} s, {s.turns} turn(s), agent said {s.status}"
                + (f" | {why}" if why else ""))
            time.sleep(pause)
    return scores


def table(scores: list[Score]) -> str:
    lines = []
    for model in dict.fromkeys(s.model for s in scores):
        mine = [s for s in scores if s.model == model]
        ran = [s for s in mine if s.status != "not run"]          # network down: neither pass nor fail
        passed = sum(s.passed for s in ran)
        skipped = len(mine) - len(ran)
        lines.append(f"\n{model}: {passed}/{len(ran)} passed" + (f" ({skipped} not run: network)" if skipped else "")
                     + f", {sum(s.seconds for s in mine):.0f} s total, "
                     f"{sum(s.tokens_in for s in mine)} tokens in, {sum(s.tokens_out for s in mine)} out")
        for s in mine:
            mark = "----" if s.status == "not run" else "PASS" if s.passed else "FAIL"
            lines.append(f"  {mark}  {s.seconds:6.1f} s  {str(s.turns or '-'):>2} turns  "
                         f"{s.name}" + (f"  ({s.why})" if s.why and not s.passed else ""))
    return "\n".join(lines).lstrip("\n")


def save(scores: list[Score], folder: Path) -> Path:
    path = folder / f"scorecard-{time.strftime('%Y%m%d-%H%M%S')}.json"
    path.write_text(json.dumps([asdict(s) for s in scores], indent=2), encoding="utf-8")
    return path
