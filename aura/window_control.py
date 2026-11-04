"""Activate an already-open Windows window by its visible title."""

from __future__ import annotations

import ctypes
import difflib
from dataclasses import dataclass

from aura.launcher import normalize


@dataclass(frozen=True)
class WindowMatch:
    handle: int
    title: str
    score: float


def activate_window(query: str) -> tuple[bool, str]:
    if not hasattr(ctypes, "windll"):
        return False, "El cambio de ventana solo está disponible en Windows."
    user32 = ctypes.windll.user32
    enum_proc = ctypes.WINFUNCTYPE(
        ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    user32.EnumWindows.argtypes = (enum_proc, ctypes.c_void_p)
    user32.EnumWindows.restype = ctypes.c_bool
    user32.GetWindowTextLengthW.argtypes = (ctypes.c_void_p,)
    user32.GetWindowTextW.argtypes = (
        ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int)
    user32.IsWindowVisible.argtypes = (ctypes.c_void_p,)
    user32.ShowWindow.argtypes = (ctypes.c_void_p, ctypes.c_int)
    user32.SetForegroundWindow.argtypes = (ctypes.c_void_p,)
    candidates: list[WindowMatch] = []
    needle = normalize(query)

    def collect(handle, _):
        if not user32.IsWindowVisible(handle):
            return True
        length = user32.GetWindowTextLengthW(handle)
        if not length or length > 1024:
            return True
        title_buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(handle, title_buffer, length + 1)
        title = title_buffer.value.strip()
        normalized = normalize(title)
        if title and normalized not in {"aura", "aura assistant"}:
            score = (1.0 if needle == normalized else
                     0.9 if needle and needle in normalized else
                     difflib.SequenceMatcher(
                         None, needle, normalized).ratio())
            if score >= 0.52:
                candidates.append(WindowMatch(int(handle), title, score))
        return True

    callback = enum_proc(collect)
    if not user32.EnumWindows(callback, 0) or not candidates:
        return False, f"No encontré una ventana abierta de «{query}»."
    candidates.sort(key=lambda item: (-item.score, item.title.casefold()))
    best = candidates[0]
    if len(candidates) > 1 and best.score - candidates[1].score <= 0.08:
        names = ", ".join(f"«{item.title}»" for item in candidates[:4])
        return False, "Encontré varias ventanas: " + names + ". Dime cuál."
    user32.ShowWindow(best.handle, 9)
    if not user32.SetForegroundWindow(best.handle):
        return False, f"Windows no permitió traer «{best.title}» al frente."
    return True, f"Listo, cambié a «{best.title}»."
