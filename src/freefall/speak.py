"""Talking back: say the assistant's short lines aloud.

The natural voice (voice.py, runs on this PC) when it is downloaded: a task
borrows the floating bar's voice so the model is not loaded again. Otherwise
the speech engine built into Windows (SAPI). Nothing leaves the PC. Elsewhere
it stays silent.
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
                from .voice import pick_voice

                self.voice = pick_voice()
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
        """Let the last line end before the program closes.

        Not when the bar lends its voice: the bar outlives the task and goes on speaking, so
        waiting only held the task open. Live, a 2-second task took 13 s to end: 3.8 s for
        the voice to make the line, 3.5 s to say it, and the task waited for both."""
        if getattr(self.voice, "outlives_task", False):
            return
        if self.voice is not None:
            try:
                self.voice.WaitUntilDone(int(seconds * 1000))
            except Exception:
                pass
