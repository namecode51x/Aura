"""Stubs de integracion nativa para CI.

En el runner de GitHub (Windows Server headless, sin sesion de audio) las
llamadas WinRT reales de `mediasess` (GlobalSystemMediaTransportControls
Session Manager) hacen access-violation y tumban el proceso de pytest
completo sin dejar resumen. En CI (GITHUB_ACTIONS=true) se apaga el camino
WinRT real con stubs honestos: el de verdad se sigue probando en la
maquina dev, donde la suite completa corre con hardware real.
"""

import os

import pytest

if os.environ.get("GITHUB_ACTIONS") == "true":
    # `_get_manager` solo se molesta en cargar winsdk si `_Manager` es la
    # sentinel `_MANAGER_UNLOADED`; al dejarlo en None una sola vez aca,
    # snapshot/snapshot_current/_command y derivadas devuelven su fallback
    # honesto (None/False) sin tocar WinRT real, y los tests que parchean
    # `mediasess._Manager` con fakes siguen funcionando igual (su patch
    # gana sobre este default). Esto evita el access violation de WinRT
    # (request_async) en los runners headless de GitHub.
    import aura.mediasess as mediasess

    mediasess._Manager = None
