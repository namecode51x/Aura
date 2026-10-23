"""Short, click-through startup pulse rendered by the existing Qt application."""

from __future__ import annotations

import ctypes
import io
import logging
import math
import os
import random
import struct
import threading
import time
import wave
from ctypes import wintypes
from typing import Any, Callable

from PySide6.QtCore import (QEasingCurve, QObject, QPointF, QRectF, Qt,
                            QVariantAnimation, Signal, Slot)
from PySide6.QtGui import (QBrush, QConicalGradient, QColor, QFont,
                           QPaintEvent, QPainter, QPainterPath, QPen, QPixmap,
                           QScreen)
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


def hot_color(alpha: int) -> QColor:
    """QColor desde la tupla WAVE_HOT (un QColor no acepta tuple en PySide6)."""
    return QColor(WAVE_HOT[0], WAVE_HOT[1], WAVE_HOT[2], alpha)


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
                    quality: int, flicker: float = 1.0) -> None:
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
        # nucleo cian electrico + filo casi blanco, con flicker electrico
        core.setAlpha(round(205 * intensity * flicker))
        painter.setPen(QPen(core, 1.6))
        painter.drawEllipse(center, radius, radius)
        hot = hot_color(255)
        hot.setAlpha(round(95 * intensity * flicker))
        painter.setPen(QPen(hot, 0.7))
        painter.drawEllipse(center, radius, radius)

    def _paint_reticle(self, painter: QPainter, center: QPointF, p: float,
                       intensity: float) -> None:
        """Retina de origen HUD: arcos dobles que rotan, brackets de
        esquina y punto central (mira de targeting militar)."""
        pulse = 1.0 + 0.09 * math.sin(2 * math.pi * p)
        rr = 30.0 * pulse
        rect = QRectF(center.x() - rr, center.y() - rr, 2 * rr, 2 * rr)
        rot = round(p * 700.0 * 16.0) % (360 * 16)
        arc_color = hot_color(255)
        arc_color.setAlpha(round(115 * intensity))
        painter.setPen(QPen(arc_color, 1.4))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawArc(rect, rot, 80 * 16)
        painter.drawArc(rect, rot + 180 * 16, 80 * 16)
        b = 46.0 * pulse
        arm = 9.0
        color = QColor(self._accent)
        color.setAlpha(round(105 * intensity))
        painter.setPen(QPen(color, 1.2))
        for sx in (-1, 1):
            for sy in (-1, 1):
                x = center.x() + sx * b
                y = center.y() + sy * b
                painter.drawLine(QPointF(x, y), QPointF(x - sx * arm, y))
                painter.drawLine(QPointF(x, y), QPointF(x, y - sy * arm))
        hot = hot_color(255)
        hot.setAlpha(round(175 * intensity))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(hot)
        painter.drawEllipse(center, 2.2, 2.2)

    def _paint_front_ticks(self, painter: QPainter, center: QPointF,
                           radius: float, intensity: float,
                           sweep_deg: float) -> None:
        """Anillo de ticks tipo brujula justo tras el frente; los que
        estan cerca del barrido se encienden como fosforo."""
        count = 72
        for index in range(count):
            tick_deg = index * 360.0 / count
            distance = abs((tick_deg - sweep_deg + 180.0) % 360.0 - 180.0)
            boost = max(0.0, 1.0 - distance / 55.0)
            alpha = (26.0 + 155.0 * boost * boost) * intensity
            if alpha < 4.0:
                continue
            rad = math.radians(tick_deg)
            dx = math.cos(rad)
            dy = -math.sin(rad)
            color = (hot_color(255) if boost > 0.55
                     else QColor(self._accent))
            color.setAlpha(round(alpha))
            painter.setPen(QPen(color, 1.0))
            painter.drawLine(QPointF(center.x() + dx * (radius + 4.0),
                                     center.y() + dy * (radius + 4.0)),
                             QPointF(center.x() + dx * (radius + 10.0),
                                     center.y() + dy * (radius + 10.0)))

    def paintEvent(self, _event: QPaintEvent) -> None:
        started = time.perf_counter()
        p = self._progress
        eased = 1.0 - (1.0 - p) ** 2
        intensity = self._fade(p)
        flicker = 0.85 + 0.15 * random.random()   # chispa electrica
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setCompositionMode(
            QPainter.CompositionMode.CompositionMode_SourceOver)

        center = QPointF(self._origin_global.x() - self.x(),
                         self._origin_global.y() - self.y())
        radius = (self._max_radius + 16.0) * eased
        outer = radius + 10.0
        if intensity > 0.02 and self._quality >= 3:
            inner = max(0.0, radius - 88.0)
            clip = QPainterPath()
            clip.setFillRule(Qt.FillRule.OddEvenFill)
            clip.addEllipse(center, outer, outer)
            if inner > 0:
                clip.addEllipse(center, inner, inner)
            painter.save()
            painter.setClipPath(clip)
            painter.setOpacity(min(1.0, intensity * 0.9))
            # rejilla polar tipo radar (reemplaza la cuadricula simple):
            # circulos concentricos cada 90 px + 24 radiales finos
            radar = QColor(self._accent)
            radar.setAlpha(20)
            painter.setPen(QPen(radar, 1.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            circles = 15
            for index in range(1, circles + 1):
                rr = index * 90.0
                if rr > outer:
                    break
                painter.drawEllipse(center, rr, rr)
            spoke_color = QColor(self._accent)
            spoke_color.setAlpha(13)
            painter.setPen(QPen(spoke_color, 1.0))
            for index in range(24):
                rad = math.radians(index * 15.0)
                painter.drawLine(center,
                                 QPointF(center.x() + math.cos(rad) * outer,
                                         center.y() - math.sin(rad) * outer))
            painter.restore()
        elif intensity > 0.02:
            inner = max(0.0, radius - 88.0)
            clip = QPainterPath()
            clip.setFillRule(Qt.FillRule.OddEvenFill)
            clip.addEllipse(center, outer, outer)
            if inner > 0:
                clip.addEllipse(center, inner, inner)
            painter.save()
            painter.setClipPath(clip)
            painter.setOpacity(intensity * 0.85)
            painter.fillRect(self.rect(), QBrush(self._grid))
            painter.restore()

        sweep_deg = -((eased * 1.6) % 1.0) * 360.0   # negativo = horario
        # Barrido tipo radar: calidad 3 = cuña con degradado conico (estela
        # que se desvanece) + linea brillante; calidad 2 = arco con estela
        # de tres trazos. Silenciado si el equipo va REALMENTE justo.
        if self._quality >= 3 and intensity > 0.02:
            rr = max(10.0, radius - 16.0)
            wedge = QPainterPath()
            wedge.moveTo(center)
            wedge.arcTo(QRectF(center.x() - rr, center.y() - rr,
                               2 * rr, 2 * rr), sweep_deg, 64.0)
            wedge.closeSubpath()
            gradient = QConicalGradient(center.x(), center.y(), -sweep_deg)
            near = QColor(self._accent)
            near.setAlpha(round(105 * intensity))
            far = QColor(self._accent)
            far.setAlpha(0)
            gradient.setColorAt(0.0, near)
            gradient.setColorAt(0.18, far)
            gradient.setColorAt(1.0, far)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(gradient))
            painter.drawPath(wedge)
            line_color = hot_color(255)
            line_color.setAlpha(round(140 * intensity * flicker))
            painter.setPen(QPen(line_color, 1.5))
            rad = math.radians(sweep_deg)
            painter.drawLine(center,
                             QPointF(center.x() + math.cos(rad) * rr,
                                     center.y() - math.sin(rad) * rr))
            painter.setBrush(Qt.BrushStyle.NoBrush)
        elif self._quality >= 2 and intensity > 0.02:
            rr = max(10.0, radius - 16.0)
            sweep_rect = QRectF(center.x() - rr, center.y() - rr,
                                2 * rr, 2 * rr)
            for width, alpha in ((8.0, 26), (3.0, 70), (1.0, 135)):
                color = QColor(self._accent)
                color.setAlpha(round(alpha * intensity))
                painter.setPen(QPen(color, width))
                painter.drawArc(sweep_rect, round(sweep_deg * 16.0), -22 * 16)

        self._paint_ring(painter, radius, intensity, self._quality, flicker)
        if self._quality >= 2:
            self._paint_front_ticks(painter, center, radius, intensity,
                                    sweep_deg)
            self._paint_reticle(painter, center, p, intensity)
        echo_progress = max(0.0, p - 0.15 / max(1.0, self._animation.duration()))
        if echo_progress > 0:
            echo_eased = 1.0 - (1.0 - echo_progress) ** 2
            self._paint_ring(painter, (self._max_radius + 16.0) * echo_eased,
                             self._fade(echo_progress) * 0.25,
                             min(2, self._quality))

        # readout digital tipo terminal: SYS//LINK 067%
        if self._quality >= 2 and intensity > 0.02:
            label = f"SYS//LINK {min(100, round(eased * 100)):03d}%"
            color = hot_color(255)
            alpha = 150 * intensity * (0.8 + 0.2 * random.random())
            color.setAlpha(round(alpha))
            painter.setPen(color)
            painter.setFont(QFont("Consolas", 8))
            painter.drawText(QPointF(center.x() + 14, center.y() + 76), label)

        if self._show_status_text and 0.76 <= p < 1.0:
            label_phase = (p - 0.76) / 0.24
            alpha = round(120 * math.sin(math.pi * label_phase))
            if alpha > 0:
                color = hot_color(255)
                color.setAlpha(alpha)
                painter.setPen(color)
                painter.setFont(QFont("Consolas", 9))
                painter.drawText(QPointF(center.x() + 18, center.y() + 96),
                                 "AURA · EN LÍNEA")
        painter.end()

        elapsed = time.perf_counter() - started
        interval = time.perf_counter() - self._last_paint_at
        self._last_paint_at = time.perf_counter()
        # Piso en calidad 2: el HUD (ticks, retina, barrido, readout) es la
        # identidad de la onda — solo se degrada la rejilla/barrido si el
        # equipo va DE VERDAD justo (< ~12 fps).
        if elapsed > 0.012 or interval > 0.080:
            self._slow_frames += 1
            if self._slow_frames >= 4 and self._quality > 2:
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
        # El wave pinta pantallas completas 2,5 s: soltar sus ciclos de
        # crear pintura/pixmaps YA, o el recolector los retiene hasta muy
        # despues (RAM residente inflada justo tras cada arranque).
        import gc
        gc.collect()

    def active_window_count(self) -> int:
        return sum(1 for window in self._windows if not window.isHidden())
