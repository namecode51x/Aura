"""Smoke test del modulo qbar en modo offscreen (sin pantalla real).

Ejercicio rapido de: construccion, apertura/cierre instantaneo (anim 0),
retencion, thinking, envio, toggle y paintEvent con cada modo de efecto.
"""
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from aura import qbar  # noqa: E402


def main() -> int:
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    sent = []

    fails = []
    for effect in ("painted", "blur", "acrylic"):
        Win = qbar.build_bar_window(anim_ms=0, forced_effect=effect)
        win = Win(on_submit=sent.append, bar_w=700)   # 700 -> 680 (clamp)
        win.open_bar()
        app.processEvents()
        if win.state != win.OPEN:
            fails.append(f"{effect}: estado tras show = {win.state}")
        if win.width() != 680 + 2 * win._margin:
            fails.append(f"{effect}: ancho {win.width()} (esperado "
                         f"{680 + 2 * win._margin})")
        # escribir + retener al cerrar sin enviar
        win._input.setText("hola mundo")
        win.close_without_send()
        app.processEvents()
        if win.state != win.HIDDEN or win.isVisible():
            fails.append(f"{effect}: no se escondio")
        if win.retained_text() != "hola mundo":
            fails.append(f"{effect}: texto no retenido")
        # reabrir: conserva el texto y envia con Enter
        win.open_bar()
        app.processEvents()
        if win._input.text() != "hola mundo":
            fails.append(f"{effect}: texto no restaurado")
        win._input.returnPressed.emit()
        app.processEvents()
        if sent != ["hola mundo"]:
            fails.append(f"{effect}: no se envio: {sent}")
        sent.clear()
        if win.retained_text():
            fails.append(f"{effect}: retencion no limpia tras enviar")
        # thinking mientras visible: sin explotar
        win.open_bar()
        app.processEvents()
        win.set_thinking(True)
        app.processEvents()
        for _ in range(5):
            win._tick_think()
        _ = win.grab()                    # pinta con thinking + hint
        win.set_thinking(False)
        win.toggle_bar()                  # visible+activo->cierra
        app.processEvents()
        win.toggle_bar()                  # oculto->abre
        app.processEvents()
        win.close_without_send()
        app.processEvents()
        win.deleteLater()
    app.processEvents()

    if fails:
        print("FALLOS:")
        for f in fails:
            print(" -", f)
        return 1
    print("smoke qbar OK (painted/blur/acrylic, offscreen)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
