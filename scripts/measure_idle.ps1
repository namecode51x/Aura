param(
    [ValidateSet("ACTIVA", "ATENTA", "DESCANSO", "AUSENTE-TRABAJANDO",
                 "DISABLED")]
    [string]$ExpectedState = "ACTIVA",
    [ValidateRange(3, 300)]
    [int]$Seconds = 10,
    [ValidateRange(0, 180)]
    [int]$WarmupSeconds = 10,
    [switch]$DisablePresence,
    [switch]$EnableOverlay,
    [switch]$SpeakBeforeRest
)

$ErrorActionPreference = "Stop"
$PresenceEnabled = -not $DisablePresence
$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$python = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $python)) {
    throw "No se encontró el intérprete del proyecto: $python"
}
if ($ExpectedState -eq "DISABLED" -and $PresenceEnabled) {
    throw "ExpectedState DISABLED requiere -DisablePresence."
}
if ($ExpectedState -ne "DISABLED" -and -not $PresenceEnabled) {
    throw "Con -DisablePresence, ExpectedState debe ser DISABLED."
}
if ($SpeakBeforeRest -and
    ($ExpectedState -ne "DESCANSO" -or -not $PresenceEnabled)) {
    throw "SpeakBeforeRest requiere presencia activada y ExpectedState DESCANSO."
}

$temp = Join-Path $env:TEMP (
    "AuraPresenceMeasure-" + [guid]::NewGuid().ToString("N"))
$data = Join-Path $temp "AURA Desktop"
$pidFile = Join-Path $temp "aura.pid"
$readyFile = Join-Path $temp "ready"
$beforeFile = Join-Path $temp "tts-loaded"
$continueFile = Join-Path $temp "continue-to-rest"
$afterFile = Join-Path $temp "tts-released"
$dbPath = Join-Path $data "aura.db"
$launcher = $null
$auraPid = $null
$savedEnv = @{}
$envNames = @(
    "LOCALAPPDATA", "PYTHONPATH", "AURA_MEASURE_PID_FILE",
    "AURA_MEASURE_READY_FILE", "AURA_MEASURE_TTS_BEFORE",
    "AURA_MEASURE_TTS_CONTINUE", "AURA_MEASURE_TTS_AFTER",
    "AURA_MEASURE_SPEAK_BEFORE_REST"
)

foreach ($name in $envNames) {
    $savedEnv[$name] = [Environment]::GetEnvironmentVariable($name, "Process")
}

function Get-PresenceState {
    $query = "import sys; from pathlib import Path; from aura.db import Database; db=Database(Path(sys.argv[1])); print(db.presence_state()['state']); db.close()"
    $value = & $python -c $query $dbPath
    if ($LASTEXITCODE -ne 0) {
        throw "No se pudo leer el estado persistido de Aura."
    }
    return (($value | Select-Object -Last 1).Trim())
}

function Measure-Process([string]$Label, [string]$State) {
    if ($PresenceEnabled) {
        $actualState = Get-PresenceState
        if ($actualState -ne $State) {
            throw "Se esperaba $State, pero SQLite informa $actualState."
        }
    }
    $processes = @((Get-Process -Id $auraPid -ErrorAction Stop))
    if ($EnableOverlay) {
        $overlayProcess = Get-CimInstance Win32_Process -Filter (
            "ParentProcessId = $auraPid") |
            Where-Object { $_.CommandLine -match "aura\.overlay_visualizer" } |
            Select-Object -First 1
        if ($null -eq $overlayProcess) {
            throw "No se encontró el proceso del overlay para medir."
        }
        $processes += Get-Process -Id $overlayProcess.ProcessId `
            -ErrorAction Stop
    }
    foreach ($process in $processes) {
        $process.Refresh()
    }
    $cpuStart = 0.0
    foreach ($process in $processes) {
        $cpuStart += $process.TotalProcessorTime.TotalMilliseconds
    }
    $watch = [Diagnostics.Stopwatch]::StartNew()
    Start-Sleep -Seconds $Seconds
    foreach ($process in $processes) {
        $process.Refresh()
    }
    $cpuEnd = 0.0
    $rssBytes = 0.0
    $privateBytes = 0.0
    foreach ($process in $processes) {
        $cpuEnd += $process.TotalProcessorTime.TotalMilliseconds
        $rssBytes += $process.WorkingSet64
        $privateBytes += $process.PrivateMemorySize64
    }
    $cpuMs = $cpuEnd - $cpuStart
    $cpuPercent = [math]::Round(
        100.0 * $cpuMs / $watch.Elapsed.TotalMilliseconds, 2)
    $rss = [math]::Round($rssBytes / 1MB, 1)
    $private = [math]::Round($privateBytes / 1MB, 1)
    if ($PresenceEnabled) {
        $actualState = Get-PresenceState
        if ($actualState -ne $State) {
            throw "El estado cambió durante la muestra: $actualState."
        }
    }
    $measuredPids = ($processes | ForEach-Object { $_.Id }) -join ","
    Write-Host "$Label PIDS=$measuredPids STATE=$State WINDOW_S=$([math]::Round($watch.Elapsed.TotalSeconds, 1)) RSS_MB=$rss PRIVATE_MB=$private CPU_PCT_ONE_CORE=$cpuPercent"
    return [pscustomobject]@{
        Label = $Label
        RssMB = $rss
        PrivateMB = $private
        CpuPercent = $cpuPercent
    }
}

try {
    New-Item -ItemType Directory -Path $data -Force | Out-Null
    $settings = @{
        hotkey = "Ctrl+Alt+Shift+F12"
        voice_input_mode = "off"
        wake_word_enabled = $false
        overlay_enabled = [bool]$EnableOverlay
        connection_wave_enabled = $false
        tts_warmup = $false
        tts_engine = $(if ($SpeakBeforeRest) { "sapi" } else { "edge" })
        autostart = $false
        proactive = @{ enabled = $false; onboarded = $true }
        update = @{ enabled = $false }
        presence = @{
            enabled = $PresenceEnabled
            attentive_after_seconds = 3600.0
            rest_after_seconds = 7200.0
        }
        twitch_watches = @()
    } | ConvertTo-Json -Depth 8
    [IO.File]::WriteAllText(
        (Join-Path $data "settings.json"), $settings,
        [Text.UTF8Encoding]::new($false))

    $env:LOCALAPPDATA = $temp
    $env:PYTHONPATH = $root
    $env:AURA_MEASURE_PID_FILE = $pidFile
    $env:AURA_MEASURE_READY_FILE = $readyFile
    $env:AURA_MEASURE_TTS_BEFORE = $beforeFile
    $env:AURA_MEASURE_TTS_CONTINUE = $continueFile
    $env:AURA_MEASURE_TTS_AFTER = $afterFile
    $env:AURA_MEASURE_SPEAK_BEFORE_REST = [string]$SpeakBeforeRest

    if ($PresenceEnabled) {
        $seedState = if ($SpeakBeforeRest) { "ACTIVA" } else {
            $ExpectedState
        }
        $seed = "import sys,time; from pathlib import Path; from aura.db import Database; db=Database(Path(sys.argv[1])); db.presence_state(); state=sys.argv[2]; reason={'ACTIVA':'chat_input','ATENTA':'inactivity_attentive','DESCANSO':'command_rest','AUSENTE-TRABAJANDO':'command_away'}[state]; db.presence_transition(state,reason,time.time(),activity=(state=='ACTIVA')); db.close()"
        & $python -c $seed $dbPath $seedState
        if ($LASTEXITCODE -ne 0) {
            throw "No se pudo preparar la base SQLite aislada."
        }
    }

    $bootstrap = @'
import os
import threading
import time
from pathlib import Path

Path(os.environ["AURA_MEASURE_PID_FILE"]).write_text(str(os.getpid()))
from aura import audio
audio.play_start_sound = lambda: None
from aura.app import AuraApp, main

_original_run = AuraApp.run
_speak_before_rest = os.environ.get(
    "AURA_MEASURE_SPEAK_BEFORE_REST", "False").lower() == "true"

def _measured_run(self):
    Path(os.environ["AURA_MEASURE_READY_FILE"]).write_text(
        "DISABLED" if self.presence_controller is None
        else self.presence_controller.state.mode.value)
    if _speak_before_rest:
        original_apply = self._apply_presence_state
        started = threading.Event()

        def speak_then_rest(current, *, reason="startup"):
            original_apply(current, reason=reason)
            if current.mode.value == "ACTIVA" and not started.is_set():
                started.set()
                threading.Thread(
                    target=load_voice_then_rest, args=(self,), daemon=True
                ).start()

        def load_voice_then_rest(app):
            app.tts.say("Prueba de voz antes del descanso.")
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                if (app.tts._engine is not None
                        and app.tts._queue.unfinished_tasks == 0
                        and not app._speaking):
                    break
                time.sleep(0.1)
            else:
                Path(os.environ["AURA_MEASURE_TTS_BEFORE"]).write_text(
                    "TTS_FAILED")
                return
            Path(os.environ["AURA_MEASURE_TTS_BEFORE"]).write_text("ready")
            deadline = time.monotonic() + 120
            while (not Path(os.environ["AURA_MEASURE_TTS_CONTINUE"]).exists()
                   and time.monotonic() < deadline):
                time.sleep(0.1)
            if not Path(os.environ["AURA_MEASURE_TTS_CONTINUE"]).exists():
                Path(os.environ["AURA_MEASURE_TTS_AFTER"]).write_text(
                    "CONTINUE_TIMEOUT")
                return
            app.presence_controller.rest(shush=True)
            deadline = time.monotonic() + 60
            while (app.tts._engine is not None
                   and time.monotonic() < deadline):
                time.sleep(0.1)
            if app.tts._engine is not None:
                Path(os.environ["AURA_MEASURE_TTS_AFTER"]).write_text(
                    "ENGINE_RELEASE_TIMEOUT")
                return
            Path(os.environ["AURA_MEASURE_TTS_AFTER"]).write_text(
                app.presence_controller.state.mode.value
                + ";engine_released=true")

        self._apply_presence_state = speak_then_rest
    return _original_run(self)

AuraApp.run = _measured_run
main()
'@
    $bootstrapPath = Join-Path $temp "measure_aura.py"
    [IO.File]::WriteAllText(
        $bootstrapPath, $bootstrap, [Text.UTF8Encoding]::new($false))
    $lifetime = [math]::Max(180, ($Seconds * 4) + 60)
    $launcher = Start-Process -FilePath $python `
        -ArgumentList @("-u", $bootstrapPath, "--smoke", "$lifetime") `
        -WorkingDirectory $root -PassThru -WindowStyle Hidden `
        -RedirectStandardOutput (Join-Path $temp "stdout.log") `
        -RedirectStandardError (Join-Path $temp "stderr.log")

    $deadline = (Get-Date).AddSeconds(60)
    while (-not (Test-Path -LiteralPath $pidFile) -and
           (Get-Date) -lt $deadline -and -not $launcher.HasExited) {
        Start-Sleep -Milliseconds 250
    }
    if (-not (Test-Path -LiteralPath $pidFile)) {
        throw "Aura no inició; revisa la configuración del atajo o la instancia previa."
    }
    $auraPid = [int](Get-Content -LiteralPath $pidFile -Raw)
    $process = Get-Process -Id $auraPid -ErrorAction Stop
    "AURA_PID=$auraPid PROCESS=$($process.ProcessName)"

    $deadline = (Get-Date).AddSeconds(60)
    while (-not (Test-Path -LiteralPath $readyFile) -and
           (Get-Date) -lt $deadline -and
           (Get-Process -Id $auraPid -ErrorAction SilentlyContinue)) {
        Start-Sleep -Milliseconds 250
    }
    if (-not (Test-Path -LiteralPath $readyFile)) {
        foreach ($logName in @("stdout.log", "stderr.log")) {
            $logPath = Join-Path $temp $logName
            if (Test-Path -LiteralPath $logPath) {
                $logText = Get-Content -LiteralPath $logPath -Raw
                if ($logText) {
                    Write-Host "$logName`:`n$logText"
                }
            }
        }
        throw "Aura no llegó a la inicialización de presencia."
    }
    if ($ExpectedState -eq "DISABLED") {
        if ((Get-Content -LiteralPath $readyFile -Raw).Trim() -ne "DISABLED") {
            throw "Aura inició presencia aunque se pidió desactivarla."
        }
        if ($WarmupSeconds -gt 0) {
            "WARMUP_SECONDS=$WarmupSeconds"
            Start-Sleep -Seconds $WarmupSeconds
        }
        Measure-Process "IDLE" "DISABLED"
    } elseif ($SpeakBeforeRest) {
        $deadline = (Get-Date).AddSeconds(90)
        while (-not (Test-Path -LiteralPath $beforeFile) -and
               (Get-Date) -lt $deadline -and
               (Get-Process -Id $auraPid -ErrorAction SilentlyContinue)) {
            Start-Sleep -Milliseconds 250
        }
        if (-not (Test-Path -LiteralPath $beforeFile)) {
            throw "El TTS no informó que terminó la frase: no se obtuvo muestra con modelo cargado."
        }
        if ((Get-Content -LiteralPath $beforeFile -Raw).Trim() -eq "TTS_FAILED") {
            throw "El motor TTS no pudo completar la frase de prueba."
        }
        $before = Measure-Process "TTS_LOADED" "ACTIVA"
        New-Item -ItemType File -Path $continueFile | Out-Null

        $deadline = (Get-Date).AddSeconds(90)
        while (-not (Test-Path -LiteralPath $afterFile) -and
               (Get-Date) -lt $deadline -and
               (Get-Process -Id $auraPid -ErrorAction SilentlyContinue)) {
            Start-Sleep -Milliseconds 250
        }
        if (-not (Test-Path -LiteralPath $afterFile)) {
            throw "El motor TTS no informó la liberación tras DESCANSO."
        }
        $releasedState = (Get-Content -LiteralPath $afterFile -Raw).Trim()
        if ($releasedState -ne "DESCANSO;engine_released=true") {
            throw "El motor de voz no se liberó como se esperaba: $releasedState."
        }
        $after = Measure-Process "TTS_RELEASED" "DESCANSO"
        "TTS_RSS_DELTA_MB=$([math]::Round($after.RssMB - $before.RssMB, 1))"
    } else {
        if ($WarmupSeconds -gt 0) {
            "WARMUP_SECONDS=$WarmupSeconds"
            Start-Sleep -Seconds $WarmupSeconds
        }
        Measure-Process "IDLE" $ExpectedState
    }
} finally {
    if ($auraPid -and
        (Get-Process -Id $auraPid -ErrorAction SilentlyContinue)) {
        Stop-Process -Id $auraPid -Force -ErrorAction SilentlyContinue
    }
    if ($launcher -and -not $launcher.HasExited) {
        Stop-Process -Id $launcher.Id -Force -ErrorAction SilentlyContinue
    }
    foreach ($name in $envNames) {
        [Environment]::SetEnvironmentVariable(
            $name, $savedEnv[$name], "Process")
    }
    if (Test-Path -LiteralPath $temp) {
        Remove-Item -LiteralPath $temp -Recurse -Force `
            -ErrorAction SilentlyContinue
    }
}
