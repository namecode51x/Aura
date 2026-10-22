"""Sim del camino completo del atajo SIN cruzar hilos con widgets:
hilo ajeno ENCOLA toggle_bar (igual que HotkeyWorker -> BarController);
todo el resto ocurre en el hilo Qt principal."""
import sys, threading, time, ctypes, traceback
sys.path.insert(0, '.')

def main():
    from PySide6.QtCore import QMetaObject, Qt, QTimer
    from PySide6.QtWidgets import QApplication
    from aura import qbar

    app = QApplication.instance() or QApplication([])
    sent = []
    Win = qbar.build_bar_window()
    win = Win(on_submit=sent.append)
    results = {}

    def hotkey():
        threading.Thread(target=lambda: QMetaObject.invokeMethod(
            win, 'toggle_bar', Qt.ConnectionType.QueuedConnection),
            name='hotkey', daemon=True).start()

    def step1():
        results['t0'] = time.perf_counter()
        hotkey()
        poll()

    def poll():
        user32 = ctypes.windll.user32
        if (win.isVisible() and win.isActiveWindow()
                and user32.GetForegroundWindow() == int(win.winId())):
            results['open_ms'] = round((time.perf_counter()
                                        - results['t0']) * 1000, 1)
            QTimer.singleShot(300, step_send)
            return
        results['n_polls'] = results.get('n_polls', 0) + 1
        if results['n_polls'] > 300:
            results['open_ms'] = None
            QTimer.singleShot(50, step_send)
            return
        QTimer.singleShot(10, poll)

    def step_send():
        win._input.setText('abridme spotify')
        QTimer.singleShot(200, step_send2)

    def step_send2():
        win._input.returnPressed.emit()
        QTimer.singleShot(600, step_two)

    def step_two():
        results['sent'] = list(sent)
        results['hidden_after_send'] = (not win.isVisible()
                                        and win.state == win.HIDDEN)
        hotkey()                              # abrir de nuevo
        QTimer.singleShot(700, step_three)

    def step_three():
        results['reopened'] = win.isVisible()
        win._input.setText('borrador sin enviar')
        hotkey()                              # abierto+activo -> cierra
        QTimer.singleShot(700, step_four)

    def step_four():
        results['draft_kept'] = win.retained_text()
        win._input.setText('')                # limpiar antes de seguir
        ok = (results['sent'] == ['abridme spotify']
              and results.get('hidden_after_send')
              and results.get('reopened')
              and results['draft_kept'] == 'borrador sin enviar')
        results['ok'] = ok
        import json
        print(json.dumps(results), flush=True)
        app.quit()

    QTimer.singleShot(300, step1)
    app.exec()
    return 0 if results.get('ok') else 1

try:
    raise SystemExit(main())
except Exception:
    traceback.print_exc()
    raise
