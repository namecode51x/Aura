"""Global hotkey via native RegisterHotKey + GetMessageW loop (spec §2).

No polling of any kind: the OS wakes us on WM_HOTKEY. Only the hotkey itself
is intercepted; no keyboard hooks, no input recording.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import threading
from typing import Callable, Optional

WM_QUIT = 0x0012
WM_HOTKEY = 0x0312

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000   # avoid key-repeat storms while held

_ERROR_ALREADY_REGISTERED = 1409  # ERROR_HOTKEY_ALREADY_REGISTERED


class HotkeyError(Exception):
    """Spanish, user-facing hotkey problem."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


def _modifiers_and_key(combo: str) -> tuple[int, int]:
    """Parse 'Ctrl+Alt+J' into (modifiers, virtual key code)."""
    parts = [p.strip() for p in (combo or "").split("+") if p.strip()]
    if not parts:
        raise HotkeyError("Atajo vacio en settings.")
    mods = 0
    for name in parts[:-1]:
        mod = {"ctrl": MOD_CONTROL, "control": MOD_CONTROL,
               "alt": MOD_ALT, "shift": MOD_SHIFT,
               "win": MOD_WIN, "windows": MOD_WIN}.get(name.lower())
        if mod is None:
            raise HotkeyError(
                f"Modificador desconocido \"{name}\" en el atajo "
                f"\"{combo}\". Usa Ctrl, Alt, Shift o Win."
            )
        mods |= mod
    key = parts[-1]
    vk: int
    if len(key) == 1 and key.isalpha():
        vk = ord(key.upper())
    elif len(key) == 1 and key.isdigit():
        vk = ord(key)
    elif key.upper().startswith("F") and key[1:].isdigit():
        fn = int(key[1:])
        if not 1 <= fn <= 24:
            raise HotkeyError(f"Tecla de funcion invalida: \"{key}\".")
        vk = 0x70 + fn - 1
    elif key.lower() in ("space", "espacio"):
        vk = 0x20
    else:
        raise HotkeyError(
            f"Tecla invalida: \"{key}\". Usa una letra, un numero o F1..F24."
        )
    if mods == 0:
        raise HotkeyError(
            "El atajo debe incluir al menos un modificador (Ctrl, Alt, "
            "Shift o Win) para no interferir al escribir."
        )
    return mods, vk


class HotkeyWorker(threading.Thread):
    """Registers the hotkey on its own thread and waits in GetMessageW."""

    def __init__(self, combo: str, on_activate: Callable[[], None],
                 on_error: Callable[[str], None]) -> None:
        super().__init__(name="aura-hotkey", daemon=True)
        self._combo = combo
        self._on_activate = on_activate
        self._on_error = on_error
        self._thread_id: Optional[int] = None
        self._registered = threading.Event()

    @property
    def combo(self) -> str:
        return self._combo

    @property
    def registered_ok(self) -> bool:
        return self._registered.is_set()

    def run(self) -> None:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._thread_id = kernel32.GetCurrentThreadId()

        try:
            mods, vk = _modifiers_and_key(self._combo)
        except HotkeyError as exc:
            self._on_error(exc.message)
            return

        hotkey_id = 0xA978  # arbitrary private id
        ok = user32.RegisterHotKey(None, hotkey_id, mods | MOD_NOREPEAT, vk)
        if not ok:
            err = ctypes.get_last_error()
            if err == _ERROR_ALREADY_REGISTERED:
                self._on_error(
                    f"El atajo {self._combo} ya esta en uso por otra "
                    "aplicacion. Cambia la tecla en settings.json "
                    "(clave \"hotkey\")."
                )
            else:
                self._on_error(
                    f"No pude registrar el atajo {self._combo} "
                    f"(error de Windows {err})."
                )
            return
        self._registered.set()

        msg = wt.MSG()
        while True:
            ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if ret <= 0:          # WM_QUIT (0) or error (-1)
                break
            if msg.message == WM_HOTKEY:
                try:
                    self._on_activate()
                except Exception:  # never let the listener die
                    pass

        user32.UnregisterHotKey(None, hotkey_id)

    def stop(self) -> None:
        if self._thread_id:
            ctypes.WinDLL("user32").PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
            self.join(timeout=3)
