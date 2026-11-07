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
import math
import os
import threading
import time
from dataclasses import dataclass
from enum import Enum
from typing import Any, Callable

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


class PresenceMode(str, Enum):
    ACTIVE = "ACTIVA"
    ATTENTIVE = "ATENTA"
    RESTING = "DESCANSO"
    AWAY_WORKING = "AUSENTE-TRABAJANDO"


@dataclass(frozen=True)
class PresenceRecord:
    mode: PresenceMode
    reason: str
    changed_at: float
    last_activity_at: float


PRESENCE_DEFAULTS = {
    "attentive_after_seconds": 120.0,
    "rest_after_seconds": 600.0,
}

_REASONS = frozenset({
    "startup", "chat_input", "hotkey", "wake_word", "tray",
    "inactivity_attentive", "inactivity_rest", "command_rest",
    "command_shush", "command_away", "command_return", "declined_offer",
})
_FAREWELLS = (
    "Paso a descanso. Llámame cuando me necesites.",
    "Quedo en reposo; basta con decir «Aura» o usar el atajo.",
    "Me retiro a descansar. Aquí estaré cuando me llames.",
)


def _presence_timer(delay: float, callback: Callable[[], None]) -> Any:
    timer = threading.Timer(max(0.1, delay), callback)
    timer.daemon = True
    timer.start()
    return timer


class PresenceController:
    """Persistent, event-driven presence state with one idle deadline timer."""

    def __init__(
        self,
        database: Any,
        settings: Any = None,
        *,
        clock: Callable[[], float] = time.time,
        timer_factory: Callable[[float, Callable[[], None]], Any] | None = None,
        on_change: Callable[[PresenceRecord, PresenceRecord, str], None]
        | None = None,
        on_error: Callable[[str], None] | None = None,
    ) -> None:
        self._db = database
        self._settings = settings
        self._clock = clock
        self._timer_factory = timer_factory or _presence_timer
        self._on_change = on_change or (lambda old, new, reason: None)
        self._on_error = on_error or (lambda message: None)
        self._lock = threading.RLock()
        self._timer: Any = None
        self._started = False
        self._farewell_index = -1

    @property
    def state(self) -> PresenceRecord:
        row = self._db.presence_state(now=self._clock())
        return PresenceRecord(
            PresenceMode(row["state"]), str(row["reason"]),
            float(row["changed_at"]), float(row["last_activity_at"]))

    def start(self) -> PresenceRecord:
        now = self._clock()
        with self._lock:
            if self._started:
                return self.state
            self._started = True
        self._db.presence_state(now=now)
        self.advance(now=now)
        return self.state

    def close(self) -> None:
        with self._lock:
            self._started = False
            self._cancel_timer_locked()

    def user_activity(self, source: str = "chat") -> PresenceRecord:
        reasons = {
            "chat": "chat_input",
            "hotkey": "hotkey",
            "wake_word": "wake_word",
            "tray": "tray",
        }
        try:
            reason = reasons[source]
        except KeyError as exc:
            raise ValueError("Origen de actividad no reconocido.") from exc
        return self._set(PresenceMode.ACTIVE, reason, activity=True)

    def rest(self, *, shush: bool = False) -> PresenceRecord:
        return self._set(
            PresenceMode.RESTING,
            "command_shush" if shush else "command_rest")

    def work_while_away(self) -> PresenceRecord:
        return self._set(PresenceMode.AWAY_WORKING, "command_away")

    def return_to_user(self) -> PresenceRecord:
        return self._set(PresenceMode.ACTIVE, "command_return", activity=True)

    def declined_offer(self) -> PresenceRecord:
        return self._set(PresenceMode.RESTING, "declined_offer")

    def decline_return_offer(self) -> PresenceRecord:
        return self._set(
            PresenceMode.ATTENTIVE, "declined_offer", activity=True)

    def next_farewell(self) -> str:
        self._farewell_index = (self._farewell_index + 1) % len(_FAREWELLS)
        return _FAREWELLS[self._farewell_index]

    def advance(self, *, now: float | None = None) -> PresenceRecord:
        current_time = self._clock() if now is None else float(now)
        changed: tuple[PresenceRecord, PresenceRecord, str] | None = None
        with self._lock:
            current = self.state
            if current.mode in (PresenceMode.ACTIVE, PresenceMode.ATTENTIVE):
                attentive_after, rest_after = self._thresholds()
                idle_for = max(0.0, current_time - current.last_activity_at)
                target = None
                reason = ""
                if idle_for >= rest_after:
                    target, reason = PresenceMode.RESTING, "inactivity_rest"
                elif (idle_for >= attentive_after
                      and current.mode is PresenceMode.ACTIVE):
                    target, reason = (
                        PresenceMode.ATTENTIVE, "inactivity_attentive")
                if target is not None:
                    updated = self._db.presence_transition(
                        target.value, reason, current_time)
                    new = self._record(updated)
                    if current.mode is not new.mode:
                        changed = (current, new, reason)
                self._schedule_locked(self._record(
                    self._db.presence_state(now=current_time)), current_time)
            else:
                self._cancel_timer_locked()
        if changed is not None:
            self._on_change(*changed)
        return self.state

    def _set(self, mode: PresenceMode, reason: str,
             *, activity: bool = False) -> PresenceRecord:
        if reason not in _REASONS:
            raise ValueError("Razón de transición no reconocida.")
        now = self._clock()
        changed: tuple[PresenceRecord, PresenceRecord, str] | None = None
        with self._lock:
            previous = self._record(self._db.presence_state(now=now))
            updated = self._db.presence_transition(
                mode.value, reason, now, activity=activity)
            current = self._record(updated)
            if previous.mode is not current.mode:
                changed = (previous, current, reason)
            if self._started:
                self._schedule_locked(current, now)
            else:
                self._cancel_timer_locked()
        if changed is not None:
            self._on_change(*changed)
        return current

    def _thresholds(self) -> tuple[float, float]:
        config = {}
        if self._settings is not None:
            config = self._settings.get("presence") or {}
        attentive = float(config.get(
            "attentive_after_seconds",
            PRESENCE_DEFAULTS["attentive_after_seconds"]))
        resting = float(config.get(
            "rest_after_seconds", PRESENCE_DEFAULTS["rest_after_seconds"]))
        if (not math.isfinite(attentive) or not math.isfinite(resting)
                or attentive <= 0 or resting <= attentive or resting > 86400):
            raise ValueError(
                "Los tiempos de presencia deben ser positivos y el descanso "
                "debe ocurrir después de ATENTA (máximo 24 horas).")
        return attentive, resting

    def _schedule_locked(self, current: PresenceRecord, now: float) -> None:
        self._cancel_timer_locked()
        if not self._started or current.mode not in (
                PresenceMode.ACTIVE, PresenceMode.ATTENTIVE):
            return
        attentive_after, rest_after = self._thresholds()
        threshold = (attentive_after
                     if current.mode is PresenceMode.ACTIVE else rest_after)
        delay = max(0.1, current.last_activity_at + threshold - now)
        self._timer = self._timer_factory(delay, self._on_timer)

    def _on_timer(self) -> None:
        with self._lock:
            self._timer = None
        try:
            self.advance()
        except Exception as exc:
            log.exception("presence deadline failed")
            try:
                self._on_error(
                    "No pude actualizar el estado de presencia; "
                    "revisa el log local.")
            except Exception:
                log.exception("presence error notification failed")

    def _cancel_timer_locked(self) -> None:
        timer, self._timer = self._timer, None
        if timer is not None:
            timer.cancel()

    @staticmethod
    def _record(row: dict[str, Any]) -> PresenceRecord:
        return PresenceRecord(
            PresenceMode(row["state"]), str(row["reason"]),
            float(row["changed_at"]), float(row["last_activity_at"]))
