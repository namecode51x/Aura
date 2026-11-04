"""Single Windows instance guard (named mutex, no admin needed)."""

from __future__ import annotations

import ctypes

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

MUTEX_NAME = r"Local\AuraDesktopSingleInstance"
ERROR_ALREADY_EXISTS = 183
WAIT_OBJECT_0 = 0x00000000
#: el dueño del mutex MURIÓ colgado (zombie): la espera en sí lo libera
WAIT_ABANDONED = 0x00000080
WAIT_TIMEOUT = 0x00000102
#: cuánto esperar a una instancia viva que se está cerrando antes de rendirse
WAIT_FOR_EXIT_MS = 3000

_mutex_handle = None


def acquire() -> bool:
    """Acquire the per-user single-instance mutex. True -> we are the owner.

    Auto-recuperación: si el mutex ya existe puede ser (a) una instancia
    VIVA — esperamos unos segundos y nos rendimos con False — o (b) un
    mutex ABANDONADO por un proceso que murió colgado (terminate a medias:
    el administrador de tareas lo lista, pero el kernel no terminó de
    cerrarlo). La espera en sí lo libera y lo adoptamos
    (WAIT_OBJECT_0 / WAIT_ABANDONED). Sin esto, un zombie de la noche
    anterior dejaba a Aura sin poder arrancar JAMÁS («ya se está
    ejecutando») hasta reiniciar Windows.
    """
    global _mutex_handle
    if _mutex_handle is not None:
        return True
    handle = _kernel32.CreateMutexW(None, False, MUTEX_NAME)
    if not handle:
        return False
    # TOMAR OWNERSHIP ra el creador veril CreateMutexW NO da ownership;
    # sin este wait, un segundo proceso (err 183) lo adoptaría al
    # instante porque el mutex estaría sin dueño.
    first = _kernel32.WaitForSingleObject(
        handle,
        WAIT_FOR_EXIT_MS if ctypes.get_last_error()
        == ERROR_ALREADY_EXISTS else 0)
    if first in (WAIT_OBJECT_0, WAIT_ABANDONED):
        _mutex_handle = handle
        return True
    _kernel32.CloseHandle(handle)
    ctypes.set_last_error(0)
    return False


def release() -> None:
    global _mutex_handle
    if _mutex_handle:
        _kernel32.ReleaseMutex(_mutex_handle)
        _kernel32.CloseHandle(_mutex_handle)
        _mutex_handle = None
