# Launch AURA Desktop from the project virtualenv (no console window).
# Run:  powershell -ExecutionPolicy Bypass -File scripts\aura.ps1 [-Show]

param(
    [switch]$Show
)

$ErrorActionPreference = "Stop"
$root  = $PSScriptRoot | Split-Path -Parent
$venvDir = Join-Path $root ".venv"
if (-not (Test-Path (Join-Path $venvDir "Scripts\pythonw.exe"))) {
    Write-Error "Virtualenv missing. Run scripts\setup.ps1 first."
    exit 1
}
# Interprete BASE (sin proceso shim del launcher de venv): el `home` de
# pyvenv.cfg es el Python real; Python312 instala pythonw.exe junto a python.exe.
$homeDir = (Select-String -Path (Join-Path $venvDir "pyvenv.cfg") `
    -Pattern '^\s*home\s*=\s*(.+)$').Matches[0].Groups[1].Value.Trim()
$pythonw = Join-Path $homeDir "pythonw.exe"
if (-not (Test-Path $pythonw)) {
    Write-Warning "pythonw base no encontrado ($homeDir); fallback al shim del venv."
    $pythonw = Join-Path $venvDir "Scripts\pythonw.exe"
}
# Stack de boot SIN shim: scripts/boot_aura.py monta sys.path del venv en su
# propio proceso y corre run_aura.py alli (un solo pythonw por AURA).
$env:PYTHONUTF8 = "1"   # equivalente a -X utf8, heredado por AURA y su overlay
$args = @((Join-Path $root "scripts\boot_aura.py"))
if ($Show) { $args += "--show-window" }

Start-Process -FilePath $pythonw -ArgumentList $args -WorkingDirectory $root
Write-Host "[aura] started. Look for the tray icon 'AURA Desktop'."
