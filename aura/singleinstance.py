"""Single Windows instance guard (named mutex, no admin needed)."""

from __future__ import annotations

import ctypes

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

MUTEX_NAME = r"Local\AuraDesktopSingleInstance"
ERROR_ALREADY_EXISTS = 183

_mutex_handle = None


def acquire() -> bool:
    """Acquire the per-user single-instance mutex. True -> we are the owner."""
    global _mutex_handle
    if _mutex_handle is not None:
        return True
    handle = _kernel32.CreateMutexW(None, False, MUTEX_NAME)
    if not handle:
        return False
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        # A handle was returned but another process owns it. Close ours.
        _kernel32.CloseHandle(handle)
        ctypes.set_last_error(0)
        return False
    _mutex_handle = handle
    return True


def release() -> None:
    global _mutex_handle
    if _mutex_handle:
        _kernel32.CloseHandle(_mutex_handle)
        _mutex_handle = None
