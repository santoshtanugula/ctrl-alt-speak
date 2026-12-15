"""The user's own settings, kept in one small file on this PC.

- action_speed: "deliberate", "balanced" or "fast": how long the agent lets
  the screen settle between steps.
- instructions: standing instructions that go with every task
  ("always write British English", "never close my browser").
- voice: which voice talks back.
"""
from __future__ import annotations

import json
from pathlib import Path

SPEEDS = {
    "deliberate": {"settle_quiet_s": 0.5, "settle_max_s": 1.6},
    "balanced": {},
    "fast": {"settle_quiet_s": 0.15, "settle_max_s": 0.6},
}
DEFAULTS = {"action_speed": "balanced", "instructions": "", "voice": "af_heart"}
MAX_INSTRUCTIONS = 1200


def settings_path() -> Path:
    return Path.home() / ".freefall" / "settings.json"


def load(path: Path | None = None) -> dict:
    out = dict(DEFAULTS)
    try:
        data = json.loads((path or settings_path()).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return out
    if isinstance(data, dict):
        for key in DEFAULTS:
            if isinstance(data.get(key), str):
                out[key] = data[key]
    if out["action_speed"] not in SPEEDS:
        out["action_speed"] = DEFAULTS["action_speed"]
    out["instructions"] = out["instructions"][:MAX_INSTRUCTIONS]
    return out


def set_value(key: str, value: str, path: Path | None = None) -> dict:
    if key not in DEFAULTS:
        raise ValueError(f"unknown setting {key!r}; choose from: {', '.join(DEFAULTS)}")
    value = str(value).strip()
    if key == "action_speed" and value not in SPEEDS:
        raise ValueError(f"action_speed must be one of: {', '.join(SPEEDS)}")
    if key == "instructions" and len(value) > MAX_INSTRUCTIONS:
        raise ValueError(f"instructions can be at most {MAX_INSTRUCTIONS} characters")
    data = load(path)
    data[key] = value
    path = path or settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    return data


def speed_overrides(settings: dict) -> dict:
    return dict(SPEEDS.get(settings.get("action_speed", "balanced"), {}))
