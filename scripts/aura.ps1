# Launch AURA Desktop from the project virtualenv (no console window).
# Run:  powershell -ExecutionPolicy Bypass -File scripts\aura.ps1 [-Show]

param(
    [switch]$Show
)

$ErrorActionPreference = "Stop"
$root  = $PSScriptRoot | Split-Path -Parent
$pythonw = Join-Path $root ".venv\Scripts\pythonw.exe"
if (-not (Test-Path $pythonw)) {
    Write-Error "Virtualenv missing. Run scripts\setup.ps1 first."
    exit 1
}
$args = @("-X", "utf8", "-m", "aura")
if ($Show) { $args += "--show-window" }

Start-Process -FilePath $pythonw -ArgumentList $args -WorkingDirectory $root
Write-Host "[aura] started. Look for the tray icon 'AURA Desktop'."
