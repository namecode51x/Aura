$appPid = 1984
$overlayPid = 13292
$p = Get-Process -Id $appPid
$o = Get-Process -Id $overlayPid
$app1 = $p.TotalProcessorTime.TotalMilliseconds
$ov1 = $o.TotalProcessorTime.TotalMilliseconds
Start-Sleep -Seconds 15
$p.Refresh()
$o.Refresh()
$app2 = $p.TotalProcessorTime.TotalMilliseconds
$ov2 = $o.TotalProcessorTime.TotalMilliseconds
"APP_RSS_MB=" + [math]::Round($p.WorkingSet64 / 1MB, 1)
"OVERLAY_RSS_MB=" + [math]::Round($o.WorkingSet64 / 1MB, 1)
"APP_CPU_15s_ms=" + ($app2 - $app1)
"OVERLAY_CPU_15s_ms=" + ($ov2 - $ov1)
"APP_CPU_PCT_ONE_CORE=" + [math]::Round(($app2 - $app1) / 150, 2)
"OVERLAY_CPU_PCT_ONE_CORE=" + [math]::Round(($ov2 - $ov1) / 150, 2)
