# Ctrl+Alt+Speak: one-step setup for Windows.
# Double-click Install.cmd, or run:  powershell -ExecutionPolicy Bypass -File install.ps1
# Safe to run again: it only adds what is missing. Nothing is installed outside this folder
# except the speech model (in your user folder, under .freefall) and the two shortcuts.
param(
    [string]$WakeWord = "",      # e.g. -WakeWord chotu  (asked for if left empty)
    [switch]$NoShortcut,         # do not put the icon on the Desktop and Start menu
    [switch]$NoModel,            # do not download the speech model now
    [switch]$Quiet               # ask nothing (uses "computer" if no wake word is given)
)
$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot

function Say($text) { Write-Host ""; Write-Host "== $text" -ForegroundColor Cyan }
function Fail($text) { Write-Host ""; Write-Host "STOPPED: $text" -ForegroundColor Red; exit 1 }

function Find-Python {
    $found = @()
    foreach ($v in "3.13", "3.12", "3.11") {
        try { $p = & py "-$v" -c "import sys; print(sys.executable)" 2>$null; if ($LASTEXITCODE -eq 0 -and $p) { $found += $p.Trim() } } catch {}
    }
    $found += Get-ChildItem "$env:LOCALAPPDATA\Programs\Python\Python31*\python.exe" -ErrorAction SilentlyContinue |
        Sort-Object FullName -Descending | ForEach-Object { $_.FullName }
    foreach ($exe in $found) {
        if (-not (Test-Path -LiteralPath $exe)) { continue }
        $ver = & $exe -c "import sys; print('%d.%d' % sys.version_info[:2])"
        if ([version]$ver -lt [version]"3.11") { continue }
        # Smart App Control only lets signed programs load: use the official build.
        $sig = Get-AuthenticodeSignature -LiteralPath $exe
        if ($sig.Status -eq "Valid" -and $sig.SignerCertificate.Subject -match "Python Software Foundation") { return $exe }
    }
    return $null
}

Say "1 of 5  Looking for Python"
$venvPy = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (Test-Path -LiteralPath $venvPy) {
    Write-Host "Already set up here: .venv"
} else {
    $python = Find-Python
    if (-not $python) {
        Fail "Python 3.11 or newer from python.org was not found. Install it from https://www.python.org/downloads/windows/ (the normal installer), then run this again."
    }
    Write-Host "Using $python"
    & $python -m venv .venv
    if ($LASTEXITCODE -ne 0) { Fail "could not create the .venv folder" }
}

Say "2 of 5  Installing (a few minutes the first time)"
& $venvPy -m pip install --quiet --disable-pip-version-check -e ".[wake,natural,bar]"
if ($LASTEXITCODE -ne 0) { Fail "the install step failed; the lines above say why" }

Say "3 of 5  Checking this PC"
& $venvPy -m freefall doctor
# doctor reports problems in plain words; setup carries on so the rest is ready

Say "4 of 5  Your wake word and the speech model"
$have = (& $venvPy -m freefall wake list) -join " "
if (-not $WakeWord -and $have -match "No wake word") {
    if ($Quiet) { $WakeWord = "computer" }
    else {
        $WakeWord = Read-Host 'Pick a word to call it by (for example: computer, jarvis, chotu)'
        if (-not $WakeWord) { $WakeWord = "computer" }
    }
}
if ($WakeWord) { & $venvPy -m freefall wake add $WakeWord }
if (-not $NoModel) {
    & $venvPy -m freefall wake setup
    if ($LASTEXITCODE -ne 0) { Write-Host "The speech model was not downloaded. It will be fetched the first time the icon starts." -ForegroundColor Yellow }
    & $venvPy -m freefall voice setup
    if ($LASTEXITCODE -ne 0) { Write-Host "The natural voice was not downloaded; it talks in the Windows voice until you run: .venv\Scripts\python -m freefall voice setup" -ForegroundColor Yellow }
}

Say "5 of 5  Shortcut"
if ($NoShortcut) { Write-Host "Skipped." }
else {
    & $venvPy -m freefall shortcut
    if ($LASTEXITCODE -ne 0) { Write-Host "The shortcut could not be made. You can still start it with: .venv\Scripts\pythonw -m freefall orb" -ForegroundColor Yellow }
}

Write-Host ""
Write-Host "Done." -ForegroundColor Green
Write-Host "Next: give it a model key (stays hidden, saved by Windows):"
Write-Host "    .venv\Scripts\python -m freefall key set openrouter"
Write-Host "Then double-click 'Ctrl+Alt+Speak' on the Desktop. It starts in practice mode and clicks nothing."
Write-Host "Check everything without a microphone:  .venv\Scripts\python -m freefall selftest"
