"""Shared value types used across providers, deciders, capture and the brain.

Kept dependency-free so every module (and every provider adapter) can import it.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass, field
from typing import Any, Literal


@dataclass
class Message:
    """One chat message. `content` is plain text; images travel separately."""

    role: Literal["system", "user", "assistant"]
    content: str


@dataclass
class DisplayGeometry:
    """Where a captured display sits in global screen space.

    Quartz global coordinates: origin at the top-left of the main display,
    Y grows downward, units are points (not Retina pixels). CGEvent uses this
    space directly, so no Y flip is needed for injection.
    """

    display_id: int
    x: float
    y: float
    width_pt: float
    height_pt: float
    scale: float = 2.0  # backing pixels per point (Retina = 2)
    is_main: bool = True


@dataclass
class Frame:
    """One captured, downscaled, JPEG-encoded screen frame."""

    jpeg: bytes
    width: int  # screenshot pixel space the model sees (<= 1280 long edge)
    height: int
    t: float  # session clock seconds at capture
    seq: int = 0
    display: DisplayGeometry | None = None
    changed: bool = True  # passed the change gate
    diff: float = 0.0  # change score vs previous kept frame (0..255)
    label: str = ""  # e.g. "screen 1 of 2 (cursor here)"
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def mime(self) -> str:
        return "image/jpeg"

    def b64(self) -> str:
        return base64.b64encode(self.jpeg).decode("ascii")

    def data_url(self) -> str:
        return f"data:image/jpeg;base64,{self.b64()}"


@dataclass
class ToolSpec:
    """Optional function/tool description. The MVP drives models with the
    line-command grammar, so most adapters ignore tools."""

    name: str
    description: str
    parameters: dict[str, Any] = field(default_factory=dict)


def square_picture(frame: "Frame", side: int = 1000) -> "Frame":
    """The frame stretched to side x side, for planners that write X Y on a 0-1000 grid
    whatever they are told: on this picture their pixels and the grid agree. Coordinates
    are still read on the 0-1000 grid and mapped to the frame as usual."""
    import io

    from PIL import Image

    img = Image.open(io.BytesIO(frame.jpeg)).convert("RGB").resize((side, side), Image.LANCZOS)
    out = io.BytesIO()
    img.save(out, "JPEG", quality=85)
    return Frame(out.getvalue(), side, side, frame.t, seq=frame.seq, display=frame.display, changed=frame.changed,
                 diff=frame.diff, label=frame.label, meta=dict(frame.meta))

