"""API keys in Windows Credential Manager (Ctrl+Alt+Speak on Windows).

Environment variables still win. A key typed with `python -m freefall key set
<vendor>` is kept by Windows, encrypted for this Windows user, and is never
written to a file, a log or the config. Other systems: env vars only.
"""
from __future__ import annotations

import sys

SERVICE = "ctrl-alt-speak"
LABEL = "Windows Credential Manager"


def available() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import keyring  # noqa: F401
    except Exception:
        return False
    return True


def get(vendor: str) -> str | None:
    if not available():
        return None
    import keyring

    try:
        return keyring.get_password(SERVICE, vendor) or None
    except Exception:
        return None


def put(vendor: str, value: str) -> None:
    import keyring

    keyring.set_password(SERVICE, vendor, value)


def remove(vendor: str) -> bool:
    import keyring
    from keyring.errors import PasswordDeleteError

    try:
        keyring.delete_password(SERVICE, vendor)
        return True
    except PasswordDeleteError:
        return False
