"""Change Ctrl+Alt+Speak's own settings from a spoken request ("go faster", "call yourself
Jarvis", "always write British English").

The planner writes `setting KEY "VALUE"`; this saves it through the same code as the
settings panel, so the panel, the commands and the bar agree. Only these four, all about
the assistant itself; nothing here touches another app or the system.

FREEFALL_PREFS_DIR points at another folder (the showcase uses a scratch one, so a test
run never changes the real settings).
"""
from __future__ import annotations

import os
from pathlib import Path

KEYS = {"speed": "action speed: careful, balanced or fast",
        "voice": "the voice it speaks with (a voice name, windows or off)",
        "wake": "add a wake word it answers to",
        "remember": "a standing instruction to keep for every task"}
SPEEDS = {"careful": "deliberate", "slow": "deliberate", "deliberate": "deliberate", "normal": "balanced",
          "balanced": "balanced", "default": "balanced", "fast": "fast", "quick": "fast", "faster": "fast"}


def voice_names() -> set[str]:
    from . import voice as V

    return {n.lower() for n in V.CATALOGUE} | {"windows", "off"}


def files(folder: Path | None = None) -> dict[str, Path | None]:
    folder = folder or (Path(os.environ["FREEFALL_PREFS_DIR"]) if os.environ.get("FREEFALL_PREFS_DIR") else None)
    if folder is None:
        return {"settings_file": None, "wake_file": None, "voice_file": None}
    return {"settings_file": folder / "settings.json", "wake_file": folder / "wake.json",
            "voice_file": folder / "voice.json"}


def seed(folder: Path, wake_word: str = "Chotu") -> None:
    """A scratch settings folder that starts like a fresh install with one wake word."""
    from .audio.wake import WakeWords

    folder.mkdir(parents=True, exist_ok=True)
    w = WakeWords.load(folder / "wake.json")
    w.add(wake_word)
    w.save()


def current(folder: Path | None = None) -> dict:
    from . import panel

    return panel.load_state(**files(folder))


def change(key: str, value: str, folder: Path | None = None) -> tuple[bool, str]:
    """(saved, what to tell the planner / the user)."""
    from . import panel

    key, value = key.strip().lower(), str(value).strip()
    if key not in KEYS:
        return False, f"unknown setting {key!r}; use one of {', '.join(KEYS)}"
    if not value:
        return False, f"setting {key} needs a value"
    f = files(folder)
    if key == "speed":
        speed = SPEEDS.get(value.lower())
        if not speed:
            return False, "speed must be careful, balanced or fast"
        problems = panel.apply({"speed": speed}, **f)
        said = f"Speed is now {panel.SPEED_LABELS[speed]}."
    elif key == "voice":
        problems = panel.apply({"voice": value.lower()}, **f)
        said = f"Voice is now {value}."
    elif key == "wake":
        words = current(folder)["wake_words"]
        if value.lower() in (w.lower() for w in words):
            return True, f"I already answer to {value}."
        problems = panel.apply({"wake_words": words + [value]}, **f)
        said = f"I'll answer to {value} too."
    else:
        old = current(folder)["instructions"].strip()
        if value.lower() in old.lower():
            return True, "I already keep that in mind."
        problems = panel.apply({"instructions": (old + "\n" + value).strip()}, **f)
        said = "Noted, I'll keep that in mind for every task."
    return (False, "; ".join(problems)) if problems else (True, said)
