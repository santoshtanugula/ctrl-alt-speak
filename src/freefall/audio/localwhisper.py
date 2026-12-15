"""Speech to text on this PC: Whisper run by onnxruntime, nothing sent anywhere.

Why our own runner: on Windows PCs with Smart App Control, unsigned speech
libraries are blocked from loading (sherpa-onnx was, on the first test PC).
onnxruntime is signed by Microsoft and loads, so the audio features and the
decoding loop are done here in numpy and only the two model files are run.

Model files are the public sherpa-onnx Whisper exports (MIT, from OpenAI's
Whisper). They are downloaded once into ~/.freefall/models.
"""
from __future__ import annotations

import asyncio
import base64
import tarfile
import time
from pathlib import Path

RATE = 16000
N_FFT = 400
HOP = 160
RELEASES = "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models"
SIZES = {"tiny": "about 100 MB", "base": "about 200 MB", "small": "about 600 MB"}
_FILES = ("{m}-encoder.int8.onnx", "{m}-decoder.int8.onnx", "{m}-tokens.txt")


def models_dir() -> Path:
    return Path.home() / ".freefall" / "models"


def model_paths(size: str, root: Path | None = None) -> list[Path]:
    folder = (root or models_dir()) / f"whisper-{size}"
    return [folder / f.format(m=size) for f in _FILES]


def have_model(size: str, root: Path | None = None) -> bool:
    return all(p.exists() and p.stat().st_size > 0 for p in model_paths(size, root))


def download_model(size: str, root: Path | None = None, say=print, opener=None) -> list[Path]:
    """Fetch the model once and keep only the three files we run."""
    if size not in SIZES:
        raise ValueError(f"unknown Whisper size {size!r}; choose from {', '.join(SIZES)}")
    paths = model_paths(size, root)
    if have_model(size, root):
        return paths
    import urllib.request

    folder = paths[0].parent
    folder.mkdir(parents=True, exist_ok=True)
    url = f"{RELEASES}/sherpa-onnx-whisper-{size}.tar.bz2"
    say(f"Downloading the {size} speech model once ({SIZES[size]}) ...")
    archive = folder / "download.tar.bz2"
    with (opener or urllib.request.urlopen)(url) as resp, open(archive, "wb") as fh:
        while chunk := resp.read(1 << 20):
            fh.write(chunk)
    wanted = {p.name: p for p in paths}
    with tarfile.open(archive, "r:bz2") as tar:
        for member in tar:
            name = Path(member.name).name
            if member.isfile() and name in wanted:
                src = tar.extractfile(member)
                with open(wanted[name], "wb") as out:
                    while chunk := src.read(1 << 20):
                        out.write(chunk)
    archive.unlink()
    if not have_model(size, root):
        raise RuntimeError(f"the {size} speech model download is incomplete; delete {folder} and try again")
    say("Speech model ready.")
    return paths


# ----------------------------------------------------------------- features
def mel_filters(n_mels: int = 80, rate: int = RATE, n_fft: int = N_FFT):
    """Slaney mel filterbank, the one Whisper was trained with."""
    import numpy as np

    log_step = np.log(6.4) / 27

    def to_mel(f):
        f = np.asarray(f, float)
        return np.where(f >= 1000, 15 + np.log(np.maximum(f, 1e-9) / 1000) / log_step, f / (200 / 3))

    def to_hz(m):
        m = np.asarray(m, float)
        return np.where(m >= 15, 1000 * np.exp(log_step * (m - 15)), m * 200 / 3)

    freqs = np.linspace(0, rate / 2, n_fft // 2 + 1)
    pts = to_hz(np.linspace(to_mel(0), to_mel(rate / 2), n_mels + 2))
    ramps = pts[:, None] - freqs[None, :]
    width = np.diff(pts)
    w = np.maximum(0, np.minimum(-ramps[:-2] / width[:-1, None], ramps[2:] / width[1:, None]))
    return (w * (2.0 / (pts[2:] - pts[:-2]))[:, None]).astype(np.float32)


def log_mel(audio, filters):
    """float32 mono 16 kHz -> Whisper log-mel, shape (n_mels, frames)."""
    import numpy as np

    x = np.pad(audio, (N_FFT // 2, N_FFT // 2), mode="reflect")
    n = 1 + (len(x) - N_FFT) // HOP
    idx = np.arange(N_FFT)[None, :] + HOP * np.arange(n)[:, None]
    window = np.hanning(N_FFT + 1)[:-1].astype(np.float32)
    power = np.abs(np.fft.rfft(x[idx] * window, axis=1)) ** 2
    mel = np.log10(np.maximum(power[:-1] @ filters.T, 1e-10))
    mel = np.maximum(mel, mel.max() - 8.0)
    return ((mel + 4.0) / 4.0).T.astype(np.float32)


def to_float(pcm: bytes, rate: int):
    """PCM16 mono at any rate -> float32 at 16 kHz."""
    import numpy as np

    a = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype=np.int16).astype(np.float32) / 32768.0
    if rate != RATE and len(a):
        n = int(len(a) * RATE / rate)
        a = np.interp(np.linspace(0, len(a) - 1, n), np.arange(len(a)), a).astype(np.float32)
    return a


class Whisper:
    def __init__(self, encoder: Path, decoder: Path, tokens: Path, threads: int = 2):
        import onnxruntime as ort

        opts = ort.SessionOptions()
        opts.intra_op_num_threads = threads
        opts.log_severity_level = 3
        self.enc = ort.InferenceSession(str(encoder), opts, providers=["CPUExecutionProvider"])
        self.dec = ort.InferenceSession(str(decoder), opts, providers=["CPUExecutionProvider"])
        meta = self.enc.get_modelmeta().custom_metadata_map
        self.sot, self.eot = int(meta["sot"]), int(meta["eot"])
        self.transcribe, self.no_timestamps = int(meta["transcribe"]), int(meta["no_timestamps"])
        self.languages = dict(zip(meta["all_language_codes"].split(","),
                                  (int(t) for t in meta["all_language_tokens"].split(","))))
        self.layers, self.state, self.ctx = int(meta["n_text_layer"]), int(meta["n_text_state"]), int(meta["n_text_ctx"])
        self.sot_prev = int(meta.get("sot_prev", self.sot + 103))
        self.filters = mel_filters(int(meta.get("n_mels", 80)))
        self.vocab: dict[int, bytes] = {}
        for line in Path(tokens).read_text(encoding="utf-8").splitlines():
            tok, _, idx = line.rpartition(" ")
            if idx.isdigit():
                self.vocab[int(idx)] = base64.b64decode(tok)
        self._ids: dict[bytes, int] = {}
        for idx, piece in self.vocab.items():
            if idx < self.eot and piece:
                self._ids.setdefault(piece, idx)
        self._longest = max((len(b) for b in self._ids), default=1)

    def encode(self, text: str) -> list[int]:
        """Text -> token ids by longest match. Not the exact tokenizer, but close
        enough for a hint (the words we want the model to expect)."""
        data, out, i = text.encode("utf-8"), [], 0
        while i < len(data):
            for size in range(min(self._longest, len(data) - i), 0, -1):
                tok = self._ids.get(data[i:i + size])
                if tok is not None:
                    out.append(tok)
                    i += size
                    break
            else:
                i += 1
        return out

    def text(self, audio, language: str = "en", max_tokens: int = 96, hint: str = "") -> str:
        """Transcribe up to about 28 s of float32 16 kHz audio (longer is cut).
        `hint` is a few words the speaker is likely to say (unusual names)."""
        import numpy as np

        if language not in self.languages:
            raise ValueError(f"this speech model does not know language {language!r}")
        audio = np.concatenate([np.asarray(audio, np.float32)[: RATE * 28], np.zeros(RATE, np.float32)])
        mel = log_mel(audio, self.filters)
        if mel.shape[1] < 1000:  # the model was trained on long, padded windows; very short ones garble
            mel = np.pad(mel, ((0, 0), (0, 1000 - mel.shape[1])), constant_values=float(mel.min()))
        cross_k, cross_v = self.enc.run(None, {"mel": mel[None]})
        k = np.zeros((self.layers, 1, self.ctx, self.state), np.float32)
        v = np.zeros_like(k)

        def step(tokens, offset):
            return self.dec.run(None, {
                "tokens": np.array([tokens], np.int64), "in_n_layer_self_k_cache": k, "in_n_layer_self_v_cache": v,
                "n_layer_cross_k": cross_k, "n_layer_cross_v": cross_v, "offset": np.array([offset], np.int64)})

        start = [self.sot, self.languages[language], self.transcribe, self.no_timestamps]
        if hint.strip():
            start = [self.sot_prev, *self.encode(" " + hint.strip())[:64], *start]
        logits, k, v = step(start, 0)
        offset, out = len(start), []
        for _ in range(max_tokens):
            tok = int(logits[0, -1, : self.eot + 1].argmax())
            if tok == self.eot:
                break
            out.append(tok)
            if len(out) >= 12 and len(set(out[-12:])) <= 2:  # stuck repeating: stop
                out = out[:-11]
                break
            logits, k, v = step([tok], offset)
            offset += 1
        return b"".join(self.vocab.get(t, b"") for t in out).decode("utf-8", "replace").strip()


class LocalWhisperSTT:
    """The STT interface the voice pipeline uses, answered on this PC."""

    def __init__(self, size: str = "base", language: str = "en", root: Path | None = None):
        self.size, self.language, self.root = size, language, root
        self.name = f"local:whisper-{size}"
        self.hint = ""  # words to expect, e.g. the wake words
        self.last_ms: float | None = None
        self._model: Whisper | None = None

    def load(self) -> Whisper:
        if self._model is None:
            if not have_model(self.size, self.root):
                raise RuntimeError(f"the {self.size} speech model is not downloaded yet: run "
                                   f"python -m freefall wake setup")
            self._model = Whisper(*model_paths(self.size, self.root))
        return self._model

    def transcribe_now(self, pcm: bytes, rate: int) -> str:
        t0 = time.perf_counter()
        text = self.load().text(to_float(pcm, rate), self.language, hint=self.hint)
        self.last_ms = (time.perf_counter() - t0) * 1000
        return text

    async def transcribe(self, pcm: bytes, rate: int) -> str:
        return await asyncio.get_running_loop().run_in_executor(None, self.transcribe_now, pcm, rate)
