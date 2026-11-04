# Mide arranque real, RSS en reposo y CPU en reposo de AURA.
$ErrorActionPreference = "Stop"
$root = "D:\Proyectos\Aura-Asistente"
Set-Location $root
$log = Join-Path $env:LOCALAPPDATA "AURA Desktop\logs\aura.log"
$sw = [Diagnostics.Stopwatch]::StartNew()
$p = Start-Process -FilePath "$root\.venv\Scripts\python.exe" `
    -ArgumentList "run_aura.py" -PassThru -WindowStyle Hidden
$ready = $false
while ($sw.Elapsed.TotalSeconds -lt 60) {
    try {
        $c = New-Object Net.Sockets.TcpClient
        $c.Connect("127.0.0.1", 8737)
        $c.Close()
        $ready = $true
        break
    } catch {
        Start-Sleep -Milliseconds 100
    }
}
$startup = $sw.Elapsed.TotalSeconds
Start-Sleep -Seconds 12
$p.Refresh()
$rss = [math]::Round($p.WorkingSet64 / 1MB, 1)
$cpu1 = $p.TotalProcessorTime.TotalMilliseconds
Start-Sleep -Seconds 10
$p.Refresh()
$cpu2 = $p.TotalProcessorTime.TotalMilliseconds
$cpuPct = [math]::Round(($cpu2 - $cpu1) / 10000, 2)
"READY=$ready STARTUP_S=$([math]::Round($startup, 2)) RSS_MB=$rss CPU_PCT_ONE_CORE=$cpuPct PID=$($p.Id)"
if (Test-Path $log) {
    "--- log (tail) ---"
    Get-Content $log -Tail 30
}
