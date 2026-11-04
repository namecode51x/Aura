# AURA Desktop installer ("el setup").
#
# What it does (real, no fakes):
#   1) copies the app into %LOCALAPPDATA%\Programs\AURA Desktop\app
#      (skipping .git and __pycache__ so the installed copy detects as
#      "installed mode" and the updater is allowed to swap updates there)
#   2) finds Python 3.12 (the supported runtime; newer versions may not
#      have wheels yet for PyAudio, onnxruntime, and other dependencies)
#   3) creates %LOCALAPPDATA%\Programs\AURA Desktop\.venv and installs deps
#   4) writes the update manifest URL into
#      %LOCALAPPDATA%\AURA Desktop\settings.json (update.url): por defecto
#      el manifest ESTABLE del ultimo release de GitHub, asi las versiones
#      nuevas llegan solas (tray/chat -> download -> swap al proximo boot)
#      sin volver a correr el setup. -UpdateUrl "" para apagarlo.
#   5) creates the Start Menu shortcut (+ optional Desktop shortcut and
#      autostart entry). Shortcuts run .venv\Scripts\pythonw.exe with
#      run_aura.py, which applies staged updates before importing the app.
#
# Usage (PowerShell):
#   .\scripts\install.ps1
#   .\scripts\install.ps1 -Autostart -Desktop -UpdateUrl "https://host/manifest.json"
#
# Uninstall: delete %LOCALAPPDATA%\Programs\AURA Desktop plus the
# "AURA Desktop.lnk" files in Start Menu / Desktop / Startup.

param(
    [switch]$Autostart,
    [switch]$Desktop,
    [switch]$Launch,
    [switch]$Kokoro,
    # Updates AUTOMATICOS por defecto: manifest ESTABLE del ultimo release
    # (alias latest/download de GitHub, siempre vigente). Instalar una vez
    # y las siguientes versiones llegan solas ( updater: tray + chat ->
    # download -> swap en el proximo boot ). Pasa -UpdateUrl "" para apagar.
    [string]$UpdateUrl = "https://github.com/namecode51x/Aura/releases/latest/download/manifest.json",
    [string]$Python = ""
)

$ErrorActionPreference = "Stop"

$source = Split-Path -Parent $PSScriptRoot
$auraSrc = Join-Path $source "aura"
if (!(Test-Path $auraSrc)) {
    throw "Ejecuta este script desde el repo (no encontre el paquete aura/ junto a scripts\)."
}

$installDir = Join-Path $env:LOCALAPPDATA "Programs\AURA Desktop"
$appRoot = Join-Path $installDir "app"
$venvDir = Join-Path $installDir ".venv"

Write-Host "== AURA Desktop: setup ==" -ForegroundColor Cyan
Write-Host "  origen : $source"
Write-Host "  destino: $installDir"

$running = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -and $_.CommandLine -match "run_aura|aura\.app" }
if ($running) {
    Write-Warning "Parece que AURA esta corriendo; se copian los archivos igual, pero reinicia AURA despues de instalar."
}

# -- 1) copy the app -----------------------------------------------------------
Write-Host "-- copiando la aplicacion..." -ForegroundColor Yellow
$null = New-Item -ItemType Directory -Force -Path $appRoot
foreach ($name in @("aura", "scripts", "assets")) {
    $null = robocopy (Join-Path $source $name) (Join-Path $appRoot $name) `
        /MIR /XD __pycache__ /NFL /NDL /NJH /NJS /NP
    if ($LASTEXITCODE -ge 8) {
        throw "robocopy fallo copiando $name (exit $LASTEXITCODE)."
    }
}
foreach ($file in @("requirements.txt", "requirements-kokoro.txt", "run_aura.py", "README.md")) {
    $src = Join-Path $source $file
    if (Test-Path $src) {
        Copy-Item -Force $src (Join-Path $appRoot $file)
    }
}

# -- 2) python -----------------------------------------------------------------
function Find-Python {
    param([string]$Hint)

    $candidates = @()
    if (Get-Command py -ErrorAction SilentlyContinue) {
        $candidates += "PYLAUNCHER"
    }
    $candidates += "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe"
    $candidates += "C:\Python312\python.exe"
    if ($Hint) { $candidates += $Hint }
    $candidates += (Get-ChildItem "$env:LOCALAPPDATA\Programs\Python\Python3*\python.exe" -ErrorAction SilentlyContinue).FullName
    $pathPython = (Get-Command python.exe -ErrorAction SilentlyContinue |
        Where-Object { $_.Source -notlike "*WindowsApps*" }).Source
    if ($pathPython) { $candidates += $pathPython }

    foreach ($candidate in ($candidates | Where-Object { $_ } | Select-Object -Unique)) {
        try {
            if ($candidate -eq "PYLAUNCHER") {
                $out = & py -3.12 -c "import sys; print(sys.executable)" 2>$null
            }
            elseif ($candidate -and (Test-Path $candidate)) {
                $out = & $candidate -c "import sys; print(sys.executable)" 2>$null
            }
            else { continue }
            $resolved = ($out | Select-Object -First 1)
            if ($LASTEXITCODE -eq 0 -and $resolved -and
                (Test-Path $resolved) -and
                $resolved -notlike "*WindowsApps*") {
                & $resolved -c "import sys; raise SystemExit(0 if sys.version_info[:2] == (3, 12) else 1)" 2>$null
                if ($LASTEXITCODE -ne 0) { continue }
                return $resolved
            }
        } catch { }
    }
    throw "AURA requiere Python 3.12 (64 bits). Instala Python 3.12 desde python.org y vuelve a ejecutar el setup; tambien puedes pasar -Python 'C:\ruta\Python312\python.exe'."
}

Write-Host "-- buscando Python..." -ForegroundColor Yellow
$pythonPath = Find-Python -Hint $Python
Write-Host "   usando: $pythonPath"

# -- 3) venv + deps ------------------------------------------------------------
Write-Host "-- preparando el entorno (.venv)..." -ForegroundColor Yellow
if (Test-Path "$venvDir\Scripts\python.exe") {
    & "$venvDir\Scripts\python.exe" -c "import sys; raise SystemExit(0 if sys.version_info[:2] == (3, 12) else 1)" 2>$null
    if ($LASTEXITCODE -ne 0) {
        Write-Host "   reemplazando el entorno incompatible por uno de Python 3.12..."
        & $pythonPath -m venv --clear $venvDir
        if ($LASTEXITCODE -ne 0) { throw "No pude recrear el entorno virtual con Python 3.12." }
    }
}
else {
    Write-Host "   creando el venv con Python 3.12..."
    & $pythonPath -m venv $venvDir
    if ($LASTEXITCODE -ne 0) { throw "python -m venv fallo (exit $LASTEXITCODE)." }
}
Write-Host "   instalando dependencias (puede tardar unos minutos)..."
& "$venvDir\Scripts\python.exe" -m pip install --disable-pip-version-check `
    -r (Join-Path $appRoot "requirements.txt")
if ($LASTEXITCODE -ne 0) { throw "pip install fallo (exit $LASTEXITCODE)." }

# -- 4) update source ---------------------------------------------------------
$dataDir = Join-Path $env:LOCALAPPDATA "AURA Desktop"
$null = New-Item -ItemType Directory -Force -Path $dataDir
$settingsPath = Join-Path $dataDir "settings.json"
$settings = $null
if (Test-Path $settingsPath) {
    try { $settings = Get-Content $settingsPath -Raw | ConvertFrom-Json } catch { }
}
if (!$settings) { $settings = [pscustomobject]@{ } }
if (!$settings.update) {
    $settings | Add-Member -MemberType NoteProperty -Name update `
        -Value ([pscustomobject]@{ url = ""; enabled = $true;
            auto_download = $true; check_seconds = 21600; last_check = 0;
            last_seen_version = "" }) -Force
}
if (!$settings.update.PSObject.Properties["url"]) {
    $settings.update | Add-Member -MemberType NoteProperty -Name url `
        -Value ""
}
if (!$settings.update.PSObject.Properties["enabled"]) {
    $settings.update | Add-Member -MemberType NoteProperty -Name enabled `
        -Value $true
}
if ($UpdateUrl) {
    $settings.update.url = $UpdateUrl
    $settings.update.enabled = $true
    Write-Host "   fuente de actualizaciones: $UpdateUrl" -ForegroundColor Green
}
else {
    $settings.update.url = ""
    $settings.update.enabled = $false
    Write-Host "   actualizaciones automaticas desactivadas" -ForegroundColor Yellow
}
$json = $settings | ConvertTo-Json -Depth 10
$utf8NoBom = New-Object -TypeName System.Text.UTF8Encoding `
    -ArgumentList $false
[System.IO.File]::WriteAllText($settingsPath, $json, $utf8NoBom)

# -- 5) shortcuts --------------------------------------------------------------
function New-Shortcut {
    param([string]$Where, [string]$Target, [string]$Arguments, [string]$WorkDir, [string]$Icon)

    $shell = New-Object -ComObject WScript.Shell
    $lnk = $shell.CreateShortcut($Where)
    $lnk.TargetPath = $Target
    $lnk.Arguments = $Arguments
    $lnk.WorkingDirectory = $WorkDir
    if ($Icon) { $lnk.IconLocation = $Icon }
    $lnk.Save()
}

Write-Host "-- creando accesos directos..." -ForegroundColor Yellow
# Interprete BASE (el `home` de pyvenv.cfg) + scripts/boot_aura.py: el .lnk
# ya no apunta al shim del venv (que dejaba un pythonw extra residente por
# lanzamiento). Stub monta sys.path del venv y corre run_aura en su proceso.
$pycfg = (Select-String -Path (Join-Path $venvDir "pyvenv.cfg") `
    -Pattern '^\s*home\s*=\s*(.+)$').Matches[0].Groups[1].Value.Trim()
$pythonw = Join-Path $pycfg "pythonw.exe"
if (-not (Test-Path $pythonw)) {
    Write-Warning "pythonw base no encontrado ($pycfg); fallback al shim del venv."
    $pythonw = "$venvDir\Scripts\pythonw.exe"
}
$scriptArgs = "`"$appRoot\scripts\boot_aura.py`""
$auraIcon = "$appRoot\assets\logo.ico"      # logo real de AURA, no el de python
$startMenu = [Environment]::GetFolderPath("Programs")
$desktopFolder = [Environment]::GetFolderPath("Desktop")
$startupFolder = [Environment]::GetFolderPath("Startup")

New-Shortcut -Where (Join-Path $startMenu "AURA Desktop.lnk") `
    -Target $pythonw -Arguments $scriptArgs `
    -WorkDir $appRoot -Icon $auraIcon
Write-Host "   menu inicio: AURA Desktop.lnk"
if ($Desktop) {
    New-Shortcut -Where (Join-Path $desktopFolder "AURA Desktop.lnk") `
        -Target $pythonw -Arguments $scriptArgs `
        -WorkDir $appRoot -Icon $auraIcon
    Write-Host "   escritorio: AURA Desktop.lnk"
}
if ($Autostart) {
    New-Shortcut -Where (Join-Path $startupFolder "AURA Desktop.lnk") `
        -Target $pythonw -Arguments "$scriptArgs --windows-sign-in" `
        -WorkDir $appRoot -Icon $auraIcon
    Write-Host "   autarranque: Startup\AURA Desktop.lnk"
}

# -- 5b) kokoro voice (optional) ------------------------------------------------
if ($Kokoro) {
    Write-Host "-- Kokoro: voz neural local (deps + ~340 MB de modelo)..." -ForegroundColor Yellow
    & "$venvDir\Scripts\python.exe" (Join-Path $appRoot "scripts\setup_kokoro.py") --install-deps
    if ($LASTEXITCODE -ne 0) {
        Write-Warning "Kokoro deps fallo; Aura sigue con la voz de Windows."
    } else {
        Write-Host "   descargando el modelo (progreso en consola; puede tardar mas de 30 min)..."
        & "$venvDir\Scripts\python.exe" (Join-Path $appRoot "scripts\setup_kokoro.py")
        if ($LASTEXITCODE -ne 0) {
            Write-Warning "la descarga de Kokoro fallo; re-corre el setup para reanudar."
        }
    }
}

if ($Launch) {
    Start-Process -FilePath (Join-Path $startMenu "AURA Desktop.lnk")
    Write-Host "AURA arrancando..." -ForegroundColor Green
}

Write-Host ""
Write-Host "== listo ==" -ForegroundColor Cyan
Write-Host "  app en: $appRoot"
Write-Host "  datos en: $(Join-Path $env:LOCALAPPDATA 'AURA Desktop')"
Write-Host "  abre con el acceso 'AURA Desktop' (o Ctrl+Alt+J dentro de la app)."
Write-Host "  desinstalar: borra '$installDir' y los .lnk de AURA Desktop."
