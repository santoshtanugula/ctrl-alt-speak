"""One click to start: a "Ctrl+Alt+Speak" shortcut on the Desktop and in the
Start menu that opens the floating icon (no console window).

    python -m freefall shortcut            (practice mode icon)
    python -m freefall shortcut --live     (icon that really acts)
    python -m freefall shortcut --remove
"""
from __future__ import annotations

import sys
from pathlib import Path

NAME = "Ctrl+Alt+Speak"


def icon_path() -> Path:
    return Path(__file__).parent / "assets" / "icon.ico"


def target() -> tuple[str, str]:
    """(program, working folder): the windowless Python of this install."""
    exe = Path(sys.executable)
    pyw = exe.with_name("pythonw.exe")
    return str(pyw if pyw.exists() else exe), str(Path(__file__).resolve().parents[2])


def arguments(live: bool) -> str:
    return "-m freefall orb" + (" --live" if live else "")


def places(shell) -> list[Path]:
    return [Path(shell.SpecialFolders("Desktop")) / f"{NAME}.lnk",
            Path(shell.SpecialFolders("Programs")) / f"{NAME}.lnk"]


def install(live: bool = False, remove: bool = False, shell=None) -> list[Path]:
    if shell is None:
        if sys.platform != "win32":
            raise RuntimeError("shortcuts are made on Windows only")
        import comtypes.client

        shell = comtypes.client.CreateObject("WScript.Shell")
    done = []
    program, folder = target()
    for path in places(shell):
        if remove:
            if path.exists():
                path.unlink()
                done.append(path)
            continue
        link = shell.CreateShortcut(str(path))
        link.TargetPath = program
        link.Arguments = arguments(live)
        link.WorkingDirectory = folder
        link.IconLocation = str(icon_path())
        link.Description = "Ctrl+Alt+Speak: talk to your PC" + (" (acts for real)" if live else " (practice mode)")
        link.Save()
        done.append(path)
    return done
