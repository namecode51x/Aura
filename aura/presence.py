"""Presence probes: how long the user has been idle, and fullscreen state.

Privacy boundary (non-negotiable):
    - Idle time comes from ``GetLastInputInfo`` only. We never read keystrokes,
      window titles, screen pixels, microphone audio or browse history.
    - Fullscreen detection compares the foreground window rect against its
      monitor with a small self-contained Win32 probe (no Qt import, so a
      proactive check does not load the connection-wave UI).
    - The probe is lazy and synchronous: the app calls it when a scheduled
      trigger fires or right before speaking. No polling loops live here.

Everything is injectable so tests can mock clock, idle and fullscreen state.
"""

from __future__ import annotations

import ctypes
import logging
import os
import time
from dataclasses import dataclass
from typing import Callable

log = logging.getLogger("aura.presence")

_GetLastInputInfo = None


def _load_get_last_input():
    global _GetLastInputInfo
    if _GetLastInputInfo is not None:
        return _GetLastInputInfo
    if os.name != "nt":
        _GetLastInputInfo = False
        return False
    try:
        class _LASTINPUTINFO(ctypes.Structure):
            _fields_ = (("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint))

        user32 = ctypes.windll.user32
        get_last = user32.GetLastInputInfo
        get_last.argtypes = [ctypes.POINTER(_LASTINPUTINFO)]
        get_last.restype = ctypes.c_int
        get_tick = ctypes.windll.kernel32.GetTickCount
        get_tick.restype = ctypes.c_uint32
        _GetLastInputInfo = (get_last, get_tick, _LASTINPUTINFO)
    except (AttributeError, OSError):       # pragma: no cover - non Windows
        log.debug("GetLastInputInfo unavailable", exc_info=True)
        _GetLastInputInfo = False
    return _GetLastInputInfo


def idle_seconds() -> float | None:
    """Seconds since the last keyboard/mouse input, or None if unavailable.

    Only reads the timestamp Windows exposes for the whole session; the input
    content itself is never touched.
    """
    loaded = _load_get_last_input()
    if not loaded:
        return None
    get_last, get_tick, structure = loaded
    try:
        info = structure(ctypes.sizeof(structure), 0)
        if not get_last(ctypes.byref(info)):
            return None
        elapsed_ms = (int(get_tick()) - int(info.dwTime)) & 0xFFFFFFFF
        return max(0.0, elapsed_ms / 1000.0)
    except Exception:                        # pragma: no cover - safety net
        log.debug("idle_seconds failed", exc_info=True)
        return None


def foreground_is_fullscreen() -> bool:
    """Detect a foreground window covering its monitor, including borderless
    games, without importing the Qt-based connection-wave module.

    Only class names from Windows' own desktop/taskbar shells are checked (to
    ignore the desktop background); no window title, text or pixel is read.
    """
    if os.name != "nt":
        return False
    try:
        from ctypes import wintypes

        user32 = ctypes.windll.user32

        class _Rect(ctypes.Structure):
            _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG),
                        ("right", wintypes.LONG), ("bottom", wintypes.LONG)]

        class _MonitorInfo(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", _Rect),
                        ("rcWork", _Rect), ("dwFlags", wintypes.DWORD)]

        user32.GetForegroundWindow.restype = wintypes.HWND
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return False
        class_name = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW.argtypes = [
            wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetClassNameW.restype = ctypes.c_int
        user32.GetClassNameW(hwnd, class_name, len(class_name))
        if class_name.value in ("Progman", "WorkerW", "Shell_TrayWnd",
                                "Shell_SecondaryTrayWnd"):
            return False
        rect = _Rect()
        user32.GetWindowRect.argtypes = [wintypes.HWND,
                                         ctypes.POINTER(_Rect)]
        user32.GetWindowRect.restype = wintypes.BOOL
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return False
        user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
        user32.MonitorFromWindow.restype = wintypes.HANDLE
        monitor = user32.MonitorFromWindow(hwnd, 2)
        info = _MonitorInfo()
        info.cbSize = ctypes.sizeof(info)
        user32.GetMonitorInfoW.argtypes = [
            wintypes.HANDLE, ctypes.POINTER(_MonitorInfo)]
        user32.GetMonitorInfoW.restype = wintypes.BOOL
        if not monitor or not user32.GetMonitorInfoW(monitor,
                                                     ctypes.byref(info)):
            return False
        bounds = info.rcMonitor
        return (rect.left <= bounds.left and rect.top <= bounds.top
                and rect.right >= bounds.right
                and rect.bottom >= bounds.bottom)
    except (AttributeError, OSError, ctypes.ArgumentError):
        log.debug("could not query fullscreen foreground window", exc_info=True)
        return False


@dataclass(frozen=True)
class Presence:
    idle_seconds: float | None
    fullscreen: bool
    at: float

    def is_away(self, threshold_seconds: float) -> bool:
        return (self.idle_seconds is not None
                and self.idle_seconds >= max(1.0, threshold_seconds))


class PresenceProbe:
    """Injectable snapshot of idle/fullscreen state (no polling)."""

    def __init__(self,
                 idle_fn: Callable[[], float | None] = idle_seconds,
                 fullscreen_fn: Callable[[], bool] = foreground_is_fullscreen,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._idle_fn = idle_fn
        self._fullscreen_fn = fullscreen_fn
        self._clock = clock

    def snapshot(self) -> Presence:
        idle = None
        try:
            idle = self._idle_fn()
        except Exception:                    # pragma: no cover - safety net
            log.debug("idle probe failed", exc_info=True)
        fullscreen = False
        try:
            fullscreen = bool(self._fullscreen_fn())
        except Exception:                    # pragma: no cover - safety net
            log.debug("fullscreen probe failed", exc_info=True)
        return Presence(idle_seconds=idle, fullscreen=fullscreen,
                        at=self._clock())
