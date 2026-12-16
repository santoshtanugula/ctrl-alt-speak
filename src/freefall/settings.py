"""The user's own settings, kept in one small file on this PC.

- action_speed: "deliberate", "balanced" or "fast": how long the agent lets
  the screen settle between steps.
- instructions: standing instructions that go with every task
  ("always write British English", "never close my browser").
- voice: which voice talks back.
- type_key: the key that opens the bar's type box from any app ("ctrl+space";
  "off" for none). A global key takes it from every other app, so it is yours to pick.
"""
from __future__ import annotations

import json
from pathlib import Path

SPEEDS = {
    "deliberate": {"settle_quiet_s": 0.5, "settle_max_s": 1.6},
    "balanced": {},
    "fast": {"settle_quiet_s": 0.15, "settle_max_s": 0.6},
}
DEFAULTS = {"action_speed": "balanced", "instructions": "", "voice": "af_heart", "type_key": "ctrl+space"}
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
    if key == "type_key":
        value = value.lower().replace(" ", "")
        if value not in ("off", "none", "") and parse_key(value) is None:
            raise ValueError("type_key looks like ctrl+space, ctrl+alt+t or win+shift+k (or off)")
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


MODS = {"ctrl": 0x0002, "control": 0x0002, "alt": 0x0001, "shift": 0x0004, "win": 0x0008}
KEYS = {"space": 0x20, "enter": 0x0D, "tab": 0x09, "backquote": 0xC0, "`": 0xC0, "insert": 0x2D,
        "home": 0x24, "end": 0x23, "pause": 0x13, **{f"f{i}": 0x6F + i for i in range(1, 13)}}


def parse_key(text: str) -> tuple[int, int, str] | None:
    """"ctrl+space" -> (Windows modifier flags, virtual key, "Ctrl + Space"). None if it is not a
    usable global key: it needs at least one of ctrl / alt / win (shift alone would eat capitals)."""
    parts = [p for p in str(text).lower().replace(" ", "").split("+") if p]
    if len(parts) < 2:
        return None
    *mods, key = parts
    flags = 0
    for m in mods:
        if m not in MODS:
            return None
        flags |= MODS[m]
    if not flags & (0x0001 | 0x0002 | 0x0008):
        return None
    if key in KEYS:
        vk = KEYS[key]
    elif len(key) == 1 and key.isalnum():
        vk = ord(key.upper())
    else:
        return None
    label = " + ".join([{"control": "Ctrl"}.get(m, m.capitalize()) for m in mods] +
                       [key.upper() if len(key) <= 3 else key.capitalize()])
    return flags, vk, label
