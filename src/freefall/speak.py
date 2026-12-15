"""Talking back: say the assistant's short lines aloud with Windows' own voice.

Uses the speech engine built into Windows (SAPI), so there is nothing to
download and nothing leaves the PC. Elsewhere it stays silent.
"""
from __future__ import annotations

import sys

MAX_CHARS = 300  # a spoken line, not a lecture


def tidy(text: str) -> str:
    """What is worth saying: one short plain line."""
    text = " ".join(str(text).replace("`", "").replace("*", "").split())
    return text if len(text) <= MAX_CHARS else text[: MAX_CHARS - 1].rsplit(" ", 1)[0] + "."


class Speaker:
    def __init__(self, voice=None):
        self.voice = voice
        self.spoken: list[str] = []
        if voice is None and sys.platform == "win32":
            try:
                import comtypes.client

                self.voice = comtypes.client.CreateObject("SAPI.SpVoice")
            except Exception:
                self.voice = None  # no speech engine: carry on silently

    @property
    def works(self) -> bool:
        return self.voice is not None

    def say(self, text: str) -> None:
        line = tidy(text)
        if not line or line in self.spoken[-1:]:
            return
        self.spoken.append(line)
        if self.voice is not None:
            try:
                self.voice.Speak(line, 1)  # 1 = do not wait: the work goes on while it talks
            except Exception:
                pass

    def finish(self, seconds: float = 12.0) -> None:
        """Let the last line end before the program closes."""
        if self.voice is not None:
            try:
                self.voice.WaitUntilDone(int(seconds * 1000))
            except Exception:
                pass
