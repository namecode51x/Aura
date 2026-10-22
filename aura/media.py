"""Teclas multimedia y volumen del sistema (sin permiso, sin proceso extra).

Usa SendInput con los VK multimedia de Windows: afectan a la app que
esta reproduciendo ahora (Spotify, YouTube en foco, VLC...) igual que
si pulsaras la tecla del teclado. Nada de shell ni APIs con permisos:
es el mismo canal que tu propio teclado.
"""

from __future__ import annotations

import ctypes
from typing import Callable, Dict

# Multimedia + volumen (winuser.h)
VK_MEDIA_PLAY_PAUSE = 0xB3
VK_MEDIA_STOP = 0xB2
VK_MEDIA_NEXT_TRACK = 0xB0
VK_MEDIA_PREV_TRACK = 0xB1
VK_VOLUME_UP = 0xAF
VK_VOLUME_DOWN = 0xAE
VK_VOLUME_MUTE = 0xAD

MEDIA_ACTIONS: Dict[str, int] = {
    "play": VK_MEDIA_PLAY_PAUSE,
    "pause": VK_MEDIA_PLAY_PAUSE,
    "next": VK_MEDIA_NEXT_TRACK,
    "prev": VK_MEDIA_PREV_TRACK,
    "stop": VK_MEDIA_STOP,
    "volume_up": VK_VOLUME_UP,
    "volume_down": VK_VOLUME_DOWN,
    "mute": VK_VOLUME_MUTE,
}

_KEYUP = 0x0002          # KEYEVENTF_KEYUP


def press_key(vk: int, *, sender: Callable | None = None,
              map_vk: Callable[[int, int], int] | None = None) -> None:
    """Pulsa y suelta UNA tecla (multimedia/volumen) del sistema."""
    user32 = ctypes.windll.user32
    keybd = sender or user32.keybd_event
    msc = map_vk or user32.MapVirtualKeyW
    scan = int(msc(int(vk), 0) or 0)
    keybd(int(vk), scan, 0, 0)          # down
    keybd(int(vk), scan, _KEYUP, 0)     # up


def run_action(kind: str, *, press=None) -> bool:
    """Ejecuta 'play|pause|next|prev|stop|volume_up|volume_down|mute'.

    Devuelve True/False (False = no se reconoce la orden). Injection-safe:
    `press` permite tests sin teclado real.
    """
    vk = MEDIA_ACTIONS.get((kind or "").strip().lower())
    if vk is None:
        return False
    (press or press_key)(vk)
    return True


# Copia de voz corta para responder hablado, sin verbos de robot:
SPOKEN: Dict[str, str] = {
    "play": "Dale, reproduciendo.",
    "pause": "Pausa.",
    "next": "Pasa la cancion.",
    "prev": "A la anterior.",
    "stop": "Paro la musica.",
    "volume_up": "Subo el volumen.",
    "volume_down": "Bajo el volumen.",
    "mute": "Silencio.",
}
