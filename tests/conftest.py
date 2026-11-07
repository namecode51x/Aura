"""Stubs de integracion nativa para CI.

En el runner de GitHub (Windows Server headless, sin sesion de audio) las
llamadas WinRT reales de `mediasess` (GlobalSystemMediaTransportControls
Session Manager) hacen access-violation y tumban el proceso de pytest
completo sin dejar resumen. En CI (GITHUB_ACTIONS=true) se apaga el camino
WinRT real con stubs honestos: el de verdad se sigue probando en la
maquina dev, donde la suite completa corre con hardware real.

El bloqueo es a nivel de import (imports.meta_path): aunque alguna ruta
lograra re-cargar el manager lazy de `mediasess`, `import winsdk` falla
con ImportError y el modulo queda en modo "sin winsdk" (fallbacks None).
"""

import os
import sys

import pytest

if os.environ.get("GITHUB_ACTIONS") == "true":
    # `mediasess._Manager` None = "sin winsdk": snapshot/snapshot_current/
    # _command devuelven su fallback honesto (None/False) sin tocar WinRT.
    # Los tests que parchean `mediasess._Manager` con fakes siguen
    # funcionando igual (su patch gana sobre este default).
    import aura.mediasess as mediasess

    mediasess._Manager = None

    class _BlockedWinRT:
        """Import finder que rechaza winsdk en el runner headless."""

        def find_spec(self, fullname, path=None, target=None):
            if fullname == "winsdk" or fullname.startswith("winsdk."):
                raise ModuleNotFoundError(
                    "winsdk deshabilitado en CI (runner sin sesion de "
                    "audio); las llamadas WinRT reales hacen crash del "
                    "proceso completo. Stub de tests/conftest.py."
                )
            return None

    for hook in sys.meta_path:
        if isinstance(hook, _BlockedWinRT):
            break
    else:
        sys.meta_path.insert(0, _BlockedWinRT())
