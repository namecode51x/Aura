"""Cheap, local Windows context probes used only when a feature needs them."""

from __future__ import annotations

import ctypes
import logging
import os
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import PureWindowsPath
from typing import Callable

log = logging.getLogger("aura.context")

_PRIVATE_TERMS = (
    "bank", "banking", "banco", "banca", "password", "passwort",
    "contrasena", "contraseña", "password manager", "credential",
    "bitwarden", "1password", "lastpass", "keepass", "dashlane",
    "proton pass", "keeper", "vault", "incognito", "inprivate",
    "private browsing", "navegacion privada", "signal", "whatsapp",
    "telegram", "messenger", "messages", "mensajes", "discord", "slack",
    "teams",
)
_CALL_TERMS = (
    "teams", "zoom", "webex", "skype", "meet", "discord", "slack",
)


def _normalized(value: str) -> str:
    return re.sub(r"[\W_]+", " ", str(value or "").casefold()).strip()


def _foreground_window() -> tuple[str, str]:
    if os.name != "nt":
        return "", ""
    try:
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        user32.GetForegroundWindow.restype = wintypes.HWND
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return "", ""
        user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        user32.GetWindowTextLengthW.restype = ctypes.c_int
        user32.GetWindowTextW.argtypes = [
            wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetWindowTextW.restype = ctypes.c_int

        length = min(max(0, user32.GetWindowTextLengthW(hwnd)), 2048)
        title_buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, title_buffer, len(title_buffer))

        process_id = wintypes.DWORD()
        user32.GetWindowThreadProcessId.argtypes = [
            wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(process_id))
        kernel32 = ctypes.windll.kernel32
        kernel32.OpenProcess.argtypes = [
            wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
            ctypes.POINTER(wintypes.DWORD)]
        kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        process = kernel32.OpenProcess(0x1000, False, process_id.value)
        process_name = ""
        if process:
            try:
                path_buffer = ctypes.create_unicode_buffer(1024)
                path_length = wintypes.DWORD(len(path_buffer))
                if kernel32.QueryFullProcessImageNameW(
                        process, 0, path_buffer, ctypes.byref(path_length)):
                    process_name = PureWindowsPath(path_buffer.value).name
            finally:
                kernel32.CloseHandle(process)
        return process_name, title_buffer.value
    except (AttributeError, OSError, ctypes.ArgumentError):
        log.debug("foreground window probe unavailable", exc_info=True)
        return "", ""


def _session_locked() -> bool | None:
    if os.name != "nt":
        return None
    from ctypes import wintypes

    desktop = None
    try:
        user32 = ctypes.windll.user32
        user32.OpenInputDesktop.argtypes = [
            wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        user32.OpenInputDesktop.restype = ctypes.c_void_p
        user32.SwitchDesktop.argtypes = [ctypes.c_void_p]
        user32.SwitchDesktop.restype = wintypes.BOOL
        user32.CloseDesktop.argtypes = [ctypes.c_void_p]
        user32.CloseDesktop.restype = wintypes.BOOL
        desktop = user32.OpenInputDesktop(0, False, 0x0100)
        if not desktop:
            return True
        return not bool(user32.SwitchDesktop(desktop))
    except (AttributeError, OSError, ctypes.ArgumentError):
        log.debug("lock-state probe unavailable", exc_info=True)
        return None
    finally:
        if desktop:
            try:
                ctypes.windll.user32.CloseDesktop(desktop)
            except (AttributeError, OSError):
                log.debug("could not close input desktop handle",
                          exc_info=True)


def _microphone_in_use_from_entries(entries) -> bool:
    """Interpret Windows' per-app microphone usage timestamps."""
    for started, stopped in entries:
        try:
            if int(started or 0) > int(stopped or 0):
                return True
        except (TypeError, ValueError, OverflowError):
            continue
    return False


def _microphone_in_use() -> bool | None:
    if os.name != "nt":
        return None
    try:
        import winreg

        root = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion"
            r"\CapabilityAccessManager\ConsentStore\microphone")
        entries = []
        with root:
            for category in ("NonPackaged", "Packaged"):
                try:
                    parent = winreg.OpenKey(root, category)
                except OSError:
                    continue
                with parent:
                    index = 0
                    while True:
                        try:
                            name = winreg.EnumKey(parent, index)
                        except OSError:
                            break
                        index += 1
                        try:
                            app_key = winreg.OpenKey(parent, name)
                        except OSError:
                            continue
                        with app_key:
                            try:
                                started = winreg.QueryValueEx(
                                    app_key, "LastUsedTimeStart")[0]
                            except OSError:
                                continue
                            try:
                                stopped = winreg.QueryValueEx(
                                    app_key, "LastUsedTimeStop")[0]
                            except OSError:
                                stopped = 0
                            entries.append((started, stopped))
        return _microphone_in_use_from_entries(entries)
    except (ImportError, OSError, AttributeError):
        log.info("microphone usage probe unavailable", exc_info=True)
        return None


def _music_playing() -> bool | None:
    try:
        from aura import mediasess

        snapshot = mediasess.snapshot_current(timeout=0.5)
        if snapshot is None:
            return None
        return bool(snapshot.get("playing"))
    except (ImportError, OSError, RuntimeError, TimeoutError):
        log.warning("media session probe unavailable", exc_info=True)
        return None


def _fullscreen() -> bool:
    from aura.presence import foreground_is_fullscreen

    return foreground_is_fullscreen()


def _idle_seconds() -> float | None:
    from aura.presence import idle_seconds

    return idle_seconds()


@dataclass(frozen=True)
class ContextSnapshot:
    process_name: str
    window_title: str = field(repr=False)
    idle_seconds: float | None
    session_locked: bool | None
    fullscreen: bool
    call_app_open: bool
    microphone_in_use: bool | None
    meeting_or_call: bool
    music_playing: bool | None
    local_time: datetime

    @property
    def weekday(self) -> int:
        return self.local_time.weekday()

    @property
    def private_window(self) -> bool:
        return is_private_window(self.process_name, self.window_title)

    def allows_capture(self, private_apps=()) -> bool:
        if (self.session_locked is not False or self.private_window
                or not self.process_name and not self.window_title):
            return False
        if self.call_app_open and self.microphone_in_use is not False:
            return False
        return not is_user_private_window(
            self.process_name, self.window_title, private_apps)

    @property
    def relevant_key(self) -> tuple:
        return (
            self.process_name.casefold(),
            self.window_title.casefold(),
            self.session_locked,
            self.fullscreen,
            self.call_app_open,
            self.meeting_or_call,
            self.microphone_in_use,
            self.music_playing,
        )


def is_private_window(process_name: str, window_title: str) -> bool:
    process = _normalized(PureWindowsPath(process_name).stem)
    title = _normalized(window_title)
    combined = f"{process} {title}"
    return any(term in combined for term in _PRIVATE_TERMS)


def is_user_private_window(process_name: str, window_title: str,
                           private_apps=()) -> bool:
    combined = _normalized(
        f"{PureWindowsPath(process_name).stem} {window_title}")
    for app in private_apps or ():
        term = _normalized(app)
        if term and term in combined:
            return True
    return False


class ContextSnapshotProvider:
    """Build an injectable local snapshot; it starts no poller or LLM call."""

    def __init__(
        self,
        *,
        window_fn: Callable[[], tuple[str, str]] = _foreground_window,
        idle_fn: Callable[[], float | None] = _idle_seconds,
        locked_fn: Callable[[], bool | None] = _session_locked,
        fullscreen_fn: Callable[[], bool] = _fullscreen,
        microphone_fn: Callable[[], bool | None] = _microphone_in_use,
        music_fn: Callable[[], bool | None] = _music_playing,
        clock: Callable[[], datetime] = datetime.now,
    ) -> None:
        self._window_fn = window_fn
        self._idle_fn = idle_fn
        self._locked_fn = locked_fn
        self._fullscreen_fn = fullscreen_fn
        self._microphone_fn = microphone_fn
        self._music_fn = music_fn
        self._clock = clock

    def snapshot(self, *, include_music: bool = True) -> ContextSnapshot:
        process_name, title = self._window_fn()
        process_name = str(process_name or "")[:260]
        title = str(title or "")[:2048]
        idle = self._idle_fn()
        locked = self._locked_fn()
        fullscreen = bool(self._fullscreen_fn())
        microphone = self._microphone_fn()
        process = _normalized(PureWindowsPath(process_name).stem)
        title_text = _normalized(title)
        call_app = any(term in process or term in title_text
                       for term in _CALL_TERMS)
        music_playing = self._music_fn() if include_music else None
        return ContextSnapshot(
            process_name=process_name,
            window_title=title,
            idle_seconds=idle,
            session_locked=locked,
            fullscreen=fullscreen,
            call_app_open=call_app,
            microphone_in_use=microphone,
            meeting_or_call=call_app and microphone is True,
            music_playing=music_playing,
            local_time=self._clock(),
        )
