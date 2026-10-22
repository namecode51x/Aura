"""Entrada de AURA.

La ventana de la barra WebView2 (pywebview) fue ELIMINADA: la barra rapida
es NATIVA (PySide6, aura.qbar) y la interfaz web se abre en el navegador del
usuario, nunca en un proceso satelite con msedgewebview2.exe.

`--overlay` sigue siendo proceso aparte: la animacion de voz es una ventana
PySide6 propia que no carga cerebro, audio ni TTS.
"""

import sys

if "--bar-window" in sys.argv:
    # Comando de la ventana vieja: ya no existe. Aviso honesto y fuera.
    print("AURA: la ventana WebView2 fue eliminada; la barra ahora es "
          "nativa (PySide6) y la web vive en tu navegador.", file=sys.stderr)
    raise SystemExit(2)

if "--overlay" in sys.argv:
    # animacion de voz: proceso aparte (PySide6), sin cargar cerebro ni TTS
    from aura.overlay_visualizer import main as _overlay_main

    raise SystemExit(_overlay_main([a for a in sys.argv[1:] if a != "--overlay"]))

from aura.app import main  # noqa: E402

if __name__ == "__main__":
    main()
