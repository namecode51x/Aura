"""HUD estilo Jarvis: anillo de reactor + estado en vivo de Aura.

Proceso aparte (PySide6), igual que el overlay de voz:

    python -m aura.hud [--parent-pid N]

Recibe por UDP local (127.0.0.1:8740) el estado que publica el bus de
eventos de Aura (aura.hud_state) y lo dibuja: anillo giratorio cuyo
ritmo y color dependen del modo (reposo, escuchando, pensando,
trabajando, resultado, error), el título/detalle del momento y hasta 5
próximas tareas.

Ventana: sin marco, fondo transparente, siempre encima, click-through y
sin icono en la barra de tareas. Sin noticias vuelve solo a reposo tras
IDLE_AFTER_SECONDS. Color (clave `hud_color`, por defecto azul Jarvis
#35C6FF); opacidad de reposo (clave `hud_opacity`, 0.0-1.0).

CPU: el temporizador de 60 fps solo corre mientras el anillo anima; en
reposo profundo cae a 10 fps.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import math
import os
import socket
import sys
import threading
import time
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QApplication, QWidget

from aura.hud_state import (HUD_HOST, HUD_PORT, IDLE_AFTER_SECONDS,
                            HudState, decode_state)

PANEL_SIZE = 320
GLOW_COLOR_DEFAULT = "#35C6FF"
IDLE_OPACITY_DEFAULT = 0.35
_SETTLEMENT_DELAY = 0.05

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


def _settings_color() -> QColor:
    try:
        raw = json.loads(
            (Path.home() / ".aura" / "settings.json").read_text("utf-8"))
    except Exception:
        raw = {}
    settings = raw if isinstance(raw, dict) else {}
    color = QColor(str(settings.get("hud_color") or GLOW_COLOR_DEFAULT))
    if not color.isValid():
        color = QColor(GLOW_COLOR_DEFAULT)
    return color


class HudWindow(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self._state = HudState(mode="idle", ts=time.monotonic())
        self._angle = 0.0
        self._accent = _settings_color()
        self._idle_opacity = self._read_idle_opacity()
        self._last_event = time.monotonic()
        self._lock = threading.Lock()
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            self._socket.bind((HUD_HOST, HUD_PORT))
        except OSError:
            pass
        threading.Thread(target=self._listen, daemon=True).start()
        self._watcher()

        self.setWindowFlags(Qt.WindowType.FramelessWindowHint
                            | Qt.WindowType.WindowStaysOnTopHint
                            | Qt.WindowType.Tool
                            | Qt.WindowType.WindowTransparentForInput)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.resize(PANEL_SIZE, PANEL_SIZE + 120)
        self._place_bottom_right()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(16)

    def _read_idle_opacity(self) -> float:
        try:
            raw = json.loads(
                (Path.home() / ".aura" / "settings.json").read_text("utf-8"))
            value = float((raw or {}).get("hud_opacity", IDLE_OPACITY_DEFAULT))
        except Exception:
            value = IDLE_OPACITY_DEFAULT
        return max(0.05, min(1.0, value))

    def _place_bottom_right(self) -> None:
        screen = (self.screen() or QApplication.primaryScreen())
        if screen is None:
            return
        geometry = screen.availableGeometry()
        margin = 24
        self.move(geometry.right() - self.width() - margin,
                  geometry.bottom() - self.height() - margin)

    def _watcher(self) -> None:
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
            with self._lock:
                self._state = state
                self._last_event = time.monotonic()

    def _effective_state(self) -> HudState:
        with self._lock:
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


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--parent-pid", type=int, default=None)
    args = parser.parse_args()
    app = QApplication(sys.argv)
    window = HudWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
