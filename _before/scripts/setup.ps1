# Creates the virtualenv and installs pinned dependencies for AURA Desktop.
# Run:  powershell -ExecutionPolicy Bypass -File scripts\setup.ps1

$ErrorActionPreference = "Stop"
$root  = $PSScriptRoot | Split-Path -Parent
$venv  = Join-Path $root ".venv"
$py    = "C:\Users\nvvv\AppData\Local\Programs\Python\Python312\python.exe"
if (-not (Test-Path $py)) { $py = "python" }

if (-not (Test-Path $venv)) {
    Write-Host "[setup] creating venv at $venv (--copies: real launchers, avoids the Python 3.12 venv stub respawning the base interpreter without site-packages)"
    & $py -m venv --copies $venv
}

Write-Host "[setup] installing pinned requirements"
$venvPython = Join-Path $venv "Scripts\python.exe"
& $venvPython -m pip install --upgrade pip --quiet
& $venvPython -m pip install --require-hashes -r (Join-Path $root "requirements.txt") --quiet 2>$null
if ($LASTEXITCODE -ne 0) {
    & $venvPython -m pip install -r (Join-Path $root "requirements.txt") --quiet
    if ($LASTEXITCODE -ne 0) { throw "pip install failed" }
}
Write-Host "[setup] done. Launch with scripts\aura.ps1"
