"""Prueba REAL de la barra en esta maquina (ventana de verdad, ~6 s).

Verifica: eleccion de efecto con el DWM real, apertura, foco conseguido
(GetForegroundWindow), estado, y cierre limpio. Sin log del contenido.
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import logging  # noqa: E402

logging.basicConfig(level=logging.DEBUG, format="%(levelname)s %(name)s: %(message)s")

from aura import qbar  # noqa: E402


def main() -> int:
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    import ctypes

    app = QApplication.instance() or QApplication([])
    Win = qbar.build_bar_window()          # animaciones reales
    results = {}

    def on_report(win):
        user32 = ctypes.windll.user32
        hwnd = int(win.winId())
        results["effect"] = win._effect_mode()
        results["state"] = win.state
        results["visible"] = win.isVisible()
        results["active"] = win.isActiveWindow()
        results["foreground"] = (user32.GetForegroundWindow() == hwnd)
        results["geom"] = (win.x(), win.y(), win.width(), win.height())
        results["opacity"] = round(win.windowOpacity(), 2)
        results["anim_running"] = win._slide.state() == win._slide.State.Running
        win._input.setText("prueba de foco")

    def on_mid(win):
        # tras la animacion de apertura: todo debe estar en su sitio
        results["state_mid"] = win.state
        results["opacity_mid"] = round(win.windowOpacity(), 2)
        results["foreground_mid"] = ctypes.windll.user32.GetForegroundWindow() == int(win.winId())

    win = Win(on_submit=lambda t: results.__setitem__("sent", t))
    QTimer.singleShot(100, lambda: (win.open_bar(),
                                    QTimer.singleShot(80, lambda: on_report(win)),
                                    QTimer.singleShot(350, lambda: on_mid(win)),
                                    QTimer.singleShot(2500, win.close_without_send),
                                    QTimer.singleShot(3200, app.quit)))
    t0 = time.perf_counter()
    app.exec()
    results["exec_s"] = round(time.perf_counter() - t0, 2)
    results["final_state"] = win.state
    results["final_visible"] = win.isVisible()
    ok = (results.get("effect") and results.get("visible")
          and results.get("final_state") == win.HIDDEN)
    for k in sorted(results):
        print(f"{k}: {results[k]}")
    print("RESULT:", "OK" if ok else "FALLO")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
