"""Capturas de la barra nativa + medicion de latencia (en esta maquina).

Genera en shots/:
  qbar_blur_idle.png        barra con blur-behind del DWM (backdrop real aqui),
                            vacia
  qbar_blur_text.png        con texto (hint ↵)
  qbar_blur_thinking.png    pensando (linea de acento)
  qbar_painted.png          modo de respaldo pintado 100% con QPainter
  qbar_full_*.png           escritorio completo con la barra abierta
Y reporta la latencia del camino REAL del atajo: open_bar encolado con
QMetaObject.invokeMethod desde un hilo NO Qt (exactamente lo que hace
HotkeyWorker.on_activate -> BarController.show_bar).

Convencia de hilos (regla dura del proyecto): UNA QApplication en el hilo
principal; TODOS los widgets, timers y capturas viven ahi. El hilo "atajo"
SOLO encola open_bar y toca cero widgets de Qt: la lectura de latencia la
hace un QTimer del hilo Qt, no el hilo medidor.
"""
from __future__ import annotations

import ctypes
import json
import os
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from aura import qbar  # noqa: E402

SHOTS = Path(__file__).resolve().parent.parent / "shots"


def shot_bar(win, name: str) -> None:
    from PIL import ImageGrab

    img = ImageGrab.grab()                      # pantalla completa (fisica)
    img.save(SHOTS / f"qbar_full_{name}.png")
    dpr = win.screen().devicePixelRatio()
    geo = win.frameGeometry()
    box = (int(geo.x() * dpr) - 40, int(geo.y() * dpr) - 40,
           int(geo.right() * dpr) + 40, int(geo.bottom() * dpr) + 40)
    img.crop(box).save(SHOTS / f"qbar_{name}.png")
    print("captura:", name, flush=True)


def main() -> int:
    SHOTS.mkdir(exist_ok=True)
    from PySide6.QtCore import QMetaObject, Qt, QTimer
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    Win = qbar.build_bar_window(anim_ms=None)   # animaciones reales
    win = Win(on_submit=lambda _t: None)
    results = {"effect": win._effect_mode(),
               "device_pixel_ratio": win.screen().devicePixelRatio()}
    poll = {"timer": None, "n": 0}

    def hurtkey_launch() -> None:
        """El hilo del atajo: solo encola (como BarController.show_bar)."""
        state["t0"] = time.perf_counter()

        def enqueuer() -> None:
            QMetaObject.invokeMethod(win, "open_bar",
                                     Qt.ConnectionType.QueuedConnection)
        threading.Thread(target=enqueuer, name="hotkey-sim",
                         daemon=True).start()

    state = {}

    def poll_latency() -> None:
        user32 = ctypes.windll.user32
        hwnd = int(win.winId())
        t0 = state.get("t0")
        if t0 is None:
            return
        poll["n"] += 1
        if win.isVisible() and win.isActiveWindow() \
                and user32.GetForegroundWindow() == hwnd:
            t1 = time.perf_counter()
            results["latency_visible_focused_ms"] = round((t1 - t0) * 1000, 1)
            results["foreground_ok"] = True
            poll["timer"].stop()
            print("latencia:",
                  json.dumps(results, default=str), flush=True)
            QTimer.singleShot(250, step2)
            return
        if poll["n"] > 300:                 # 3 s: nunca llego
            results["latency_visible_focused_ms"] = None
            results["foreground_ok"] = False
            results["visible_only_ms"] = None
            poll["timer"].stop()
            print("latencia: SIN FOCO (3 s de espera)", flush=True)
            QTimer.singleShot(50, step2)

    def step2() -> None:
        shot_bar(win, "blur_idle")
        win._input.setText("abre calculadora")
        QTimer.singleShot(350, step3)

    def step3() -> None:
        shot_bar(win, "blur_text")
        win.set_thinking(True)
        QTimer.singleShot(500, step4)

    def step4() -> None:
        shot_bar(win, "blur_thinking")
        win.set_thinking(False)
        win.close_without_send()
        QTimer.singleShot(500, step5)

    def step5() -> None:
        # modo pintado: ventana aparte forzada (respaldo Win10 sin DWM)
        PaintedWin = qbar.build_bar_window(forced_effect="painted")
        pw = PaintedWin(on_submit=lambda _t: None)
        pw.open_bar()
        pw._input.setText("hola de nuevo")

        def finish() -> None:
            shot_bar(pw, "painted")
            pw.close_without_send()
            QTimer.singleShot(400, app.quit)

        QTimer.singleShot(380, finish)

    timer = QTimer()
    timer.setInterval(10)
    timer.timeout.connect(poll_latency)
    poll["timer"] = timer
    QTimer.singleShot(300, lambda: (hurtkey_launch(), timer.start()))
    app.exec()
    print(json.dumps(results, indent=2), flush=True)
    # "foreground_ok" ya quedo registrado por el poller mientras la barra
    # estaba abierta; pedir foreground consecuentemente al cierre es falso.
    return 0 if results.get("foreground_ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
