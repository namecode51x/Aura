"""Overlay de audio de Aura: onda o esfera que reacciona a la voz REAL.

Proceso aparte (PySide6) para no frenar al asistente:
    python -m aura.overlay_visualizer [--parent-pid N]

Recibe por UDP local (127.0.0.1:8738) los niveles FFT que calcula
aura.audio_analyzer y los dibuja a 60 fps.

Ventana: sin marco, fondo 100% transparente, sin icono en la barra de tareas,
siempre encima y click-through (el raton la atraviesa).

Estilos (clave `overlay_style`): 'waveform' (7 barras) | 'orb' (esfera).
Posicion (clave `overlay_position`): 'center' (centro de la pantalla, por
defecto) | 'taskbar' (compacto, clavado en el hueco ENTRE los botones de
apps y la bandeja del reloj) | 'left' / 'right' (centrados en la orilla
que pides) | 'top-left' / 'top-right' / 'bottom-left' / 'bottom-right'
(esquinas CONCRETAS: "pon tu voz en la esquina izquierda abajo"). Se
cambia POR VOZ ("Aura, coloca tu voz a la izquierda") o desde Ajustes; el
overlay relee settings.json al empezar cada frase, sin reiniciar nada.
Color (clave `overlay_color`, por defecto #FFB25B).
La configuracion se relee de settings.json cada vez que Aura empieza a hablar,
asi los cambios se aplican sin reiniciar nada.

CPU: el temporizador de 60 fps solo corre mientras la animacion es visible.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import math
import os
import sys
import time
from pathlib import Path

from PySide6.QtCore import QPointF, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import (QColor, QCursor, QGuiApplication, QLinearGradient,
                           QPainter, QPainterPath, QPen, QRadialGradient)
from PySide6.QtNetwork import QHostAddress, QUdpSocket
from PySide6.QtWidgets import QApplication, QWidget

OVERLAY_PORT = 8738
BARS = 7
BAR_WEIGHTS = (0.55, 0.75, 0.9, 1.0, 0.9, 0.75, 0.55)   # centro mas alto
CENTER_SIZE = (360, 220)       # px logicos
TASKBAR_SIZE = (120, 32)
TASKBAR_MARGIN = 16
EDGE_SIZE = (220, 110)         # orillas y esquinas: compacto sin apagarse
EDGE_MARGIN = 24               # no pegado al filo del monitor
POSITIONS = ('center', 'taskbar', 'left', 'right', 'top-left', 'top-right',
             'bottom-left', 'bottom-right')
FADE_IN_S = 0.20
FADE_OUT_S = 0.30
PACKET_TIMEOUT_S = 0.15        # sin datos: los niveles caen a idle
PRESENCE_SIZE = 44
DEFAULT_CFG = {'overlay_style': 'waveform', 'overlay_position': 'center',
               'overlay_color': '#FFB25B', 'overlay_enabled': True,
               'overlay_screen': 'primary'}


# -- configuracion ------------------------------------------------------------
def settings_file() -> Path:
    base = os.environ.get('LOCALAPPDATA')
    root = Path(base) / 'AURA Desktop' if base else Path.cwd() / 'aura_data'
    return root / 'settings.json'


def load_cfg() -> dict:
    cfg = dict(DEFAULT_CFG)
    try:
        data = json.loads(settings_file().read_text(encoding='utf-8'))
        for key in cfg:
            if key in data and data[key] not in (None, ''):
                cfg[key] = data[key]
    except (OSError, ValueError):
        pass
    if cfg['overlay_style'] not in ('waveform', 'orb'):
        cfg['overlay_style'] = 'waveform'
    if cfg['overlay_position'] not in POSITIONS:
        cfg['overlay_position'] = 'center'
    if not QColor(str(cfg['overlay_color'])).isValid():
        cfg['overlay_color'] = DEFAULT_CFG['overlay_color']
    return cfg


# -- geometria: pantalla, DPI y barra de tareas -------------------------------
def pick_screen(mode: str):
    if mode == 'cursor':
        screen = QGuiApplication.screenAt(QCursor.pos())
        if screen is not None:
            return screen
    return QGuiApplication.primaryScreen()


# Bordes que Windows reporta en APPBARDATA (ABM_GETTASKBARPOS).
_ABE = ('left', 'top', 'right', 'bottom')


def _band_from_insets(g: "QRect", a: "QRect") -> tuple[str, "QRect"] | None:
    '''(borde, rect) si la geometria disponible deja ver una barra acoplada.

    availableGeometry() excluye la barra, asi que la diferencia con
    geometry() es la barra real: cualquier borde, cualquier DPI (100/125/
    150%), cualquier monitor. Si no hay diferencia la barra esta
    autooculta (o no existe) y devolvemos None: el llamador pregunta a
    Windows por su posicion real.
    '''
    if a.bottom() < g.bottom():
        return 'bottom', QRect(g.left(), a.bottom() + 1, g.width(),
                               g.bottom() - a.bottom())
    if a.top() > g.top():
        return 'top', QRect(g.left(), g.top(), g.width(), a.top() - g.top())
    if a.left() > g.left():
        return 'left', QRect(g.left(), g.top(), a.left() - g.left(),
                             g.height())
    if a.right() < g.right():
        return 'right', QRect(a.right() + 1, g.top(),
                              g.right() - a.right(), g.height())
    return None


def _to_logical(rect4: tuple[int, int, int, int], dpr: float) -> "QRect":
    '''PAIS fisicos de Windows -> px logicos de Qt (para escalado no-100%).'''
    left, top, right, bottom = rect4
    k = max(0.05, float(dpr or 1.0))
    return QRect(round(left / k), round(top / k),
                 round((right - left) / k), round((bottom - top) / k))


class _APPBARDATA(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("hWnd", ctypes.c_void_p),
                ("uCallbackMessage", ctypes.c_uint), ("uEdge", ctypes.c_uint),
                ("rc", ctypes.c_long * 4), ("lParam", ctypes.c_ssize_t)]


def taskbar_rect_physical(monitor4: tuple[int, int, int, int]
                          ) -> tuple[str, tuple[int, int, int, int]] | None:
    '''Ventana real de Windows: (borde, rect fisico) de la barra de tareas
    para el monitor `monitor4` (ABM_GETTASKBARPOS), autooculta incluida.
    None si falla/ no es Windows: el llamador usa el supuesto clasico.'''
    if sys.platform != 'win32':
        return None
    try:
        ABM_GETTASKBARPOS = 0x0005
        abd = _APPBARDATA()
        abd.cbSize = ctypes.sizeof(_APPBARDATA)
        left, top, right, bottom = monitor4
        abd.rc[0], abd.rc[1], abd.rc[2], abd.rc[3] = \
            left, top, right, bottom
        shell32 = ctypes.WinDLL('shell32', use_last_error=True)
        rc = shell32.SHAppBarMessage(ABM_GETTASKBARPOS,
                                     ctypes.byref(abd))
        if not rc:                          # 0 = fallo/barra inexistente
            return None
        edge = _ABE[abd.uEdge] if abd.uEdge < 4 else 'bottom'
        rect = (abd.rc[0], abd.rc[1], abd.rc[2], abd.rc[3])
        return edge, rect
    except Exception:
        return None


def taskbar_band(screen) -> tuple[str, "QRect"]:
    '''(borde, rectangulo) de la barra de tareas en px logicos de Qt.

    1) barrita acoplada: insets de availableGeometry (exacta, cualquier
       borde/DPI/monitor).
    2) autooculta: rect fisico real via ABM_GETTASKBARPOS (se oculta igual,
       pero indica su borde); si Windows no responde, supuesto clasico:
       abajo, 48 px.
    '''
    g, a = screen.geometry(), screen.availableGeometry()
    band = _band_from_insets(g, a)
    if band is not None:
        return band
    # autooculta: convertir fisico->logico con el dpr de este monitor
    try:
        dpr = float(screen.devicePixelRatio())
    except Exception:
        dpr = 1.0
    physical = (round(g.left() * dpr), round(g.top() * dpr),
                round(g.right() * dpr), round(g.bottom() * dpr))
    probed = taskbar_rect_physical(physical)
    if probed is None:
        return 'bottom', QRect(g.left(), g.bottom() - 47, g.width(), 48)
    edge, rect = probed
    return edge, _to_logical(rect, dpr)


def taskbar_window_rects(
        monitor4: tuple[int, int, int, int]
) -> tuple[tuple[int, int, int, int] | None,
           tuple[int, int, int, int] | None] | None:
    """Rects FISICOS del area de botones y del tray de la Shell_TrayWnd.

    Windows clasico: Shell_TrayWnd -> ReBarWindow32 -> MSTaskSwWClass ->
    MSTaskListWClass (botones de apps) y Shell_TrayWnd -> TrayNotifyWnd
    (reloj/bandeja). Si la barra no existe o es la nueva de Win11 (XAML,
    sin esos hijos), devuelve None: el llamador usa el modo clasico.
    """
    if sys.platform != 'win32':
        return None
    try:
        import ctypes.wintypes as wt

        u = ctypes.WinDLL('user32', use_last_error=True)
        FindWindowExW = u.FindWindowExW
        FindWindowExW.restype = wt.HWND
        FindWindowExW.argtypes = [wt.HWND, wt.HWND, wt.LPCWSTR, wt.LPCWSTR]
        get_rect = u.GetWindowRect

        def rect_of(hwnd: int) -> tuple[int, int, int, int] | None:
            if not hwnd:
                return None
            rc = wt.RECT()
            if not get_rect(hwnd, ctypes.byref(rc)):
                return None
            return (int(rc.left), int(rc.top), int(rc.right), int(rc.bottom))

        def center_in(rect: tuple[int, int, int, int]) -> bool:
            cx = (rect[0] + rect[2]) // 2
            cy = (rect[1] + rect[3]) // 2
            return monitor4[0] <= cx <= monitor4[2] and \
                monitor4[1] <= cy <= monitor4[3]

        # la Shell_TrayWnd que vive en ESTE monitor (multimonitor: hay una)
        tray = 0
        chosen = 0
        while True:
            nxt = FindWindowExW(None, wt.HWND(tray), 'Shell_TrayWnd', None)
            if not nxt:
                break
            tray = int(nxt)
            r = rect_of(tray)
            if r and center_in(r):
                chosen = tray
                break
        if not chosen:
            return None
        node = chosen
        for klass in ('ReBarWindow32', 'MSTaskSwWClass', 'MSTaskListWClass'):
            step = FindWindowExW(wt.HWND(node), None, klass, None)
            if not step:
                return None                 # tesitura Win11: sin cadena
            node = int(step)
        tasklist = node
        traynot = FindWindowExW(wt.HWND(chosen), None, 'TrayNotifyWnd', None)
        return (rect_of(tasklist) if tasklist else None,
                rect_of(int(traynot)) if traynot else None)
    except Exception:
        return None


def taskbar_dock(monitor4: tuple[int, int, int, int], dpr: float
                 ) -> tuple[int, int] | None:
    """(x_fin_de_los_botones, x_bandeja) en px LOGICOS, o None.

    Sirve para CLAVAR el overlay en el hueco entre los botones de apps y
    la bandeja del reloj: al lado de las apps, nunca encima de ellas.
    """
    rects = taskbar_window_rects(monitor4)
    if rects is None or rects[0] is None:
        return None
    buttons = _to_logical(rects[0], dpr)
    tray_left = None
    if rects[1] is not None:
        tray_left = _to_logical(rects[1], dpr).left()
    return buttons.right(), tray_left


def overlay_rect(cfg: dict) -> QRect:
    screen = pick_screen(str(cfg.get('overlay_screen')))
    if cfg['overlay_position'] == 'taskbar':
        w, h = TASKBAR_SIZE
        edge, band = taskbar_band(screen)
        dock = None
        try:
            dpr = max(0.05, float(screen.devicePixelRatio() or 1.0))
            g = screen.geometry()
            monitor4 = (round(g.left() * dpr), round(g.top() * dpr),
                        round(g.right() * dpr), round(g.bottom() * dpr))
            dock = taskbar_dock(monitor4, dpr)
        except Exception:
            dock = None
        if edge in ('bottom', 'top'):
            y = band.center().y() - h // 2 + 1
            x = band.left() + TASKBAR_MARGIN
            if dock is not None:
                # al lado de los botones de apps, no encima de ellos
                x = dock[0] + TASKBAR_MARGIN
                limit = dock[1] if dock[1] is not None else band.right()
                if x + w > limit - TASKBAR_MARGIN:
                    # no hay hueco: pegado a la bandeja o fuera de la barra
                    x = max(band.left() + TASKBAR_MARGIN,
                            limit - TASKBAR_MARGIN - w)
            return QRect(x, y, w, h)
        x, y = band.center().x() - w // 2 + 1, band.top() + TASKBAR_MARGIN
        return QRect(x, y, w, h)
    if cfg['overlay_position'] == 'center':
        w, h = CENTER_SIZE
        c = screen.geometry().center()
        return QRect(c.x() - w // 2, c.y() - h // 2, w, h)
    # orillas y esquinas (pon tu voz a la izquierda / en una esquina):
    # area DISPONIBLE (respete la barra de tareas exista donde exista).
    w, h = EDGE_SIZE
    area = screen.availableGeometry()
    pos = cfg['overlay_position']
    vertical = 'center'
    if pos.startswith('top'):
        vertical = 'top'
    elif pos.startswith('bottom'):
        vertical = 'bottom'
    if vertical == 'top':
        y = area.top() + EDGE_MARGIN
    elif vertical == 'bottom':
        y = area.bottom() - h - EDGE_MARGIN
    else:
        y = area.top() + (area.height() - h) // 2
    if pos.endswith('left'):
        x = area.left() + EDGE_MARGIN
    else:
        x = area.right() - w - EDGE_MARGIN
    return QRect(x, y, w, h)


# -- Windows: click-through, sin icono, encima -------------------------------
class Win32:
    GWL_EXSTYLE = -20
    EX = 0x00080000 | 0x00000020 | 0x00000080 | 0x08000000   # LAYERED|TRANSPARENT|TOOLWINDOW|NOACTIVATE
    HWND_TOPMOST = -1
    SWP = 0x0001 | 0x0002 | 0x0010                             # NOMOVE|NOSIZE|NOACTIVATE

    @classmethod
    def apply(cls, hwnd: int) -> None:
        if sys.platform != 'win32':
            return
        try:
            u = ctypes.WinDLL('user32', use_last_error=True)
            get = getattr(u, 'GetWindowLongPtrW', None) or u.GetWindowLongW
            put = getattr(u, 'SetWindowLongPtrW', None) or u.SetWindowLongW
            get.restype, get.argtypes = ctypes.c_ssize_t, [ctypes.c_void_p, ctypes.c_int]
            put.restype = ctypes.c_ssize_t
            put.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t]
            put(hwnd, cls.GWL_EXSTYLE, get(hwnd, cls.GWL_EXSTYLE) | cls.EX)
        except Exception:
            pass

    @classmethod
    def keep_on_top(cls, hwnd: int) -> None:
        '''La barra de tareas tambien es topmost: se reafirma el orden.'''
        if sys.platform != 'win32':
            return
        try:
            u = ctypes.WinDLL('user32', use_last_error=True)
            u.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int,
                                       ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                       ctypes.c_uint]
            u.SetWindowPos(hwnd, ctypes.c_void_p(cls.HWND_TOPMOST), 0, 0, 0, 0, cls.SWP)
        except Exception:
            pass


def process_alive(pid: int) -> bool:
    '''True mientras el proceso `pid` siga vivo (sin usar os.kill en Windows).'''
    if sys.platform != 'win32':
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    try:
        k = ctypes.WinDLL('kernel32', use_last_error=True)
        k.OpenProcess.restype = ctypes.c_void_p
        k.OpenProcess.argtypes = [ctypes.c_uint, ctypes.c_int, ctypes.c_uint]
        k.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        k.CloseHandle.argtypes = [ctypes.c_void_p]
        handle = k.OpenProcess(0x00100000, 0, pid)       # SYNCHRONIZE
        if not handle:
            return False
        alive = k.WaitForSingleObject(handle, 0) == 258  # WAIT_TIMEOUT
        k.CloseHandle(handle)
        return alive
    except Exception:
        return True


# -- utilidades de dibujo -----------------------------------------------------
def ease_out_cubic(t: float) -> float:
    return 1.0 - (1.0 - t) ** 3


def glow_radius(w: int, h: int) -> float:
    """Radio del halo del orbe: SIEMPRE dentro de la ventana, tocando el
    borde con alfa 0. Si la elipse del glow fuera mas grande que el widget,
    Qt la recorta y el degradado termina en una linea recta arriba/abajo
    (el bug de la "caja" que se veia alrededor del orbe)."""
    return max(1.0, min(w, h) / 2.0 - 0.5)


def shade(color: QColor, factor: int) -> QColor:
    return color.lighter(factor) if factor >= 100 else color.darker(200 - factor)


def resample(levels: list, n: int) -> list:
    if not levels:
        return [0.0] * n
    if len(levels) == n:
        return [float(v) for v in levels]
    return [float(levels[min(len(levels) - 1, int(i * len(levels) / n))])
            for i in range(n)]


# -- el overlay ---------------------------------------------------------------
class Overlay(QWidget):
    def __init__(self, port: int = OVERLAY_PORT, parent_pid: int = 0) -> None:
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                         | Qt.Tool | Qt.WindowTransparentForInput
                         | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setFocusPolicy(Qt.NoFocus)
        self.cfg = load_cfg()
        self._color = QColor(self.cfg['overlay_color'])
        self._parent_pid = parent_pid
        self._want = False
        self._presence_state: str | None = None
        self._visual_state = 'hidden'
        self._appear = 0.0
        self._tgt = [0.0] * BARS
        self._disp = [0.0] * BARS
        self._rms_t = self._rms = 0.0
        self._t = 0.0
        self._last = time.perf_counter()
        self._last_packet = 0.0

        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.PreciseTimer)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)
        self._top_timer = QTimer(self)
        self._top_timer.setInterval(1500)
        self._top_timer.timeout.connect(lambda: Win32.keep_on_top(int(self.winId())))
        self._watch = QTimer(self)
        self._watch.setInterval(3000)
        self._watch.timeout.connect(self._check_parent)
        if parent_pid:
            self._watch.start()

        self.sock = QUdpSocket(self)
        self.bound = self.sock.bind(QHostAddress('127.0.0.1'), port)
        self.sock.readyRead.connect(self._read)

    # -- red --------------------------------------------------------------------
    def _read(self) -> None:
        while self.sock.hasPendingDatagrams():
            raw = bytes(self.sock.receiveDatagram().data())
            try:
                msg = json.loads(raw.decode('utf-8'))
            except ValueError:
                continue
            kind = msg.get('t')
            if kind == 'levels' and self._want:
                self._tgt = resample(msg.get('bands') or [], BARS)
                self._rms_t = float(msg.get('rms') or 0.0)
                self._last_packet = time.perf_counter()
            elif kind == 'speaking':
                self.set_speaking(bool(msg.get('on')))
            elif kind == 'presence':
                mode = msg.get('mode')
                self.set_presence_state(
                    mode if mode in ('attentive', 'resting', 'working')
                    else None)
            elif kind == 'config':
                changes = {k: v for k, v in msg.items()
                           if k in DEFAULT_CFG}
                if 'overlay_color' in changes:
                    color = QColor(str(changes['overlay_color']))
                    if color.isValid():
                        self._color = color
                self.cfg.update(changes)
                self.update()
            elif kind == 'quit':
                QApplication.quit()

    def _check_parent(self) -> None:
        if self._parent_pid and not process_alive(self._parent_pid):
            QApplication.quit()

    # -- estado -------------------------------------------------------------------
    def set_speaking(self, on: bool) -> None:
        if on:
            self.cfg = load_cfg()                 # aplica ajustes nuevos
            if not self.cfg.get('overlay_enabled', True):
                return
            self._color = QColor(self.cfg['overlay_color'])
            self.setGeometry(overlay_rect(self.cfg))
            if not self.isVisible():
                self.show()
                hwnd = int(self.winId())
                Win32.apply(hwnd)
                Win32.keep_on_top(hwnd)
            self._want = True
            self._visual_state = 'speaking'
            self._last = time.perf_counter()
            self._timer.setInterval(16)
            self._timer.start()
            self._top_timer.start()
        else:
            self._want = False
            if self._presence_state is None:
                self._visual_state = 'hidden'
                self._timer.setInterval(16)
                self._timer.start()
            else:
                self._visual_state = 'hidden'
                self.set_presence_state(self._presence_state)

    def set_presence_state(self, state: str | None) -> None:
        if state not in ('attentive', 'resting', 'working'):
            self._presence_state = None
            if self._visual_state == 'speaking':
                return
            self._visual_state = 'hidden'
            self._want = False
            if self.isVisible() and self._timer.isActive():
                return
            if self.isVisible() and self._appear > 0.0:
                self._timer.start()
                return
            self._timer.stop()
            self._top_timer.stop()
            self.hide()
            return

        self._presence_state = state
        if self._visual_state == 'speaking':
            return
        self.cfg = load_cfg()
        if not self.cfg.get('overlay_enabled', True):
            self._visual_state = 'hidden'
            self._timer.stop()
            self._top_timer.stop()
            self.hide()
            return
        self._visual_state = state
        self._color = QColor(self.cfg['overlay_color'])
        rect = overlay_rect(self.cfg)
        self.setGeometry(QRect(
            round(rect.center().x() - PRESENCE_SIZE / 2),
            round(rect.center().y() - PRESENCE_SIZE / 2),
            PRESENCE_SIZE, PRESENCE_SIZE))
        if not self.isVisible():
            self.show()
            hwnd = int(self.winId())
            Win32.apply(hwnd)
            Win32.keep_on_top(hwnd)
        self._appear = {
            'attentive': 0.6,
            'resting': 0.24,
            'working': 0.78,
        }[state]
        self._t = 0.0
        if state == 'working':
            self._last = time.perf_counter()
            self._timer.setInterval(50)
            self._timer.start()
            self._top_timer.start()
        else:
            self._timer.stop()
            self._top_timer.stop()
            self.update()

    def _tick(self) -> None:
        now = time.perf_counter()
        dt = min(0.05, now - self._last)
        self._last = now
        self._t += dt
        target_opacity = (1.0 if self._visual_state == 'speaking' else
                          0.78 if self._visual_state == 'working' else 0.0)
        step = dt / (FADE_IN_S if target_opacity > self._appear else
                     FADE_OUT_S)
        self._appear += max(
            -step, min(step, target_opacity - self._appear))
        if now - self._last_packet > PACKET_TIMEOUT_S:      # silencio: cae a idle
            self._tgt = [v * 0.85 for v in self._tgt]
            self._rms_t *= 0.85
        k = min(1.0, dt * 16.0)                              # suavizado fluido
        for i in range(BARS):
            idle = 0.05 + 0.03 * math.sin(self._t * 1.8 + i * 0.8)   # muy sutil
            self._disp[i] += (self._tgt[i] + idle - self._disp[i]) * k
        self._rms += (self._rms_t - self._rms) * k
        if self._visual_state == 'hidden' and self._appear <= 0.0:
            self._timer.stop()
            self._top_timer.stop()
            self.hide()
            return
        self.update()

    # -- dibujo -------------------------------------------------------------------
    def paintEvent(self, _event) -> None:
        e = ease_out_cubic(self._appear)
        if e <= 0.0:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setOpacity(e)
        scale = 0.88 + 0.12 * e                       # entrada con escala suave
        p.translate(self.width() / 2.0, self.height() / 2.0)
        p.scale(scale, scale)
        p.translate(-self.width() / 2.0, -self.height() / 2.0)
        if self._visual_state == 'speaking' \
                and self.cfg['overlay_style'] == 'orb':
            self._paint_orb(p)
        elif self._visual_state == 'speaking':
            self._paint_bars(p)
        else:
            self._paint_presence(p)
        p.end()

    def _paint_presence(self, p: QPainter) -> None:
        center = QPointF(self.width() / 2.0, self.height() / 2.0)
        color = QColor(self._color)
        if self._visual_state == 'resting':
            color = QColor('#8b91a1')
        elif self._visual_state == 'working':
            color = QColor('#f2b36b')

        radius = PRESENCE_SIZE * 0.22
        glow = QRadialGradient(center, PRESENCE_SIZE * 0.48)
        glow.setColorAt(0.0, QColor(color.red(), color.green(), color.blue(), 105))
        glow.setColorAt(1.0, QColor(color.red(), color.green(), color.blue(), 0))
        p.setPen(Qt.NoPen)
        p.setBrush(glow)
        p.drawEllipse(center, PRESENCE_SIZE * 0.48, PRESENCE_SIZE * 0.48)

        if self._visual_state == 'working':
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(color, 2.2, Qt.SolidLine, Qt.RoundCap))
            arc = QRectF(center.x() - radius * 1.55,
                         center.y() - radius * 1.55,
                         radius * 3.1, radius * 3.1)
            p.drawArc(arc, int(-self._t * 75 * 16), 250 * 16)

        body = QRadialGradient(
            QPointF(center.x() - radius * 0.28,
                    center.y() - radius * 0.3), radius * 1.5)
        body.setColorAt(0.0, color.lighter(155))
        body.setColorAt(1.0, color.darker(145))
        p.setPen(Qt.NoPen)
        p.setBrush(body)
        p.drawEllipse(center, radius, radius)

    def _paint_bars(self, p: QPainter) -> None:
        w, h = self.width(), self.height()
        bar_w = h * 0.07 if h > 60 else h * 0.16
        gap = bar_w * 0.9
        total = BARS * bar_w + (BARS - 1) * gap
        x = (w - total) / 2.0
        min_h, max_h = bar_w, h * 0.78
        top = QColor(self._color).lighter(125)
        for i in range(BARS):
            level = max(0.0, min(1.0, self._disp[i])) * BAR_WEIGHTS[i]
            bh = min_h + (max_h - min_h) * level
            rect = QRectF(x + i * (bar_w + gap), (h - bh) / 2.0, bar_w, bh)
            grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
            grad.setColorAt(0.0, top)
            grad.setColorAt(1.0, self._color)
            p.setPen(Qt.NoPen)
            p.setBrush(grad)
            p.drawRoundedRect(rect, bar_w / 2.0, bar_w / 2.0)

    def _paint_orb(self, p: QPainter) -> None:
        w, h = self.width(), self.height()
        c = QPointF(w / 2.0, h / 2.0)
        r0 = min(w, h) * 0.26 * (1.0 + 0.14 * self._rms)
        # glow circular REAL: el degradado muere en el borde del widget,
        # nunca atraviesa una linea recta (antes se recortaba por arriba
        # y abajo porque la elipse medía 1.25x la ventana)
        r_glow = glow_radius(w, h)
        glow = QRadialGradient(c, r_glow)
        g0 = QColor(self._color)
        g0.setAlpha(115)
        glow.setColorAt(0.0, g0)
        glow.setColorAt(0.38, QColor(g0.red(), g0.green(), g0.blue(), 42))
        glow.setColorAt(0.72, QColor(g0.red(), g0.green(), g0.blue(), 12))
        glow.setColorAt(1.0, QColor(g0.red(), g0.green(), g0.blue(), 0))
        p.setPen(Qt.NoPen)
        p.setBrush(glow)
        p.drawEllipse(c, r_glow, r_glow)
        # cuerpo deformado por las bandas de la voz
        path = QPainterPath()
        points = 72
        for n in range(points + 1):
            th = 2.0 * math.pi * n / points
            wobble = 0.0
            for i in range(BARS):
                wobble += self._disp[i] * 0.045 * math.cos((i + 2) * th + self._t * 0.9 * (i + 1))
            r = r0 * (1.0 + wobble)
            pt = QPointF(c.x() + r * math.cos(th), c.y() + r * math.sin(th))
            if n == 0:
                path.moveTo(pt)
            else:
                path.lineTo(pt)
        path.closeSubpath()
        body = QRadialGradient(QPointF(c.x() - r0 * 0.3, c.y() - r0 * 0.35), r0 * 1.45)
        body.setColorAt(0.0, QColor(self._color).lighter(160))
        body.setColorAt(0.55, self._color)
        body.setColorAt(1.0, QColor(self._color).darker(135))
        p.setBrush(body)
        p.drawPath(path)


def main(argv: list | None = None) -> int:
    parser = argparse.ArgumentParser(prog='aura overlay')
    parser.add_argument('--port', type=int, default=OVERLAY_PORT)
    parser.add_argument('--parent-pid', type=int, default=0)
    parser.add_argument('--test', action='store_true',
                        help='demo: simula voz 6 s sin necesitar a Aura')
    args = parser.parse_args(argv)
    app = QApplication(sys.argv[:1])
    app.setQuitOnLastWindowClosed(False)
    overlay = Overlay(args.port, args.parent_pid)
    if not overlay.bound:
        return 0                       # ya hay un overlay corriendo
    if args.test:
        overlay.set_speaking(True)
        t0 = time.perf_counter()

        def fake() -> None:
            t = time.perf_counter() - t0
            amp = max(0.0, math.sin(t * 3.0)) * (0.5 + 0.5 * math.sin(t * 1.1))
            overlay._tgt = [min(1.0, amp * (0.5 + 0.5 * math.sin(t * 5 + i))) for i in range(BARS)]
            overlay._rms_t = amp
            overlay._last_packet = time.perf_counter()
            if t > 6.0:
                overlay.set_speaking(False)
            if t > 7.0:
                QApplication.quit()
        feeder = QTimer()
        feeder.setInterval(16)
        feeder.timeout.connect(fake)
        feeder.start()
        return app.exec()
    return app.exec()


if __name__ == '__main__':
    raise SystemExit(main())
