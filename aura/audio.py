"""Reproducción de sonidos de AURA (solo Windows, stdlib vía winmm).

Soporta MP3/WAV sin instalar dependencias extra: usa MCI a través de ctypes.
"""

from __future__ import annotations

import ctypes
import sys
from pathlib import Path

if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
    _ROOT = Path(sys._MEIPASS)
else:
    _ROOT = Path(__file__).resolve().parent.parent


def _mci(command: str) -> int:
    buf = ctypes.create_unicode_buffer(command, 1024)
    return ctypes.windll.winmm.mciSendStringW(buf, None, 0, None)


def play_start_sound() -> None:
    """Reproduce assets/start.mp3 al arrancar Aura. Nunca falla fuerte."""
    path = _ROOT / "assets" / "start.mp3"
    if not path.is_file():
        return
    try:
        _mci(f'open "{path}" type mpegvideo alias aura_start')
        _mci("play aura_start")
    except Exception:
        # Sonido opcional: si falla, Aura sigue arrancando igual.
        pass
