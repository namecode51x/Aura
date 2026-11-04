$ErrorActionPreference = 'Stop'

$desktop = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$root = (Resolve-Path (Join-Path $desktop '..')).Path
$python = Join-Path $root '.venv\Scripts\python.exe'
$modelSource = Join-Path $env:LOCALAPPDATA 'AURA Desktop\models\vosk-model-small-es-0.42'
$speakerModelSource = Join-Path $env:LOCALAPPDATA 'AURA Desktop\models\vosk-model-spk-0.4'
$output = Join-Path $desktop 'build\python'
$work = Join-Path $desktop 'build\pyinstaller-work'
$spec = Join-Path $desktop 'build\pyinstaller-spec'

if (-not (Test-Path $python -PathType Leaf)) {
    throw "No se encontró el Python del proyecto: $python"
}
if (-not (Test-Path $modelSource -PathType Container)) {
    throw "No se encontró el modelo Vosk español: $modelSource. Ejecuta scripts\setup_wake_word.py desde la raíz."
}
if (-not (Test-Path $speakerModelSource -PathType Container)) {
    & $python (Join-Path $root 'scripts\setup_speaker_model.py')
    if ($LASTEXITCODE -ne 0) {
        throw "No se pudo descargar el modelo local de identidad de voz (código $LASTEXITCODE)."
    }
}

New-Item -ItemType Directory -Force -Path $output, $work, $spec | Out-Null
$common = @(
    '--clean',
    '--noconfirm',
    '--onefile',
    '--distpath', $output,
    '--workpath', $work,
    '--specpath', $spec,
    '--paths', $root,
    '--collect-all', 'vosk',
    '--hidden-import', 'sounddevice',
    '--add-data', "$root\assets;assets",
    '--add-data', "$root\aura\skills;aura\skills"
)

$controllerOptions = @(
    '--collect-submodules', 'aura',
    '--collect-all', 'keyring',
    '--collect-all', 'pystray',
    '--collect-all', 'PIL'
)

& $python -m PyInstaller @common @controllerOptions `
    --name aura-controller-worker `
    (Join-Path $desktop 'electron\main\aura-controller-worker.py')
if ($LASTEXITCODE -ne 0) {
    throw "No se pudo empaquetar el controlador de Aura (código $LASTEXITCODE)."
}

& $python -m PyInstaller @common `
    --name aura-wake-word-worker `
    (Join-Path $desktop 'electron\main\wake-word-worker.py')
if ($LASTEXITCODE -ne 0) {
    throw "No se pudo empaquetar el detector de voz (código $LASTEXITCODE)."
}

& $python -m PyInstaller `
    --clean `
    --noconfirm `
    --onefile `
    --distpath $output `
    --workpath $work `
    --specpath $spec `
    --paths $root `
    --collect-all winsdk `
    --name aura-media-session-worker `
    (Join-Path $desktop 'electron\main\media-session-worker.py')
if ($LASTEXITCODE -ne 0) {
    throw "No se pudo empaquetar el control multimedia (código $LASTEXITCODE)."
}

$modelDestination = Join-Path $output 'models\vosk-model-small-es-0.42'
New-Item -ItemType Directory -Force -Path (Split-Path $modelDestination -Parent) | Out-Null
Copy-Item -Path $modelSource -Destination $modelDestination -Recurse -Force
$speakerModelDestination = Join-Path $output 'models\vosk-model-spk-0.4'
Copy-Item -Path $speakerModelSource -Destination $speakerModelDestination -Recurse -Force

Write-Output "Python workers and Vosk model ready in $output"
