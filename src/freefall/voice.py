"""A natural-sounding voice that runs on this PC (Kokoro), with the old Windows
voice as the fallback.

    python -m freefall voice setup          download the voice once (about 120 MB)
    python -m freefall voice list           the voices you can pick
    python -m freefall voice use af_heart   pick one (remembered in ~/.freefall/voice.json)
    python -m freefall voice try "Hello"    make a WAV file to listen to (plays nothing)
    python -m freefall voice use windows    back to the built-in Windows voice

Nothing leaves the PC. Speech starts on the first short phrase while the rest
is still being made, so "Done." is heard at once even before a long answer is ready.
"""
from __future__ import annotations

import json
import queue
import re
import threading
import time
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

RELEASES = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0"
MODEL = "kokoro-v1.0.int8.onnx"   # 92 MB; same voices as the 326 MB model, a little faster here
VOICES = "voices-v1.0.bin"         # 28 MB, every voice
DEFAULT_VOICE = "af_heart"

# The voices worth offering, best first (Kokoro's own grades). Prefix: a = US, b = UK,
# h = Hindi; f = woman, m = man.
CATALOGUE = {
    "af_heart": "US woman, warm (default)",
    "af_bella": "US woman, bright",
    "af_nicole": "US woman, soft",
    "am_michael": "US man",
    "am_fenrir": "US man, deep",
    "bf_emma": "British woman",
    "bm_george": "British man",
    "bm_fable": "British man, storyteller",
    "hf_alpha": "Hindi woman",
    "hf_beta": "Hindi woman 2",
    "hm_omega": "Hindi man",
    "hm_psi": "Hindi man 2",
}


def lang_of(voice: str) -> str:
    return {"b": "en-gb", "h": "hi"}.get(voice[:1], "en-us")


def model_dir(root: Path | None = None) -> Path:
    return (root or Path.home() / ".freefall" / "models") / "kokoro"


def have_model(root: Path | None = None) -> bool:
    d = model_dir(root)
    return (d / MODEL).is_file() and (d / VOICES).is_file()


def settings_path() -> Path:
    return Path.home() / ".freefall" / "voice.json"


@dataclass
class Choice:
    engine: str = "auto"         # auto: natural voice when downloaded, else Windows | natural | windows | off
    voice: str = DEFAULT_VOICE
    speed: float = 1.0

    @classmethod
    def load(cls, path: Path | None = None) -> "Choice":
        try:
            d = json.loads((path or settings_path()).read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            d = {}
        if not isinstance(d, dict):
            d = {}
        if "voice" not in d and path is None:
            try:                               # the settings panel's voice picker
                from . import settings

                d["voice"] = settings.load().get("voice") or DEFAULT_VOICE
            except Exception:
                pass
        try:
            return cls(str(d.get("engine", "auto")), str(d.get("voice", DEFAULT_VOICE)),
                       float(d.get("speed", 1.0)))
        except (ValueError, TypeError):
            return cls()

    def save(self, path: Path | None = None) -> None:
        path = path or settings_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.__dict__), encoding="utf-8")


# SHA-256 of each file we fetch from the release above. A file that does not match is
# thrown away and never loaded (the URL is a third party's release).
SHA256 = {
    "kokoro-v1.0.int8.onnx": "6e742170d309016e5891a994e1ce1559c702a2ccd0075e67ef7157974f6406cb",
    "kokoro-v1.0.onnx": "7d5df8ecf7d4b1878015a32686053fd0eebe2bc377234608764cc0ef3636a6c5",
    "voices-v1.0.bin": "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d",
}


def sha256_of(path: Path) -> str:
    import hashlib

    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while chunk := fh.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def download(root: Path | None = None, say=print, opener=None, sums: dict | None = None) -> Path:
    """Fetch the voice once and check every byte. Safe to run again."""
    import urllib.request

    sums = SHA256 if sums is None else sums
    d = model_dir(root)
    d.mkdir(parents=True, exist_ok=True)
    for name, size in ((MODEL, "92 MB"), (VOICES, "28 MB")):
        target = d / name
        if target.is_file() and sha256_of(target) == sums[name]:
            continue
        say(f"Downloading the natural voice: {name} ({size}) ...")
        part = target.with_suffix(target.suffix + ".part")
        try:
            with (opener or urllib.request.urlopen)(f"{RELEASES}/{name}") as resp, open(part, "wb") as fh:
                while chunk := resp.read(1 << 20):
                    fh.write(chunk)
            got = sha256_of(part)
            if got != sums[name]:
                raise RuntimeError(f"{name} is not the expected file (SHA-256 {got[:12]}..., wanted "
                                   f"{sums[name][:12]}...); it was deleted and not used")
            part.replace(target)
        finally:
            part.unlink(missing_ok=True)
    say("Natural voice ready.")
    return d


def phrases(text: str, first_max: int = 40, max_len: int = 160) -> list[str]:
    """Split a line so the first piece is short (heard sooner) and none is too long.
    Sentence ends always split; a long first sentence also splits at a comma."""
    text = " ".join(str(text).split())
    if not text:
        return []
    parts = [p for p in re.split(r"(?<=[.!?;:])\s+", text) if p]
    out: list[str] = []
    for p in parts:
        limit = first_max if not out else max_len
        while len(p) > limit:
            cut = max(p.rfind(", ", 0, limit), p.rfind(" ", 0, limit))
            if cut <= 0:
                break
            out.append(p[: cut + (1 if p[cut] == "," else 0)].strip())
            p = p[cut + 1 :].strip()
            limit = max_len
        if p:
            out.append(p)
    return out


def kokoro_synth(voice: str, speed: float = 1.0, root: Path | None = None) -> Callable[[str], tuple]:
    """Load the model (about 2 s, 260 MB of memory) and return text -> (samples, rate)."""
    from kokoro_onnx import Kokoro

    d = model_dir(root)
    k = Kokoro(str(d / MODEL), str(d / VOICES))
    lang = lang_of(voice)

    def make(text: str):
        return k.create(text, voice=voice, speed=speed, lang=lang)

    return make


def sounddevice_player(samples, rate) -> None:
    import sounddevice as sd

    sd.play(samples, rate)
    sd.wait()


def write_wav(path: Path, chunks: list[tuple]) -> Path:
    """Write float samples (-1..1) to a 16-bit mono WAV. Uses numpy when it is there (Kokoro
    brings it), plain Python otherwise, so the command and its tests need no extras."""
    import array

    rate = chunks[0][1] if chunks else 24000
    try:
        import numpy as np

        audio = (np.concatenate([np.asarray(a, dtype="float32") for a, _ in chunks]) if chunks
                 else np.zeros(1, "float32"))
        data = (np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes()
    except ImportError:
        pcm = array.array("h", (int(max(-1.0, min(1.0, float(v))) * 32767) for a, _ in chunks for v in a) or [0])
        if pcm.itemsize != 2:
            raise
        import sys

        if sys.byteorder == "big":
            pcm.byteswap()
        data = pcm.tobytes()
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(data)
    return path


QUICK = ("On it.", "Okay.", "Stopped.", "Got it.", "Done.")   # ready before they are needed


class NaturalVoice:
    """Drop-in for the Windows voice object the Speaker uses: Speak(text, flags)
    and WaitUntilDone(ms). The model loads in the background as soon as this is
    made, so it is ready by the time a task has something to say. One thread
    makes audio phrase by phrase while another plays it."""

    def __init__(self, voice: str = DEFAULT_VOICE, speed: float = 1.0,
                 load: Callable[[], Callable[[str], tuple]] | None = None,
                 play: Callable[[object, int], None] | None = None):
        self.voice = voice
        self.failed: str = ""
        self._make: Callable[[str], tuple] | None = None
        self._ready = threading.Event()
        self._lines: queue.Queue[str | None] = queue.Queue()
        self._audio: queue.Queue[tuple | None] = queue.Queue()
        self._busy = 0
        self._lock = threading.Lock()
        self._play = play or sounddevice_player
        self._cache: dict[str, tuple] = {}        # short lines made once, played at once
        self._playing = False
        self._quiet_at: float | None = None       # when the last sound ended
        load = load or (lambda: kokoro_synth(voice, speed))

        def loader():
            try:
                self._make = load()
            except Exception as exc:               # model missing or blocked: say so, stay silent
                self.failed = f"{type(exc).__name__}: {exc}"[:200]
            self._ready.set()
            for line in QUICK:                     # "On it." can then start in a few ms, not ~0.6 s
                try:
                    if self._make is not None:
                        self._cache[line] = self._make(line)
                except Exception:
                    break

        threading.Thread(target=loader, daemon=True, name="voice-load").start()
        threading.Thread(target=self._maker, daemon=True, name="voice-make").start()
        threading.Thread(target=self._player, daemon=True, name="voice-play").start()

    @property
    def ready(self) -> bool:
        return self._ready.is_set() and self._make is not None

    def Speak(self, text: str, flags: int = 1) -> None:  # noqa: N802 (same name as the Windows voice)
        with self._lock:
            self._busy += 1
        self._lines.put(text)
        if not flags & 1:                           # 0 = wait until spoken, like SAPI
            self.WaitUntilDone(60_000)

    def WaitUntilDone(self, ms: int) -> bool:  # noqa: N802
        end = time.monotonic() + ms / 1000
        while time.monotonic() < end:
            with self._lock:
                if self._busy == 0:
                    return True
            time.sleep(0.02)
        return False

    def quiet_for(self) -> float:
        """Seconds since this voice last made a sound: 0 while it is speaking, a very long time if it
        never has. The bar uses it to tell its own voice in the microphone from the user."""
        if self._playing:
            return 0.0
        return 1e9 if self._quiet_at is None else time.monotonic() - self._quiet_at

    def make(self, text: str) -> list[tuple]:
        """All the audio for a line, phrase by phrase (for files and tests)."""
        self._ready.wait(60)
        if self._make is None:
            raise RuntimeError(self.failed or "the natural voice did not load")
        return [self._make(p) for p in phrases(text)]

    def _done_one(self) -> None:
        with self._lock:
            self._busy = max(0, self._busy - 1)

    def _maker(self) -> None:
        while True:
            line = self._lines.get()
            self._ready.wait()
            pieces = phrases(line) if self._make is not None else []
            if not pieces:
                self._done_one()
                continue
            for i, p in enumerate(pieces):
                try:
                    audio = self._cache.get(p) or self._make(p)
                except Exception:
                    audio = None
                self._audio.put((audio, i == len(pieces) - 1))

    def _player(self) -> None:
        while True:
            audio, last = self._audio.get()
            try:
                if audio is not None:
                    self._playing = True
                    self._play(*audio)
            except Exception:
                pass
            if self._playing:
                self._playing, self._quiet_at = False, time.monotonic()
            if last:
                self._done_one()


# ------------------------------------------------------------- voice service
# The floating bar runs for hours and owns the voice (loaded once, ~2 s, 260 MB).
# Each task is its own short process: it sends its lines to the bar over a local
# socket instead of loading the model again. Only this PC can connect (127.0.0.1),
# and only with the token written next to the port in the user's own folder.

def service_path() -> Path:
    return Path.home() / ".freefall" / "voice-service.json"


class VoiceService:
    """Speak lines that other processes send. One JSON object per line:
    {"token": t, "say": text} or {"token": t, "wait": ms} -> {"done": bool}."""

    def __init__(self, voice, path: Path | None = None):
        import secrets
        import socket

        self.voice, self.path = voice, path or service_path()
        self.token = secrets.token_hex(16)
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.port = self.sock.getsockname()[1]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({"port": self.port, "token": self.token}), encoding="utf-8")
        self._stop = False
        self.on_say = None                    # told each line a task speaks (the bar's echo filter)
        threading.Thread(target=self._accept, daemon=True, name="voice-service").start()

    def _accept(self) -> None:
        while not self._stop:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn) -> None:
        with conn, conn.makefile("rwb") as f:
            for raw in f:
                try:
                    msg = json.loads(raw)
                except ValueError:
                    return
                if msg.get("token") != self.token:
                    return
                if "say" in msg:
                    self.voice.Speak(str(msg["say"])[:2000], 1)
                    if self.on_say is not None:
                        try:
                            self.on_say(str(msg["say"])[:2000])
                        except Exception:
                            pass
                    reply = {"ok": True}
                elif "wait" in msg:
                    reply = {"done": bool(self.voice.WaitUntilDone(int(msg["wait"])))}
                else:
                    reply = {"ok": False}
                f.write((json.dumps(reply) + "\n").encode())
                f.flush()

    def close(self) -> None:
        self._stop = True
        try:
            self.sock.close()
        except OSError:
            pass
        try:
            if json.loads(self.path.read_text(encoding="utf-8")).get("token") == self.token:
                self.path.unlink()
        except (OSError, ValueError):
            pass


class RemoteVoice:
    """The task's side: the same Speak / WaitUntilDone, sent to the bar's voice."""

    outlives_task = True                      # the bar keeps speaking after this process ends

    def __init__(self, port: int, token: str, timeout: float = 1.0):
        import socket

        self.token = token
        self.conn = socket.create_connection(("127.0.0.1", port), timeout=timeout)
        self.file = self.conn.makefile("rwb")

    def _ask(self, msg: dict, timeout: float) -> dict:
        self.conn.settimeout(timeout)
        msg["token"] = self.token
        self.file.write((json.dumps(msg) + "\n").encode())
        self.file.flush()
        line = self.file.readline()
        return json.loads(line) if line else {}

    def Speak(self, text: str, flags: int = 1) -> None:  # noqa: N802
        self._ask({"say": text}, 2.0)
        if not flags & 1:
            self.WaitUntilDone(60_000)

    def WaitUntilDone(self, ms: int) -> bool:  # noqa: N802
        try:
            return bool(self._ask({"wait": int(ms)}, ms / 1000 + 2).get("done"))
        except OSError:
            return False


def remote_voice(path: Path | None = None):
    """The bar's voice if the bar is running, else None."""
    try:
        d = json.loads((path or service_path()).read_text(encoding="utf-8"))
        return RemoteVoice(int(d["port"]), str(d["token"]))
    except (OSError, ValueError, KeyError, TypeError):
        return None


def windows_voice():
    import comtypes.client

    return comtypes.client.CreateObject("SAPI.SpVoice")


def pick_voice(choice: Choice | None = None, natural=None, windows=None, have=have_model, remote=remote_voice,
               own: bool = False):
    """The voice object the Speaker should use, per the saved choice. None means silent.
    A task uses the bar's voice when the bar is running (no second model load);
    `own` (the bar itself) loads the natural voice. Without it, Windows' voice."""
    choice = choice or Choice.load()
    natural = natural or (lambda: NaturalVoice(choice.voice, choice.speed))
    windows = windows or windows_voice
    if choice.engine == "off":
        return None
    if choice.engine in ("auto", "natural") and not own:
        shared = remote()
        if shared is not None:
            return shared
    if choice.engine in ("auto", "natural") and own and have():
        try:
            return natural()
        except Exception:
            pass
    try:
        return windows()
    except Exception:
        return None


# ------------------------------------------------------------------- command
def cmd_voice(args, out=print) -> int:
    action = args.action
    choice = Choice.load()
    if action == "setup":
        try:
            download(say=out)
        except Exception as exc:
            out(f"Could not download the natural voice: {exc}")
            return 1
        if choice.engine == "windows":
            out("Your saved choice is the Windows voice. To use the natural one: voice use af_heart")
        return 0
    if action == "list":
        now = choice.voice if choice.engine != "windows" else "windows"
        for name, about in CATALOGUE.items():
            out(f"{'*' if name == now else ' '} {name:<11} {about}")
        out(f"{'*' if now == 'windows' else ' '} {'windows':<11} the built-in Windows voice")
        if not have_model():
            out("The natural voices are not downloaded yet: voice setup")
        return 0
    if action == "use":
        name = (args.words or [""])[0].strip().lower()
        if name in ("windows", "off"):
            choice.engine = name
        elif name in CATALOGUE:
            choice.engine, choice.voice = "auto", name
            try:
                from . import settings

                settings.set_value("voice", name)
            except Exception:
                pass
        else:
            out(f"Unknown voice {name!r}. See: voice list")
            return 2
        if args.speed:
            choice.speed = max(0.6, min(1.6, float(args.speed)))
        choice.save()
        out(f"Voice set: {name}" + ("" if have_model() or name in ("windows", "off") else " (run: voice setup)"))
        return 0
    if action == "try":
        text = " ".join(args.words) or "Done. I typed your note into the test pad."
        target = Path(args.out or Path.home() / "Documents" / "ctrl-alt-speak-voice.wav")
        if not have_model():
            out("The natural voice is not downloaded yet: voice setup")
            return 1
        voice = NaturalVoice(choice.voice, choice.speed, play=lambda *_: None)
        t = time.perf_counter()
        chunks = voice.make(text)
        write_wav(target, chunks)
        out(f"Wrote {target} ({choice.voice}, made in {time.perf_counter() - t:.1f} s). Double-click it to listen.")
        return 0
    out("voice: setup | list | use NAME | try \"text\"")
    return 2
