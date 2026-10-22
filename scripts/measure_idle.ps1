# Reports AURA Desktop process RAM and CPU over an idle window (spec §0).
# The app must be running (see scripts\aura.ps1 on how to start it).
#
# Usage:  powershell -ExecutionPolicy Bypass -File scripts\measure_idle.ps1
#         powershell -ExecutionPolicy Bypass -File scripts\measure_idle.ps1 -Seconds 90

param(
    [int]$Seconds = 60
)

$ErrorActionPreference = "Stop"

function Find-Aura {
    Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'" |
        Where-Object { $_.CommandLine -match 'aura' } |
        Select-Object -First 1
}

$procCandidates = Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'" |
    Where-Object { $_.CommandLine -match 'aura' } |
    Sort-Object WorkingSetSize -Descending
if (-not $procCandidates) {
    Write-Host "No AURA Desktop process found. Launch scripts\aura.ps1 first."
    exit 1
}
# On Python 3.12 the venv may add a tiny launcher-stub parent process; the
# real AURA interpreter is the one with the largest working set. We report
# every matching process so nothing hides.
$proc = $procCandidates[0]

function Sample($procId) {
    $p = Get-Process -Id $procId -ErrorAction Stop
    [ordered]@{
        WorkingSetMB = [math]::Round($p.WorkingSet64 / 1MB, 2)
        PrivateMB    = [math]::Round($p.PrivateMemorySize64 / 1MB, 2)
        Threads      = $p.Threads.Count
        CPUsec       = [math]::Round($p.TotalProcessorTime.TotalSeconds, 3)
    }
}

$id = $proc.ProcessId
$start = Sample $id
Start-Sleep -Seconds $Seconds
$end = Sample $id

$cpuDelta = [math]::Round(($end.CPUsec - $start.CPUsec), 3)
$cpuPct   = [math]::Round((100.0 * $cpuDelta / $Seconds), 2)

Write-Host "=== AURA Desktop idle report (window $Seconds s) ==="
Write-Host ("Process ID       : {0}" -f $id)
Write-Host ("RAM (WorkingSet) : {0} MB  (start: {1} MB)" -f $end.WorkingSetMB, $start.WorkingSetMB)
Write-Host ("RAM (Private)    : {0} MB" -f $end.PrivateMB)
Write-Host ("CPU over window  : {0} s  (~{1}% of one core)" -f $cpuDelta, $cpuPct)
Write-Host ("Threads          : {0}" -f $end.Threads)
if ($procCandidates.Count -gt 1) {
    Write-Host ("Note             : {0} processes matched 'aura' (Python 3.12 venv launcher stub + real interpreter); the numbers above are the real interpreter." -f $procCandidates.Count)
    $stubWs = [math]::Round((( $procCandidates | Select-Object -Skip 1 | ForEach-Object { $_.WorkingSetSize } | Measure-Object -Sum).Sum) / 1MB, 2)
    Write-Host ("Stub launcher RAM: {0} MB (sum if several)" -f $stubWs)
}

[pscustomobject]@{
    process_id              = $id
    ram_working_set_mb      = $end.WorkingSetMB
    ram_private_mb          = $end.PrivateMB
    cpu_seconds_over_window = $cpuDelta
    cpu_percent_of_one_core = $cpuPct
    sample_seconds          = $Seconds
} | ConvertTo-Json
