"""Mide RAM/CPU en reposo del ARBOL de un proceso (padre + hijos).

Uso:  python scripts/measure_tree.py <PID> <segundos>
Imprime JSON: working set y private bytes sumados del arbol, CPU del arbol
(en segundos acumulados y % de un nucleo durante la ventana).

Sin psutil ni dependencias: lee via PowerShell Get-CimInstance (WorkingSet,
Private, ParentProcessId, KernelModeUserMode time). Sirve para comparar la
barra vieja (python + msedgewebview2.exe) contra la nueva (solo python).
"""
import json
import subprocess
import sys
import time


def snapshot() -> list[dict]:
    out = subprocess.run(
        ["powershell", "-NoProfile", "-Command",
         "Get-CimInstance Win32_Process | Select-Object ProcessId,"
         "ParentProcessId,Name,WorkingSetSize | ConvertTo-Json"
         " -Compress"],
        capture_output=True, text=True, timeout=60)
    data = json.loads(out.stdout or "[]")
    if isinstance(data, dict):
        data = [data]
    return data


def cpu_times(pids: set[int]) -> dict[int, float]:
    """CPU acumulada (kernel+usuario, segundos) por PID via Win32_Process."""
    out = subprocess.run(
        ["powershell", "-NoProfile", "-Command",
         "Get-Process | Select-Object Id,TotalProcessorTime | ConvertTo-Json"
         " -Compress"],
        capture_output=True, text=True, timeout=60)
    data = json.loads(out.stdout or "[]")
    if isinstance(data, dict):
        data = [data]
    times = {}
    for row in data:
        pid = int(row.get("Id") or 0)
        if pid in pids:
            total = row.get("TotalProcessorTime") or {}
            times[pid] = (float(total.get("Ticks") or 0)) / 10_000_000.0
    return times


def tree(pids: list[int], snap: list[dict]) -> set[int]:
    """Descendientes transitivos de los PIDs dados (incluidos ellos)."""
    want = set(pids)
    by_parent: dict[int, list[int]] = {}
    for row in snap:
        try:
            by_parent.setdefault(int(row["ParentProcessId"]), []).append(
                int(row["ProcessId"]))
        except (KeyError, TypeError, ValueError):
            continue
    frontier = list(want)
    while frontier:
        nxt = []
        for pid in frontier:
            for child in by_parent.get(pid, []):
                if child not in want:
                    want.add(child)
                    nxt.append(child)
        frontier = nxt
    return want


def measure(pids: list[int], seconds: int) -> dict:
    snap1 = snapshot()
    set1 = tree(pids, snap1)
    t1 = cpu_times(set1)
    time.sleep(seconds)
    snap2 = snapshot()
    set2 = tree(pids, snap2)
    t2 = cpu_times(set2)

    rows = {int(r["ProcessId"]): r for r in snap2
            if isinstance(r, dict) and "ProcessId" in r}
    # WorkingSetSize es la metrica comparable entre runs: la suma del arbol
    # (python + hijos WebView2 en la barra vieja; solo python en la nueva).
    ws = sum(int(rows[p]["WorkingSetSize"]) for p in set2 if p in rows)
    cpu_delta = sum(t2.get(p, 0.0) for p in set2) - sum(t1.get(p, 0.0)
                                                        for p in set1)
    by_name: dict[str, int] = {}
    for pid in sorted(set2):
        if pid in rows:
            name = str(rows[pid].get("Name") or "?")
            by_name[name] = by_name.get(name, 0) + int(rows[pid][
                "WorkingSetSize"])
    breakdown = {name: round(v / (1024 * 1024), 1)
                 for name, v in sorted(by_name.items())}
    return {
        "pids": sorted(set2),
        "n_processes": len(set2),
        "working_set_mb": round(ws / (1024 * 1024), 1),
        "working_set_by_name_mb": breakdown,
        "cpu_seconds_window": round(cpu_delta, 3),
        "cpu_pct_one_core": round(100.0 * cpu_delta / seconds, 2),
        "window_seconds": seconds,
    }


if __name__ == "__main__":
    pids = [int(a) for a in sys.argv[1].split(",")]
    seconds = int(sys.argv[2]) if len(sys.argv) > 2 else 20
    print(json.dumps(measure(pids, seconds), indent=2))
