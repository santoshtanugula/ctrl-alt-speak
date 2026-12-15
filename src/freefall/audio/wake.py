"""A wake word you choose yourself: "chotu", "mama", "chiccha", anything.

No training and no cloud. The local speech model writes down what it hears
at the start of each thing you say, and that is compared with your word.
Small models mishear unusual names in a steady way ("chotu" came out as
"charu" and "chattu" in tests), so `teach` listens to you say the word a few
times and remembers what the model wrote: those spellings then count too.
That also makes it work for a word in any language the model can write.

Everything after the wake word is the command: "chotu, open notepad".
"""
from __future__ import annotations

import json
import unicodedata
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path

MAX_WORD_PARTS = 3      # a wake word may be up to three spoken words ("hey chotu")
EXACT, TAUGHT, LOOSE = 1.0, 0.9, 0.8
FILLERS = {"hey", "hi", "ok", "okay", "oye", "arey", "are", "o"}  # "hey chotu" works like "chotu"


# Everyday words a small speech model may write for an unusual name. Kept out of
# what `teach` learns, or normal talk would set the wake word off.
COMMON = frozenset("""a about after again all also am an and any are as ask at back be because been before but by call
came can check chat come could day did do does done down each even find first for from get give go going good got had
has have he hello help her here him his how i if in into is it its just know let like look made make many may me more
most much must my need new no not now of off ok okay on one only open or other our out over people please put right
said same say see she should show shut so some stop take tell than thank thanks that the their them then there these
they thing think this those time to too two up us use very want was way we well went were what when where which who
why will with would yes you your mom mommy mum mummy dad daddy sir check them charge chart cheap chicken""".split())


def store_path() -> Path:
    return Path.home() / ".freefall" / "wake.json"


def squash(text: str) -> str:
    """Letters only, lower case, in any script; doubled letters count once."""
    out = []
    for ch in unicodedata.normalize("NFKC", text).casefold():
        if unicodedata.category(ch)[0] in "LM" and (not out or out[-1] != ch):
            out.append(ch)
    return "".join(out)


def words_of(text: str) -> list[str]:
    cleaned = "".join(ch if unicodedata.category(ch)[0] in "LMN" else " " for ch in unicodedata.normalize("NFKC", text))
    return cleaned.split()


@dataclass
class Hit:
    word: str        # the wake word as the user wrote it
    command: str     # what was said after it ("" if only the word)
    heard: str       # what the speech model wrote for the word
    score: float


@dataclass
class WakeWords:
    words: dict[str, list[str]] = field(default_factory=dict)  # word -> spellings the model wrote in teach
    language: str = "en"
    model: str = "base"
    path: Path | None = None

    # ------------------------------------------------------------- storage
    @classmethod
    def load(cls, path: Path | None = None) -> "WakeWords":
        path = path or store_path()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        words = {str(w): [str(h) for h in heard] for w, heard in (data.get("words") or {}).items()}
        return cls(words, str(data.get("language") or "en"), str(data.get("model") or "base"), path)

    def save(self) -> None:
        path = self.path or store_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"language": self.language, "model": self.model, "words": self.words},
                                   ensure_ascii=False, indent=2), encoding="utf-8")

    # --------------------------------------------------------------- words
    def add(self, word: str) -> str:
        word = " ".join(words_of(word))
        if len(squash(word)) < 3:
            raise ValueError("a wake word needs at least 3 letters, or it would go off all the time")
        if len(word.split()) > MAX_WORD_PARTS:
            raise ValueError(f"a wake word can be at most {MAX_WORD_PARTS} words")
        self.words.setdefault(word, [])
        return word

    def remove(self, word: str) -> bool:
        return self.words.pop(" ".join(words_of(word)), None) is not None

    def hint(self) -> str:
        """Words for the speech model to expect."""
        return ", ".join(w.title() for w in self.words) + "." if self.words else ""

    def learn(self, word: str, transcript: str, lead_only: bool = False) -> str | None:
        """Remember how the model wrote one spoken try of `word`. Returns the spelling kept.
        With lead_only the try was a sentence that starts with the word ("chotu, hello")."""
        parts = words_of(transcript)
        if lead_only:
            if parts and parts[0].casefold() in FILLERS:
                parts = parts[1:]
            if len(parts) <= len(word.split()):
                return None
            parts = parts[: len(word.split())]
        if not parts or len(parts) > MAX_WORD_PARTS + 1:
            return None  # silence, or a whole sentence: not a clean try
        if len(parts) > len(word.split()):
            return None  # "check out" for a one-word name: a common phrase would then set it off
        heard = " ".join(parts).casefold()
        key = squash(heard)
        if len(key) < 3 or heard in COMMON:
            return None
        known = self.words.setdefault(word, [])
        if key != squash(word) and all(squash(h) != key for h in known):
            known.append(heard)
        return heard

    # --------------------------------------------------------------- match
    def match(self, transcript: str) -> Hit | None:
        """Is the start of this utterance one of the wake words?"""
        parts = words_of(transcript)
        if len(parts) > 1 and parts[0].casefold() in FILLERS and not any(
                w.split()[0].casefold() in FILLERS for w in self.words):
            parts = parts[1:]
        best: Hit | None = None
        for word, taught in self.words.items():
            targets = [(squash(word), EXACT if not taught else TAUGHT)] + [(squash(h), TAUGHT) for h in taught]
            if not taught:
                targets[0] = (targets[0][0], LOOSE)  # nothing taught yet: allow a near miss of the spelling
            for n in range(1, min(len(parts), MAX_WORD_PARTS + 1) + 1):
                said = squash(" ".join(parts[:n]))
                if len(said) < 2:
                    continue
                for target, need in targets:
                    score = 1.0 if said == target else SequenceMatcher(None, said, target).ratio()
                    if score >= need and (best is None or score > best.score):
                        best = Hit(word, " ".join(parts[n:]), " ".join(parts[:n]), round(score, 3))
        return best
