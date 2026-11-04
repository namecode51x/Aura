"""Prueba de ciclo: cientos de show/hide no deben crecer la memoria.

Corre en offscreen o en escritorio real (--real). Con animaciones aceleradas
(anim_ms=25) para ejercitar tambien los QPropertyAnimation de verdad.
Muestra el working set de ESTE proceso cada 50 ciclos y reporta el
crecimiento primer-vs-ultimo. Salida JSON.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from aura import qbar  # noqa: E402


class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
    _fields_ = [("cb", wt.DWORD), ("PageFaultCount", wt.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t)]


def rss_mb() -> float:
    pmc = PROCESS_MEMORY_COUNTERS()
    pmc.cb = ctypes.sizeof(pmc)
    k32 = ctypes.windll.kernel32
    k32.K32GetProcessMemoryInfo.argtypes = [
        wt.HANDLE, ctypes.POINTER(PROCESS_MEMORY_COUNTERS), wt.DWORD]
    k32.K32GetProcessMemoryInfo.restype = wt.BOOL
    handle = k32.GetCurrentProcess()
    if not k32.K32GetProcessMemoryInfo(handle, ctypes.byref(pmc), pmc.cb):
        # Windows viejo: psapi.dll clasico
        if not ctypes.windll.psapi.GetProcessMemoryInfo(
                handle, ctypes.byref(pmc), pmc.cb):
            return -1.0
    return pmc.WorkingSetSize / (1024 * 1024)


def main() -> int:
    cycles = int(os.environ.get("QBAR_CYCLES", "400"))
    real = "--real" in sys.argv
    if real:
        os.environ.pop("QT_QPA_PLATFORM", None)

    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    Win = qbar.build_bar_window(anim_ms=25)
    win = Win(on_submit=lambda _t: None)
    sent_growth = []

    def cycle(i: int) -> None:
        win.open_bar()
        win._input.setText(f"ciclo {i}")     # ejercita hint + retencion
        win.close_without_send()

    app.processEvents()
    for i in range(cycles):
        cycle(i)
        if i % 10 == 0:
            app.processEvents()              # drenar eventos acumulados
        if i % 50 == 0 or i == cycles - 1:
            app.processEvents()
            sent_growth.append((i, round(rss_mb(), 1)))

    # drena el cierre final (animacion asincrona) antes de medir estado
    for _ in range(40):
        if win.state == win.HIDDEN and not win.isVisible():
            break
        app.processEvents()
        app.thread().msleep(10)

    first = sent_growth[0][1]
    last = sent_growth[-1][1]
    growth = round(last - first, 1)
    print(json.dumps({
        "cycles": cycles,
        "mode": "real-desktop" if real else "offscreen",
        "rss_samples_mb": sent_growth,
        "rss_first_mb": first,
        "rss_last_mb": last,
        "growth_mb": growth,
        "final_state": win.state,
        "timers_alive": int(win._input._blink.isActive())
        + int(win._think.isActive()) + int(win._focus_grace.isActive()),
        "verdict": "OK" if growth <= 15 else "CRECE",
    }, indent=2))
    return 0 if growth <= 15 else 1


if __name__ == "__main__":
    raise SystemExit(main())
