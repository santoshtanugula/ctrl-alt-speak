"""`python -m freefall wake ...`: choose, teach and try your own wake word."""
from __future__ import annotations

import asyncio
import time
from typing import AsyncIterator, Callable

from .vad import EnergyVAD
from .wake import Hit, WakeWords

MIN_UTTERANCE_S = 0.25
COMMAND_WINDOW_S = 8.0  # after the wake word alone, the next thing said within this time is the command


async def utterances(chunks: AsyncIterator[tuple[bytes, int]], seconds: float | None = None,
                     hangover_ms: int = 500) -> AsyncIterator[tuple[bytes, int]]:
    """Whole spoken phrases from a stream of microphone chunks."""
    vad: EnergyVAD | None = None
    t0 = time.monotonic()
    async for pcm, rate in chunks:
        if vad is None:
            vad = EnergyVAD(rate=rate, hangover_ms=hangover_ms)
        for ev in vad.feed(pcm):
            if ev.kind == "end" and len(ev.pcm) / 2 / rate >= MIN_UTTERANCE_S:
                yield ev.pcm, rate
        if seconds is not None and time.monotonic() - t0 >= seconds:
            break
    if vad is not None:
        for ev in vad.flush():
            if len(ev.pcm) / 2 / rate >= MIN_UTTERANCE_S:
                yield ev.pcm, rate


async def teach(word: str, wake: WakeWords, stt, chunks, times: int = 5, say: Callable = print) -> list[str]:
    """Hear the word `times` times and remember how the speech model writes it."""
    in_sentence = max(2, times // 2)
    say(f'Step 1 of 2: say "{word}" {times} times, with a short pause after each. Only the word.')
    kept: list[str] = []
    tries, step = 0, 1
    async for pcm, rate in utterances(chunks):
        tries += 1
        text = await stt.transcribe(pcm, rate)
        heard = wake.learn(word, text, lead_only=step == 2)
        if heard is None:
            say(f"  (skipped: heard {text!r})")
        else:
            kept.append(heard)
            say(f"  {len(kept)}/{times if step == 1 else in_sentence}  heard: {heard}")
        goal = times if step == 1 else in_sentence
        if len(kept) >= goal or tries >= goal * 3:
            if step == 2:
                break
            step, kept, tries = 2, [], 0
            say(f'Step 2 of 2: now say "{word}, open notepad" {in_sentence} times, the way you would really use it.')
    wake.save()
    say(f'Done. "{word}" now also answers to: {", ".join(wake.words.get(word) or ["(nothing new)"])}')
    return kept


STOP_WORDS = {"stop", "cancel", "wait", "ruko", "bas", "aagu", "aapu"}  # said while a task runs: stop it


def says_stop(text: str) -> bool:
    words = [w.casefold() for w in text.replace(",", " ").replace(".", " ").split()]
    return 0 < len(words) <= 3 and any(w in STOP_WORDS for w in words)


def start_task(command: str, live: bool, extra: list[str] | None = None, stdin=None):
    """Run one spoken command as a normal `run` in its own process (so a spoken
    "stop" can end it). Without live it only prints what it would do."""
    import subprocess
    import sys

    cmd = [sys.executable, "-m", "freefall", "run", "--text", command, "--quiet", *(extra or [])]
    if live:
        cmd += ["--live", "--yes-live"]
    import os
    import uuid

    from ..safety.voiceconfirm import ID_ENV

    confirm_id = uuid.uuid4().hex
    log = None
    if sys.stdout is None or os.environ.get("CTRL_ALT_SPEAK_WINDOWLESS"):
        # no console (started from the icon): keep what the task prints, for when something goes wrong
        from pathlib import Path

        folder = Path.home() / ".freefall" / "logs"
        try:
            folder.mkdir(parents=True, exist_ok=True)
            log = open(folder / "last-task.log", "w", encoding="utf-8", errors="replace")  # noqa: SIM115
        except OSError:
            log = None
    task = subprocess.Popen(cmd, env={**os.environ, ID_ENV: confirm_id, "PYTHONIOENCODING": "utf-8"},
                            **({"stdin": stdin} if stdin is not None else {}),
                            **({"stdout": log, "stderr": subprocess.STDOUT} if log else {}))
    task.confirm_id = confirm_id  # how the icon finds this task's yes/no question
    return task


async def listen(wake: WakeWords, stt, chunks, seconds: float | None = None, say: Callable = print,
                 on_command: Callable[[Hit], None] | None = None, show_all: bool = False,
                 runner: Callable[[str], object] | None = None) -> list[Hit]:
    """Print each wake word and the command after it. With `runner`, also start
    the command as a task; saying "stop" while it runs ends it."""
    hits: list[Hit] = []
    waiting: tuple[Hit, float] | None = None
    task = None  # the running task's process, if any
    async for pcm, rate in utterances(chunks, seconds):
        text = await stt.transcribe(pcm, rate)
        ms = getattr(stt, "last_ms", None)
        took = f" ({ms:.0f} ms)" if ms else ""
        hit = wake.match(text)
        if task is not None and task.poll() is not None:
            task = None
        if task is not None:
            if says_stop(hit.command if hit else text):
                task.terminate()
                task = None
                say("STOPPED the running task.")
            elif hit is not None:
                say(f'busy with the last task; say "stop" to end it (heard: {hit.command or hit.word})')
            continue
        if hit is None and waiting and time.monotonic() - waiting[1] <= COMMAND_WINDOW_S and text.strip():
            hit = Hit(waiting[0].word, text.strip(), waiting[0].heard, waiting[0].score)
        waiting = None
        if hit is None:
            if show_all:
                say(f"  ignored{took}: {text}")
            continue
        if not hit.command:
            say(f'WAKE "{hit.word}"{took}: listening for the command ...')
            waiting = (hit, time.monotonic())
            continue
        say(f'WAKE "{hit.word}"{took} -> command: {hit.command}')
        hits.append(hit)
        if on_command:
            on_command(hit)
        if runner and not says_stop(hit.command):
            task = runner(hit.command)
    if task is not None and task.poll() is None:
        task.terminate()
    return hits


def cmd_wake(args) -> int:
    from .localwhisper import SIZES, LocalWhisperSTT, download_model, have_model

    wake = WakeWords.load()
    action = args.action
    if action == "list":
        if not wake.words:
            print("No wake word yet. Add one: python -m freefall wake add chotu")
        for word, heard in wake.words.items():
            print(f"{word}" + (f"  (also: {', '.join(heard)})" if heard else "  (not taught yet)"))
        print(f"language: {wake.language}   speech model: {wake.model}"
              f" ({'downloaded' if have_model(wake.model) else 'not downloaded yet'})")
        return 0
    if action in {"add", "remove"}:
        if not args.words:
            print(f"wake {action} needs a word")
            return 2
        for word in args.words:
            try:
                print(f"added: {wake.add(word)}" if action == "add" else
                      f"{'removed' if wake.remove(word) else 'not found'}: {word}")
            except ValueError as exc:
                print(f"{word}: {exc}")
                return 2
        wake.save()
        return 0
    if args.language:
        wake.language = args.language
    if args.model:
        if args.model not in SIZES:
            print(f"unknown speech model {args.model!r}; choose from {', '.join(SIZES)}")
            return 2
        wake.model = args.model
    if action == "setup":
        try:
            download_model(wake.model)
        except Exception as exc:
            print(f"could not get the speech model: {exc}")
            return 1
        wake.save()
        print(f"Ready. language: {wake.language}, speech model: {wake.model}")
        return 0

    stt = LocalWhisperSTT(wake.model, wake.language)
    stt.hint = wake.hint()
    try:
        download_model(wake.model)
        stt.load()
    except Exception as exc:
        print(f"speech model problem: {exc}")
        return 1
    if action == "test":  # a WAV file instead of the microphone
        from .sources import read_wav

        for path in args.words:
            pcm, rate = read_wav(path)
            text = stt.transcribe_now(pcm, rate)
            print(f"{path}: heard {text!r} ({stt.last_ms:.0f} ms) -> {wake.match(text)}")
        return 0

    from .sources import mic_chunks

    device = int(args.mic) if args.mic and args.mic.isdigit() else args.mic
    chunks = mic_chunks(device=device)
    try:
        if action == "teach":
            if not args.words:
                print("wake teach needs the word, e.g. python -m freefall wake teach chotu")
                return 2
            try:
                word = wake.add(args.words[0])
            except ValueError as exc:
                print(exc)
                return 2
            stt.hint = wake.hint()
            asyncio.run(teach(word, wake, stt, chunks, times=args.times))
            return 0
        if not wake.words:
            print("No wake word yet. Add one: python -m freefall wake add chotu")
            return 2
        print(f"Listening for: {', '.join(wake.words)}. Say the word, then what you want. Ctrl+C stops."
              + (f" Stops by itself after {args.seconds:g} s." if args.seconds else ""))
        runner = None
        if args.run or args.live:
            print("Commands will " + ("REALLY RUN: mouse and keyboard move. Say \"stop\" or press Esc twice to end one."
                                      if args.live else "be planned only (practice mode, nothing is clicked)."))
            runner = lambda command: start_task(command, live=args.live)  # noqa: E731
        asyncio.run(listen(wake, stt, chunks, seconds=args.seconds, show_all=args.show_all, runner=runner))
        return 0
    except KeyboardInterrupt:
        return 0
    except RuntimeError as exc:
        print(f"microphone problem: {exc}")
        return 1
