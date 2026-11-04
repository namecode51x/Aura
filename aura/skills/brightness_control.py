"""Set Windows monitor brightness through the fixed WMI brightness interface."""

from __future__ import annotations

import subprocess

from aura.skill_registry import SkillContext, SkillResult


def execute(arguments: dict, context: SkillContext) -> SkillResult:
    if context.cancel_event.is_set():
        return SkillResult(False, [], "Acción cancelada.", "cancelled")
    percent = arguments.get("percent")
    adjustment = arguments.get("adjustment")
    if percent is None and adjustment is None:
        return SkillResult(False, [], "Indica el porcentaje de brillo.",
                           "missing_value")
    if adjustment is not None:
        script = (
            "$ErrorActionPreference='Stop'; "
            "$b=Get-CimInstance -Namespace root/WMI "
            "-ClassName WmiMonitorBrightness | Select-Object -First 1; "
            "if (-not $b) { throw 'No se encontró un monitor compatible.' }; "
            f"$p=[Math]::Max(0,[Math]::Min(100,"
            f"[int]$b.CurrentBrightness+({int(adjustment)}))); "
            "$m=Get-CimInstance -Namespace root/WMI "
            "-ClassName WmiMonitorBrightnessMethods; "
            "if (-not $m) { throw 'El monitor no permite ajustar brillo.' }; "
            "$m | ForEach-Object { Invoke-CimMethod -InputObject $_ "
            "-MethodName WmiSetBrightness -Arguments @{Timeout=1; "
            "Brightness=$p} | Out-Null }; Write-Output $p"
        )
    else:
        script = (
            "$ErrorActionPreference='Stop'; "
            "$m=Get-CimInstance -Namespace root/WMI "
            "-ClassName WmiMonitorBrightnessMethods; "
            "if (-not $m) { throw 'No se encontró un monitor compatible.' }; "
            "$m | ForEach-Object { Invoke-CimMethod -InputObject $_ "
            "-MethodName WmiSetBrightness -Arguments @{Timeout=1; "
            f"Brightness={int(percent)}" + "} | Out-Null }; "
            f"Write-Output '{int(percent)}'"
        )
    try:
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive",
             "-Command", script],
            capture_output=True, text=True, timeout=15, shell=False)
    except (OSError, subprocess.SubprocessError) as exc:
        return SkillResult(False, [], f"No pude cambiar el brillo: {exc}",
                           "brightness_failed")
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or
                  "Windows no encontró un monitor compatible.").strip()
        return SkillResult(False, [], f"No pude cambiar el brillo: {detail}",
                           "brightness_failed")
    if adjustment is not None:
        applied = (proc.stdout or "").strip().splitlines()
        if not applied or not applied[-1].strip().isdigit():
            return SkillResult(
                False, [], "Windows no confirmó el nivel de brillo aplicado.",
                "brightness_unverified")
        percent = int(applied[-1].strip())
    return SkillResult(True, [f"brightness_percent={percent}"],
                       f"Brillo ajustado al {percent}%.", verified=True)
