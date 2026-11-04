$ErrorActionPreference = "Stop"

$repoRoot = Split-Path -Parent $PSScriptRoot
$installer = Join-Path $PSScriptRoot "install.ps1"

Write-Host "Instalando AURA Desktop y preparando la activacion por voz..." `
    -ForegroundColor Cyan
& $installer -Desktop
if ($LASTEXITCODE -ne 0) {
    throw "La instalacion de AURA Desktop fallo."
}

$installRoot = Join-Path $env:LOCALAPPDATA "Programs\AURA Desktop"
$python = Join-Path $installRoot ".venv\Scripts\python.exe"
$voiceSetup = Join-Path $installRoot "app\scripts\setup_wake_word.py"
if (!(Test-Path $python) -or !(Test-Path $voiceSetup)) {
    throw "No encontre los archivos instalados de Aura en $installRoot."
}

Write-Host "Descargando y verificando el modelo de voz local..." `
    -ForegroundColor Yellow
& $python $voiceSetup --enable-wake-word --enable-startup --verify
if ($LASTEXITCODE -ne 0) {
    throw "La configuracion de voz de Aura fallo."
}

$shortcut = Join-Path ([Environment]::GetFolderPath("Programs")) `
    "AURA Desktop.lnk"
if (!(Test-Path $shortcut)) {
    throw "No encontre el acceso directo del Menu Inicio: $shortcut"
}
Start-Process -FilePath $shortcut

Write-Host ""
Write-Host "AURA esta instalada y arrancando." -ForegroundColor Green
Write-Host "Di 'Aura' seguido de tu pedido. El reconocimiento se procesa localmente."
