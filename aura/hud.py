"""Consola HUD estilo Jarvis: hasta 5 ventanas, cada una con una razón.

Proceso aparte (PySide6), igual que el overlay de voz:

    python -m aura.hud [--parent-pid N]

Recibe por UDP local (127.0.0.1:8740) los estados que publica el bus de
eventos de Aura (aura.hud_state) y los reparte en PANELES con rol y
significado (ver PANELS en aura/hud_state.py):

    NÚCLEO   anillo de reactor: modo, skill y paso en curso (siempre).
    MISIONES tus próximas tareas (mientras haya pendientes).
    SEÑALES  hallazgos en vivo de investigación/web (mientras llegan).
    SISTEMA  salud: integraciones conectadas (tras el arranque).
    REGISTRO últimos eventos con hora (mientras Aura no reposa).

Ninguna ventana se abre sin razón de ser: sin dato fresco que mostrar,
no existe. Máximo 5 ventanas, en fila sobre el borde inferior derecho.
La clave `hud_panels` (bool, por defecto True) activa los paneles
adicionales; con False queda solo el reactor clásico.

Ventanas: sin marco, fondo transparente, siempre encima, click-through
y sin icono en la barra de tareas. Sin noticias el reactor vuelve solo
a reposo tras IDLE_AFTER_SECONDS. Color (clave `hud_color`, por defecto
azul Jarvis #35C6FF); opacidad de reposo (clave `hud_opacity`, 0.0-1.0).

CPU: el temporizador de 60 fps solo corre mientras el anillo anima; en
reposo profundo cae a 10 fps. Los paneles de texto repintan a 2 fps.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import socket
import sys
import threading
import time
from pathlib import Path

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QApplication, QWidget

from aura.hud_state import (DISMISS_HOLD_SECONDS, HUD_HOST, HUD_PORT,
                            IDLE_AFTER_SECONDS, PANEL_BY_ID, PANELS,
                            PANEL_COUNT, HudState, PanelBoard, decode_state,
                            panel_layout)

PANEL_SIZE = 320
TEXT_PANEL_W = 300
TEXT_PANEL_H = 230
GLOW_COLOR_DEFAULT = "#35C6FF"
IDLE_OPACITY_DEFAULT = 0.35
_PANELS_SETTING = "hud_panels"

_ROTATION_SPEED = {
    "idle": 8.0,
    "listening": 60.0,
    "thinking": 140.0,
    "working": 90.0,
    "result": 30.0,
    "error": 45.0,
}
_MODE_COLOR = {
    "listening": "#7DE3FF",
    "thinking": "#B48CFF",
    "working": GLOW_COLOR_DEFAULT,
    "result": "#6BFFB0",
    "error": "#FF6B6B",
}
_MODE_LABEL = {
    "idle": "EN REPOSO",
    "listening": "ESCUCHANDO",
    "thinking": "PROCESANDO",
    "working": "TRABAJANDO",
    "result": "LISTO",
    "error": "ERROR",
}
_FONT_TITLE = QFont("Segoe UI", 11, QFont.Weight.DemiBold)
_FONT_DETAIL = QFont("Segoe UI", 9)
_FONT_TASK = QFont("Segoe UI", 8)
_FONT_PANEL = QFont("Segoe UI", 10, QFont.Weight.DemiBold)
_FONT_PURPOSE = QFont("Segoe UI", 7)


def _read_settings() -> dict:
    try:
        raw = json.loads(
            (Path.home() / ".aura" / "settings.json").read_text("utf-8"))
    except Exception:
        raw = {}
    return raw if isinstance(raw, dict) else {}


def _settings_color() -> QColor:
    color = QColor(str(_read_settings().get("hud_color")
                       or GLOW_COLOR_DEFAULT))
    if not color.isValid():
        color = QColor(GLOW_COLOR_DEFAULT)
    return color


def _panels_enabled() -> bool:
    return bool(_read_settings().get(_PANELS_SETTING, True))


def _settings_opacity() -> float:
    try:
        value = float(_read_settings().get("hud_opacity",
                                           IDLE_OPACITY_DEFAULT))
    except (TypeError, ValueError):
        value = IDLE_OPACITY_DEFAULT
    return max(0.05, min(1.0, value))


class Listener(QObject):
    """Un socket UDP, un hilo: emite cada estado al hilo de Qt."""

    state_received = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            self._socket.bind((HUD_HOST, HUD_PORT))
        except OSError:
            pass
        threading.Thread(target=self._listen, daemon=True).start()

    def _listen(self) -> None:
        while True:
            try:
                data = self._socket.recv(4096)
            except OSError:
                return
            state = decode_state(data)
            if state is None:
                continue
            state.ts = time.monotonic()
            self.state_received.emit(state)


class HudWindow(QWidget):
    """Panel 0, NÚCLEO: el anillo de reactor."""

    def __init__(self) -> None:
        super().__init__()
        self._state = HudState(mode="idle", ts=time.monotonic())
        self._angle = 0.0
        self._accent = _settings_color()
        self._idle_opacity = _settings_opacity()
        self._last_event = time.monotonic()

        self.setWindowFlags(Qt.WindowType.FramelessWindowHint
                            | Qt.WindowType.WindowStaysOnTopHint
                            | Qt.WindowType.Tool
                            | Qt.WindowType.WindowTransparentForInput)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.resize(PANEL_SIZE, PANEL_SIZE + 120)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(16)

    def set_state(self, state: HudState) -> None:
        self._state = state
        self._last_event = time.monotonic()

    def _effective_state(self) -> HudState:
        state = self._state
        quiet = time.monotonic() - self._last_event
        if state.mode != "idle" and quiet > IDLE_AFTER_SECONDS:
            return HudState(mode="idle", ts=state.ts)
        return state

    def _tick(self) -> None:
        state = self._effective_state()
        speed = _ROTATION_SPEED.get(state.mode, 8.0)
        self._angle = (self._angle + speed / 60.0) % 360.0
        self.update()

    def paintEvent(self, _event) -> None:
        state = self._effective_state()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        quiet = time.monotonic() - self._last_event
        settling = state.mode != "idle" and quiet < 1.5
        base_opacity = 0.95 if state.mode != "idle" else self._idle_opacity
        painter.setOpacity(min(1.0, base_opacity + (0.3 if settling else 0.0)))

        color = QColor(_MODE_COLOR.get(state.mode, self._accent.name()))
        center = QPointF(self.width() / 2.0, PANEL_SIZE / 2.0)
        radius = 110.0

        pen = QPen(color, 3)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for segment, span, width in ((0.0, 70.0, 3), (120.0, 40.0, 2),
                                     (220.0, 55.0, 3)):
            start = self._angle + segment
            rect = QRectF(center.x() - radius, center.y() - radius,
                          radius * 2, radius * 2)
            pen.setWidth(width)
            painter.setPen(pen)
            painter.drawArc(rect, int(start * 16), int(span * 16))

        inner = QPen(QColor(color.red(), color.green(), color.blue(), 90), 1)
        painter.setPen(inner)
        painter.drawEllipse(center, radius - 22.0, radius - 22.0)
        painter.drawEllipse(center, radius - 30.0, radius - 30.0)

        core = QColor(color)
        core.setAlpha(60)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(core)
        painter.drawEllipse(center, radius - 44.0, radius - 44.0)

        painter.setPen(QColor(255, 255, 255, 210))
        painter.setFont(_FONT_TITLE)
        label = _MODE_LABEL.get(state.mode, "EN REPOSO")
        painter.drawText(QRectF(0, center.y() - 12, self.width(), 20),
                         Qt.AlignmentFlag.AlignCenter, label)
        if state.title:
            painter.setPen(QColor(color))
            painter.setFont(_FONT_DETAIL)
            painter.drawText(QRectF(20, center.y() + 10, self.width() - 40, 20),
                             Qt.AlignmentFlag.AlignCenter,
                             state.title[:60])
        if state.detail:
            painter.setPen(QColor(255, 255, 255, 150))
            painter.setFont(_FONT_TASK)
            painter.drawText(QRectF(20, center.y() + 30, self.width() - 40, 18),
                             Qt.AlignmentFlag.AlignCenter,
                             state.detail[:70])

        if state.tasks:
            y = PANEL_SIZE + 6
            painter.setPen(QColor(255, 255, 255, 130))
            painter.setFont(_FONT_TASK)
            painter.drawText(QRectF(24, y, self.width() - 48, 16),
                             Qt.AlignmentFlag.AlignLeft, "PRÓXIMAS")
            y += 18
            for task in state.tasks:
                when = f" · {task['when']}" if task.get("when") else ""
                painter.drawText(
                    QRectF(24, y, self.width() - 48, 16),
                    Qt.AlignmentFlag.AlignLeft,
                    f"◦ {task['title'][:48]}{when}")
                y += 16
        painter.end()


class PanelWindow(QWidget):
    """Paneles de texto (1-4): cabecera con rol, propósito y contenido."""

    def __init__(self, panel_id: int) -> None:
        super().__init__()
        self._panel = PANEL_BY_ID.get(panel_id, PANELS[0])
        self._accent = _settings_color()
        self._idle_opacity = _settings_opacity()
        self._lines: list[str] = []
        self._focused = False

        self.setWindowFlags(Qt.WindowType.FramelessWindowHint
                            | Qt.WindowType.WindowStaysOnTopHint
                            | Qt.WindowType.Tool
                            | Qt.WindowType.WindowTransparentForInput)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.resize(TEXT_PANEL_W, TEXT_PANEL_H)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.update)
        self._timer.start(500)

    def set_lines(self, lines: list[str]) -> None:
        self._lines = list(lines)[:PanelBoard.MAX_LINES]

    def set_focused(self, focused: bool) -> None:
        self._focused = bool(focused)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setOpacity(self._idle_opacity)

        rect = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        border_alpha = 200 if self._focused else 70
        pen = QPen(QColor(self._accent.red(), self._accent.green(),
                          self._accent.blue(), border_alpha),
                   2 if self._focused else 1)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(rect, 10.0, 10.0)
        painter.drawLine(QPointF(14, 30), QPointF(self.width() - 14, 30))

        painter.setPen(self._accent)
        painter.setFont(_FONT_PANEL)
        painter.drawText(QRectF(14, 4, self.width() - 28, 22),
                         Qt.AlignmentFlag.AlignLeft,
                         str(self._panel.get("name") or ""))

        painter.setPen(QColor(255, 255, 255, 90))
        painter.setFont(_FONT_PURPOSE)
        painter.drawText(QRectF(14, 32, self.width() - 28, 30),
                         Qt.AlignmentFlag.AlignLeft
                         | Qt.TextFlag.TextWordWrap,
                         str(self._panel.get("purpose") or ""))

        y = 70.0
        painter.setFont(_FONT_TASK)
        for line in self._lines:
            if y > self.height() - 16:
                break
            painter.setPen(QColor(255, 255, 255, 170))
            painter.drawText(QRectF(14, y, self.width() - 28, 16),
                             Qt.AlignmentFlag.AlignLeft, line[:54])
            y += 22.0
        if not self._lines:
            painter.setPen(QColor(255, 255, 255, 70))
            painter.drawText(QRectF(14, y, self.width() - 28, 16),
                             Qt.AlignmentFlag.AlignLeft, "sin datos aún")
        painter.end()


class Controller(QObject):
    """Reparte estados en paneles y sincroniza las ventanas visibles."""

    def __init__(self) -> None:
        super().__init__()
        self._board = PanelBoard()
        self._windows: dict[int, QWidget] = {}
        self._allow_panels = _panels_enabled()
        self._focus = 0
        self._dismissed_until = 0.0
        listener = Listener()
        listener.state_received.connect(self._on_state)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.sync)
        self._timer.start(500)

    def _handle_command(self, command: str, now: float) -> None:
        if command == "dismiss_panels":
            self._dismissed_until = now + DISMISS_HOLD_SECONDS
            self._focus = 0
        else:
            movable = [pid for pid in PANEL_BY_ID if pid != 0]
            if not movable:
                return
            step = 1 if command == "focus_next" else -1
            self._focus = (self._focus + step) % len(movable)

    def _sizes(self) -> list[tuple[int, int]]:
        return ([(PANEL_SIZE, PANEL_SIZE + 120)]
                + [(TEXT_PANEL_W, TEXT_PANEL_H)] * (PANEL_COUNT - 1))

    def _on_state(self, state) -> None:
        if state.command:
            self._handle_command(state.command, time.monotonic())
            return
        self._board.update(state, time.monotonic())

    def sync(self) -> None:
        now = time.monotonic()
        desired = self._board.visible(now)
        if not self._allow_panels or now < self._dismissed_until:
            desired = (0,)
        for panel_id in tuple(self._windows):
            if panel_id not in desired:
                window = self._windows.pop(panel_id)
                window.hide()
                window.deleteLater()
        screen = QApplication.primaryScreen()
        geometry = screen.availableGeometry() if screen else None
        sizes = self._sizes()
        wanted = [pid for pid in PANEL_BY_ID if pid in desired]
        positions = panel_layout(
            len(wanted), geometry.width() if geometry else 1920,
            geometry.height() if geometry else 1080,
            [sizes[pid] for pid in wanted])
        for index, panel_id in enumerate(wanted):
            window = self._windows.get(panel_id)
            if window is None:
                window = (HudWindow() if panel_id == 0
                          else PanelWindow(panel_id))
                self._windows[panel_id] = window
                window.show()
            if geometry is not None and index < len(positions):
                x, y = positions[index]
                window.move(geometry.left() + x,
                            geometry.top() + y)
            if panel_id == 0:
                window.set_state(self._board.core())
            else:
                window.set_lines(self._board.lines(panel_id))
                window.set_focused(self._focused_panel(wanted) == panel_id)

    def _focused_panel(self, wanted: list[int]) -> int | None:
        movable = [pid for pid in wanted if pid != 0]
        if not movable:
            return None
        return movable[self._focus % len(movable)]


def _watch_parent() -> None:
    parent = None
    for index, arg in enumerate(sys.argv):
        if arg == "--parent-pid" and index + 1 < len(sys.argv):
            try:
                parent = int(sys.argv[index + 1])
            except ValueError:
                parent = None
    if not parent:
        return

    def guard() -> None:
        try:
            if os.name == "nt":
                kernel32 = ctypes.windll.kernel32
                handle = kernel32.OpenProcess(0x1000, False, parent)
                if not handle:
                    os._exit(0)
            else:
                os.kill(parent, 0)
        except OSError:
            os._exit(0)
        except Exception:
            return
        threading.Timer(5.0, guard).start()

    threading.Timer(5.0, guard).start()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--parent-pid", type=int, default=None)
    args = parser.parse_args()
    _watch_parent()
    app = QApplication(sys.argv)
    controller = Controller()
    controller.sync()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
