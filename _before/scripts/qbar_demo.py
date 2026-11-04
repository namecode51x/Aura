"""Demo en vivo de la barra nativa: el camino real del atajo + capturas.

Secuencia (todo en el hilo Qt; el hilo "atajo" solo encola):
  1. toggle encolado desde un hilo ajeno (t=0)
  2. capturas a ~40/90/180 ms (animacion de ENTRADA en pleno vuelo)
  3. captura asentada + texto escrito
  4. thinking on: captura con la linea ambar
  5. Enter (como enviar): captura a mitad de la animacion de SALIDA
  6. estado final: oculta, 0 timers, y reporte JSON
Capturas en shots/demo_*.png (recorte de la zona de la barra + full desktop).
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


def capture(win, name: str) -> None:
    """Full desktop + recorte justo de la barra (coords fisicas)."""
    from PIL import ImageGrab

    full = ImageGrab.grab()
    full.save(SHOTS / f"demo_{name}_full.png")
    dpr = win.screen().devicePixelRatio()
    geo = win.frameGeometry()
    px = (int(geo.x() * dpr) - 30, int(geo.y() * dpr) - 30,
          int(geo.right() * dpr) + 30, int(geo.bottom() * dpr) + 30)
    full.crop(px).save(SHOTS / f"demo_{name}.png")
    print(f"  captura demo_{name} (opacity={round(win.windowOpacity(), 2)})"
          f" state={win.state}", flush=True)


def main() -> int:
    from PySide6.QtCore import QMetaObject, Qt, QTimer
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    sent = []
    Win = qbar.build_bar_window()          # animaciones reales (140/100 ms)
    win = Win(on_submit=sent.append)
    log: dict = {"captures": []}

    def hotkey() -> None:
        # igual que HotkeyWorker.on_activate -> BarController.toggle()
        def fire() -> None:
            QMetaObject.invokeMethod(win, "toggle_bar",
                                     Qt.ConnectionType.QueuedConnection)
        threading.Thread(target=fire, name="hotkey", daemon=True).start()

    def stamp(name: str) -> None:
        capture(win, name)
        log["captures"].append(
            (name, round((time.perf_counter() - log["t0"]) * 1000, 1)))

    def step_open_start() -> None:
        log["t0"] = time.perf_counter()
        hotkey()
        QTimer.singleShot(40, lambda: stamp("open_40ms"))
        QTimer.singleShot(90, lambda: stamp("open_90ms"))
        QTimer.singleShot(200, step_open_done)

    def step_open_done() -> None:
        stamp("open_done")
        hotkey_check_focus()
        QTimer.singleShot(500, step_text)

    def hotkey_check_focus() -> None:
        user32 = ctypes.windll.user32
        log["focused"] = (win.isActiveWindow()
                          and user32.GetForegroundWindow() == int(win.winId()))

    def step_text() -> None:
        win._input.setText("abre spotify")
        QTimer.singleShot(400, step_think)

    def step_think() -> None:
        stamp("with_text")
        win.set_thinking(True)
        QTimer.singleShot(900, step_send)

    def step_send() -> None:
        win._input.returnPressed.emit()   # Enter: envia + animacion de salida
        QTimer.singleShot(45, lambda: stamp("closing_45ms"))
        QTimer.singleShot(600, step_final)

    def step_final() -> None:
        win.set_thinking(False)
        user32 = ctypes.windll.user32
        log["sent"] = sent
        log["final_visible"] = win.isVisible()
        log["final_state"] = win.state
        log["focused"] = bool(log.get("focused"))
        log["focused_during_open"] = log.pop("focused", False)
        log["timers_after"] = int(win._input._blink.isActive()) \
            + int(win._think.isActive()) + int(win._focus_grace.isActive())
        ok = (log["sent"] == ["abre spotify"] and not log["final_visible"]
              and log["final_state"] == win.HIDDEN
              and log["focused_during_open"] and log["timers_after"] == 0)
        log["ok"] = ok
        print(json.dumps({k: v for k, v in log.items() if k != "captures"},
                         ensure_ascii=False), flush=True)
        app.quit()

    QTimer.singleShot(400, step_open_start)
    app.exec()
    return 0 if log.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
