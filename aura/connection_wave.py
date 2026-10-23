"""Short, click-through startup pulse rendered by the existing Qt application."""

from __future__ import annotations

import ctypes
import io
import logging
import math
import os
import struct
import threading
import time
import wave
from ctypes import wintypes
from typing import Any, Callable

from PySide6.QtCore import (QEasingCurve, QObject, QPointF, QRectF, Qt,
                            QVariantAnimation, Signal, Slot)
from PySide6.QtGui import (QBrush, QColor, QFont, QPaintEvent, QPainter,
                           QPainterPath, QPen, QPixmap, QScreen)
from PySide6.QtWidgets import QApplication, QWidget

log = logging.getLogger("aura.connection_wave")

SHORT_MS = 1800
NORMAL_MS = 2500
COOLDOWN_S = 60
_MAX_RENDER_FPS = 30
_WIN_EX_LAYERED = 0x00080000
_WIN_EX_TRANSPARENT = 0x00000020
_WIN_EX_NOACTIVATE = 0x08000000
_WIN_EX_TOOLWINDOW = 0x00000080
_GWL_EXSTYLE = -20

# Paleta "tecnologia avanzada" (pedido del dueno 2026-10-22): cian electrico
# sobre azul profundo, HUD militar premium (estilo Call of Duty). El frente
# que se expande es cian casi blanco-electrico; el glow, azul profundo.
WAVE_ACCENT = (0x53, 0xC3, 0xFF, 255)   # cian electrico del frente
WAVE_HOT = (0xDD, 0xF6, 0xFF, 255)      # filo blanco-electrico del frente


def decide_play(settings: dict[str, Any], *, connection_ok: bool,
                previous_connection_ok: bool | None, windows_sign_in: bool,
                now: float, fullscreen: bool
                ) -> tuple[bool, str]:
    """Pure startup gate, kept separate so connection failures never look successful.

    La onda es un efecto que el usuario ACTIVA en AURA (su propio toggle):
    el ajuste de accesibilidad "reducir animaciones" de Windows sigue
    manejando la barra, pero NO veta este pulso deliberado de arranque
    (si no, en equipos con animaciones off la onda jamas saldria — bug
    reportado por el dueno el 2026-10-22). Cortesias que SI quedan:
    conexion real, no interrumpir fullscreen (presentaciones/juegos).
    """
    if not settings.get("connection_wave_enabled", True):
        return False, "disabled"
    mode = settings.get("connection_wave_play_on", "every_start")
    if mode == "never":
        return False, "never"
    if mode == "windows_sign_in" and not windows_sign_in:
        return False, "not_windows_sign_in"
    if mode == "reconnection" and previous_connection_ok is not False:
        return False, "not_reconnection"
    if mode not in ("every_start", "windows_sign_in", "reconnection"):
        return False, "invalid_mode"
    if not connection_ok:
        return False, "connection_failed"
    if fullscreen:
        return False, "fullscreen"
    try:
        last_played = float(
            settings.get("connection_wave_last_played_at", 0) or 0)
    except (TypeError, ValueError):
        return False, "invalid_cooldown"
    if not math.isfinite(last_played):
        return False, "invalid_cooldown"
    if last_played and now - last_played < COOLDOWN_S:
        return False, "cooldown"
    return True, "play"


def foreground_is_fullscreen() -> bool:
    """Detect a foreground window covering its monitor, including borderless games."""
    if os.name != "nt":
        return False
    try:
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


def apply_click_through_styles(hwnd: int, user32: Any = None) -> bool:
    """Apply layered, click-through, no-activate, tool-window styles on Windows."""
    if os.name != "nt" or not hwnd:
        return False
    if user32 is None:
        user32 = ctypes.windll.user32
        get_long_api = getattr(user32, "GetWindowLongPtrW",
                               user32.GetWindowLongW)
        set_long_api = getattr(user32, "SetWindowLongPtrW",
                               user32.SetWindowLongW)
        get_long_api.argtypes = [wintypes.HWND, ctypes.c_int]
        get_long_api.restype = ctypes.c_ssize_t
        set_long_api.argtypes = [wintypes.HWND, ctypes.c_int,
                                 ctypes.c_ssize_t]
        set_long_api.restype = ctypes.c_ssize_t
        user32.SetWindowPos.argtypes = [
            wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
            ctypes.c_int, ctypes.c_int, wintypes.UINT]
        user32.SetWindowPos.restype = wintypes.BOOL
    else:
        get_long_api = getattr(user32, "GetWindowLongPtrW",
                               user32.GetWindowLongW)
        set_long_api = getattr(user32, "SetWindowLongPtrW",
                               user32.SetWindowLongW)
    style = get_long_api(hwnd, _GWL_EXSTYLE)
    style |= (_WIN_EX_LAYERED | _WIN_EX_TRANSPARENT
              | _WIN_EX_NOACTIVATE | _WIN_EX_TOOLWINDOW)
    ctypes.set_last_error(0)
    previous_style = set_long_api(hwnd, _GWL_EXSTYLE, style)
    if not previous_style and ctypes.get_last_error():
        return False
    if not user32.SetWindowPos(
            hwnd, 0, 0, 0, 0, 0,
            0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020):
        return False
    return True


def _grid_tile(accent: QColor) -> QPixmap:
    """HUD militar: crucetas finas alineadas a rejilla (no puntos)."""
    tile = QPixmap(36, 36)
    tile.fill(Qt.GlobalColor.transparent)
    painter = QPainter(tile)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    color = QColor(accent)
    color.setAlpha(42)
    painter.setPen(QPen(color, 1.0))
    painter.drawLine(11.0, 18.0, 25.0, 18.0)      # cruceta horizontal
    painter.drawLine(18.0, 11.0, 18.0, 25.0)      # cruceta vertical
    painter.end()
    return tile


class _WaveWindow(QWidget):
    def __init__(self, screen: QScreen, origin: QPointF, max_radius: float,
                 animation: QVariantAnimation, accent: QColor,
                 show_status_text: bool, grid: QPixmap,
                 on_cancel: Callable[[], None]) -> None:
        super().__init__(None, Qt.WindowType.Tool
                         | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.WindowDoesNotAcceptFocus)
        self._screen = screen
        self._origin_global = origin
        self._max_radius = max_radius
        self._animation = animation
        self._accent = QColor(accent)
        self._show_status_text = show_status_text
        self._grid = grid
        self._on_cancel = on_cancel
        self._progress = 0.0
        self._last_update_at = 0.0
        self._quality = 3
        self._slow_frames = 0
        self._last_paint_at = time.perf_counter()
        self._last_input_tick = self._get_last_input_tick()
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setGeometry(screen.geometry())
        animation.valueChanged.connect(self._set_progress)

    @staticmethod
    def _get_last_input_tick() -> int | None:
        if os.name != "nt":
            return None
        try:
            class _LastInputInfo(ctypes.Structure):
                _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]

            info = _LastInputInfo(ctypes.sizeof(_LastInputInfo), 0)
            get_last_input = ctypes.windll.user32.GetLastInputInfo
            get_last_input.argtypes = [ctypes.POINTER(_LastInputInfo)]
            get_last_input.restype = wintypes.BOOL
            if get_last_input(ctypes.byref(info)):
                return int(info.dwTime)
        except (AttributeError, OSError):
            log.debug("could not query last input time", exc_info=True)
        return None

    @Slot(float)
    def _set_progress(self, progress: float) -> None:
        self._progress = float(progress)
        current_input = self._get_last_input_tick()
        if (current_input is not None and self._last_input_tick is not None
                and current_input != self._last_input_tick):
            self._on_cancel()
            return
        now = time.perf_counter()
        if (self._progress < 1.0 and self._last_update_at
                and now - self._last_update_at < 1.0 / _MAX_RENDER_FPS):
            return
        self._last_update_at = now
        self.update()

    def _fade(self, progress: float) -> float:
        return max(0.0, math.sin(math.pi * progress))

    def _paint_ring(self, painter: QPainter, radius: float, intensity: float,
                    quality: int) -> None:
        """Frente de la onda, HUD: glow azul profundo, nucleo cian y
        filo blanco-electrico (calidad recorta capas si el equipo va justo)."""
        if radius <= 0 or intensity <= 0:
            return
        center = QPointF(self._origin_global.x() - self.x(),
                         self._origin_global.y() - self.y())
        core = QColor(self._accent)
        deep = QColor(core).darker(260)          # azul profundo del glow
        glow = ((9.0, deep, 0.055), (4.5, deep, 0.11), (2.2, core, 0.17))
        for width, rgb, opacity in glow[:quality]:
            color = QColor(rgb)
            color.setAlpha(round(255 * opacity * intensity))
            painter.setPen(QPen(color, width))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(center, radius, radius)
        # nucleo cian electrico + filo casi blanco: el "cable de energia"
        core.setAlpha(round(205 * intensity))
        painter.setPen(QPen(core, 1.6))
        painter.drawEllipse(center, radius, radius)
        hot = QColor(WAVE_HOT)
        hot.setAlpha(round(90 * intensity))
        painter.setPen(QPen(hot, 0.7))
        painter.drawEllipse(center, radius, radius)

    def paintEvent(self, _event: QPaintEvent) -> None:
        started = time.perf_counter()
        p = self._progress
        eased = 1.0 - (1.0 - p) ** 2
        intensity = self._fade(p)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setCompositionMode(
            QPainter.CompositionMode.CompositionMode_SourceOver)

        center = QPointF(self._origin_global.x() - self.x(),
                         self._origin_global.y() - self.y())
        radius = (self._max_radius + 16.0) * eased
        if intensity > 0.02 and self._quality >= 2:
            inner = max(0.0, radius - 88.0)
            clip = QPainterPath()
            clip.setFillRule(Qt.FillRule.OddEvenFill)
            clip.addEllipse(center, radius + 10.0, radius + 10.0)
            if inner > 0:
                clip.addEllipse(center, inner, inner)
            painter.save()
            painter.setClipPath(clip)
            painter.setOpacity(intensity * 0.85)
            painter.fillRect(self.rect(), QBrush(self._grid))
            painter.restore()

        # Barrido tipo radar (HUD militar): arco corto que rota mientras
        # el frente crece, con estela de tres trazos. Silenciado si el
        # equipo va justo (calidad adaptativa).
        if self._quality >= 2 and intensity > 0.02:
            rr = max(8.0, radius - 18.0)
            sweep_rect = QRectF(center.x() - rr, center.y() - rr,
                                2 * rr, 2 * rr)
            start_angle = round(((eased * 1.6) % 1.0) * -360.0 * 16.0)
            for width, alpha in ((8.0, 26), (3.0, 70), (1.0, 135)):
                color = QColor(self._accent)
                color.setAlpha(round(alpha * intensity))
                painter.setPen(QPen(color, width))
                painter.drawArc(sweep_rect, start_angle, -22 * 16)

        self._paint_ring(painter, radius, intensity, self._quality)
        echo_progress = max(0.0, p - 0.15 / max(1.0, self._animation.duration()))
        if echo_progress > 0:
            echo_eased = 1.0 - (1.0 - echo_progress) ** 2
            self._paint_ring(painter, (self._max_radius + 16.0) * echo_eased,
                             self._fade(echo_progress) * 0.25,
                             min(2, self._quality))

        if self._show_status_text and 0.76 <= p < 1.0:
            label_phase = (p - 0.76) / 0.24
            alpha = round(120 * math.sin(math.pi * label_phase))
            if alpha > 0:
                color = QColor(WAVE_HOT)
                color.setAlpha(alpha)
                painter.setPen(color)
                painter.setFont(QFont("Consolas", 9))
                painter.drawText(QPointF(center.x() + 18, center.y() + 24),
                                 "AURA · EN LÍNEA")
        painter.end()

        elapsed = time.perf_counter() - started
        interval = time.perf_counter() - self._last_paint_at
        self._last_paint_at = time.perf_counter()
        if elapsed > 0.010 or interval > 0.045:
            self._slow_frames += 1
            if self._slow_frames >= 3 and self._quality > 1:
                self._quality -= 1
                self._slow_frames = 0
                log.info("connection wave adaptive quality reduced to %s",
                         self._quality)
        else:
            self._slow_frames = max(0, self._slow_frames - 1)


def _make_soft_sound() -> bytes:
    """Blip tecnologico: barrido agudo con curva electrica + 2o armonico."""
    sample_rate = 22050
    samples = int(sample_rate * 0.14)
    data = bytearray()
    for index in range(samples):
        t = index / sample_rate
        envelope = math.sin(math.pi * index / samples) ** 2
        progress = index / samples
        frequency = 540 + 720 * progress ** 0.7
        angle = 2 * math.pi * frequency * t
        value = int(2200 * envelope * (math.sin(angle)
                                       + 0.35 * math.sin(2 * angle)))
        data.extend(struct.pack("<h", value))
    stream = io.BytesIO()
    with wave.open(stream, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(data)
    return stream.getvalue()


def _play_soft_sound() -> None:
    if os.name != "nt":
        return

    def play() -> None:
        try:
            import winsound

            winsound.PlaySound(_make_soft_sound(), winsound.SND_MEMORY)
        except (ImportError, RuntimeError):
            log.warning("connection wave sound could not be played",
                        exc_info=True)

    threading.Thread(target=play, name="aura-wave-sound",
                     daemon=True).start()


class ConnectionWaveManager(QObject):
    """Receives requests from workers and owns the temporary Qt windows."""

    _play_requested = Signal(object)
    _stop_requested = Signal()

    def __init__(self, accent: tuple[int, int, int, int],
                 on_started: Callable[[float], None] | None = None,
                 parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._accent = QColor(*accent)
        self._on_started = on_started
        self._animation: QVariantAnimation | None = None
        self._windows: list[_WaveWindow] = []
        self._play_requested.connect(self._start_wave,
                                     Qt.ConnectionType.QueuedConnection)
        self._stop_requested.connect(self.stop,
                                     Qt.ConnectionType.QueuedConnection)

    def request(self, settings: dict[str, Any]) -> None:
        self._play_requested.emit(dict(settings))

    def cancel(self) -> None:
        self._stop_requested.emit()

    @Slot(object)
    def _start_wave(self, settings: dict[str, Any]) -> None:
        if self._animation is not None:
            return
        if foreground_is_fullscreen():
            return
        now = time.time()
        try:
            last_played = float(
                settings.get("connection_wave_last_played_at", 0) or 0)
        except (TypeError, ValueError):
            log.warning("connection wave skipped: invalid cooldown setting")
            return
        if last_played and now - last_played < COOLDOWN_S:
            return

        app = QApplication.instance()
        if not isinstance(app, QApplication):
            log.error("connection wave requested without QApplication")
            return
        screens: list[QScreen] = list(app.screens())
        if not screens:
            log.warning("connection wave skipped: no Qt screens")
            return
        from PySide6.QtGui import QCursor

        cursor_screen: QScreen = (
            app.screenAt(QCursor.pos()) or app.primaryScreen() or screens[0])
        if settings.get("connection_wave_monitors", "all") == "cursor":
            screens = [cursor_screen]

        screen_geo = cursor_screen.availableGeometry()
        if settings.get("connection_wave_origin", "bar_position") == "center":
            origin = QPointF(screen_geo.center())
        else:
            origin = QPointF(screen_geo.center().x(),
                             screen_geo.y() + round(screen_geo.height() / 6))

        all_geometries = [screen.geometry() for screen in screens]
        max_radius = max(
            math.hypot(max(abs(origin.x() - geo.left()),
                           abs(origin.x() - geo.right())),
                       max(abs(origin.y() - geo.top()),
                           abs(origin.y() - geo.bottom())))
            for geo in all_geometries)
        grid = _grid_tile(self._accent)
        duration = (SHORT_MS if settings.get("connection_wave_duration")
                    == "short" else NORMAL_MS)
        self._animation = QVariantAnimation(self)
        self._animation.setStartValue(0.0)
        self._animation.setEndValue(1.0)
        self._animation.setDuration(duration)
        self._animation.setEasingCurve(QEasingCurve.Type.Linear)
        self._animation.finished.connect(self._finished)

        for screen in screens:
            window = _WaveWindow(
                screen, origin, max_radius, self._animation, self._accent,
                bool(settings.get("connection_wave_status_text", False)), grid,
                self.stop)
            self._windows.append(window)
            window.winId()
            if (os.name == "nt"
                    and QApplication.platformName().lower() != "offscreen"):
                try:
                    if not apply_click_through_styles(int(window.winId())):
                        log.error("connection wave styles were not applied")
                        self.stop()
                        return
                except (AttributeError, OSError, ctypes.ArgumentError):
                    log.error("could not apply click-through overlay styles",
                              exc_info=True)
                    self.stop()
                    return
            window.show()
            window.update()

        if settings.get("connection_wave_sound") \
                and not settings.get("voice_muted_user", False):
            _play_soft_sound()
        if self._on_started is not None:
            try:
                self._on_started(now)
            except Exception:
                log.exception("could not persist connection wave start")
        self._animation.start()

    @Slot()
    def _finished(self) -> None:
        self.stop()

    @Slot()
    def stop(self) -> None:
        animation, self._animation = self._animation, None
        if animation is not None:
            animation.stop()
            animation.deleteLater()
        windows, self._windows = self._windows, []
        for window in windows:
            window.hide()
            window.close()
            window.deleteLater()

    def active_window_count(self) -> int:
        return sum(1 for window in self._windows if not window.isHidden())
