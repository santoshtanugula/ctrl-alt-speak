"""The one-step setup files: present, wired together, and (on Windows) valid PowerShell."""
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_install_cmd_runs_the_script_next_to_it_and_never_turns_protection_off():
    cmd = (ROOT / "Install.cmd").read_text()
    script = (ROOT / "install.ps1").read_text()
    assert '"%~dp0install.ps1"' in cmd
    assert "Python Software Foundation" in script  # only the signed, official Python
    low = script.lower()
    for bad in ("set-mppreference", "smartappcontrol", "set-executionpolicy", "invoke-webrequest", "iex "):
        assert bad not in low
    assert "freefall shortcut --live" not in script  # the icon starts in practice mode


@pytest.mark.skipif(sys.platform != "win32", reason="needs PowerShell")
def test_install_script_is_valid_powershell():
    check = ("$e = $null; [void][System.Management.Automation.Language.Parser]::ParseFile("
             f"'{ROOT / 'install.ps1'}', [ref]$null, [ref]$e); if ($e.Count) {{ $e | Out-String | Write-Host; exit 1 }}")
    done = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", check],
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stdout + done.stderr
