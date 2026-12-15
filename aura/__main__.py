"""Entrada del controlador nativo de AURA.

`--overlay` sigue siendo proceso aparte: la animacion de voz es una ventana
PySide6 propia que no carga cerebro, audio ni TTS. Igual el `--hud`: el
panel Jarvis vive en SU proceso (PySide6, UDP 127.0.0.1:8740).
"""

import sys

if "--overlay" in sys.argv:
    # animacion de voz: proceso aparte (PySide6), sin cargar cerebro ni TTS
    from aura.overlay_visualizer import main as _overlay_main

    raise SystemExit(_overlay_main([a for a in sys.argv[1:] if a != "--overlay"]))

if "--hud" in sys.argv:
    # HUD Jarvis: proceso aparte (PySide6), sin cargar cerebro ni TTS
    from aura.hud import main as _hud_main

    raise SystemExit(_hud_main([a for a in sys.argv[1:] if a != "--hud"]))

from aura.app import main  # noqa: E402

if __name__ == "__main__":
    main()
