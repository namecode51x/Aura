"""Entrada del controlador nativo de AURA.

`--overlay` sigue siendo proceso aparte: la animacion de voz es una ventana
PySide6 propia que no carga cerebro, audio ni TTS.
"""

import sys

if "--overlay" in sys.argv:
    # animacion de voz: proceso aparte (PySide6), sin cargar cerebro ni TTS
    from aura.overlay_visualizer import main as _overlay_main

    raise SystemExit(_overlay_main([a for a in sys.argv[1:] if a != "--overlay"]))

from aura.app import main  # noqa: E402

if __name__ == "__main__":
    main()
