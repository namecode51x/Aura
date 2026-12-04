"""La barra rapida de AURA como ventana NATIVA de PySide6 (Qt Widgets).

Reemplaza la barra WebView2 en el camino del ATAJ0: nada de web, nada de
proceso satelite. Una sola QApplication para todo el proceso (vive aqui, en
su propio hilo), la ventana se crea UNA vez oculta al arrancar y de ahi en
adelante solo se muestra/oculta: abrir es instantaneo y no hay segundo
bucle de eventos. Solo QtCore/QtGui/QtWidgets (sin QtWebEngine/Quick/QML).

Diseno tipo Spotlight: una sola linea, oscura, quieta, premium (ver paleta).
Efectos de Windows 11 (acrilico del DWM, esquinas redondeadas, oscuro
inmersivo) con deteccion de build EN TIEMPO DE EJECUCION y caida gracia a:
    1. 'acrylic'  Win11 22H2+ (build >= 22621): material del sistema;
    2. 'blur'     Win10: blur-behind + region redondeada (aura.winglass,
                  el mismo camino ya probado de la barra WebView2);
    3. 'painted'  pintado 100% con QPainter (tarjeta redondeada antialiased
                  + sombra pintada) si el DWM no da nada.
Nada rompe si un efecto falta: siempre queda una barra funcional.

Cero temporizadores con la ventana oculta (ni parpadeo de cursor, ni
"thinking", ni animaciones): el hilo Qt duerme en el event loop. Nunca se
escribe el texto tecleado en el log (nunca secretos en el registro).
"""

from __future__ import annotations

import ctypes
import logging
import math
import os
import sys
import threading
import time
from typing import Any, Callable

log = logging.getLogger("aura.qbar")

# ── diseno: una sola fuente de verdad para medidas y paleta ─────────────────
# Remodel premium (2026-10-28, cuarta pasada): pildora compacta con la
# estrella de Aura, tipografia fina, sombra Gaussiana y bloom de entrada.
# En Win10 ya NO hay blur DWM ni region de GDI (recortes dentados): todo se
# pinta con anti-aliasing real.
BAR_W_DEFAULT = 440             # px logicos compactos (pildora premium)
BAR_W_MIN, BAR_W_MAX = 400, 620
BAR_H = 46                      # compacta, una sola linea de texto
RADIUS = 23                     # pildora: radio = mitad del alto
PAD_X = 16                      # acolchado corto, sin aire quemado
ICON_D = 15                     # estrella de Aura (marca de presencia)
ICON_GAP = 13                   # aire entre estrella y texto
TEXT_RETENTION_S = 90.0         # texto no enviado se conserva "un rato"

OPEN_MS = 180                   # fade + subida + bloom (OutQuart, se siente vivo)
CLOSE_MS = 130                  # salida InCubic: se va sin arrastrarse
SLIDE_PX = 9                    # desliz al abrir y al cerrar (simetrico)
SCALE_FROM = 0.965              # escala leve de la tarjeta (solo modo pintado)
HINT_FADE_MS = 110              # aparicion del "↵"
FOCUS_GRACE_MS = 260            # tolerancia antes de esconder por foco ajeno
REFOLLOW_WINDOW_S = 1.0         # ventana post-apertura donde forceForeground
# reintenta el foco ANTES de admitir un escondido por foco ajeno: si Windows
# negó el foreground en la apertura, insistir (el usuario Pidio la barra).

# guard de "clic fuera cierra la barra": hook de mouse de baja latencia
# activo UNICAMENTE mientras la ventana esta a la vista (cero coste oculta).
# Cubre lo que ActivationChange no ve: clic en el escritorio / overlays
# que no roban el foreground. Patron estandar de launchers (Spotlight-oidos).
WH_MOUSE_LL = 14
GA_ROOTOWNER = 1                # GetAncestor: raiz por propiedad (popups)
_WM_LBUTTONDOWN = 0x0201
_WM_MBUTTONDOWN = 0x0203
_WM_RBUTTONDOWN = 0x0204
_WM_XBUTTONDOWN = 0x020B        # botones laterales del mouse tambien cuentan
_CLICK_DOWN = {_WM_LBUTTONDOWN, _WM_MBUTTONDOWN, _WM_RBUTTONDOWN,
               _WM_XBUTTONDOWN}

# panel de ajustes (recentro de la barra: sin web, sin WebView2)
PANEL_MAX_H = 330               # alto maximo del panel de ajustes (px logicos)
PANEL_VPADDING = 8              # aire entre barra y primera fila
PANEL_OPEN_MS = 150             # expansion del panel
PANEL_CLOSE_MS = 110            # colapso del panel

# Paleta oscura premium (spec 5): pildora de vidrio ahumado casi SOLIDA,
# tipografia fina y placeholder gris calido legible. UN acento (ambar AURA)
# para la estrella, el cursor y el "pensando". El degradado vertical interno
# (BASE_TOP/BASE_BOTTOM) da la sensacion de vidrio iluminado desde arriba SIN
# depender del blur del DWM; el tinte calido es radial y apenas perceptible.
BASE = (0x0B, 0x0C, 0x10, 0xF7)         # ~97% opaco (pintada: sin granos)
BASE_ACRYLIC_ALPHA = 0x8C               # con acrilico: tinte mas ligero
BASE_TOP = (0x1A, 0x1C, 0x23)           # gradiente interno: luz desde arriba
BASE_BOTTOM = (0x0A, 0x0B, 0x0F)
BORDER = (255, 255, 255, 28)            # hairline 1px (fallback llano)
BORDER_TOP_ALPHA = 46                   # borde gradiente: arriba mas luz
BORDER_BOTTOM_ALPHA = 14                # abajo casi se disuelve
TEXT = (0xED, 0xEE, 0xF2, 255)
PLACEHOLDER = (0x8A, 0x8E, 0x98, 255)
PLACEHOLDER_ES = "¿En qué puedo ayudarte hoy?"
ACCENT = (0xF2, 0xB3, 0x6B, 255)        # ambar AURA, uso restringido
ACCENT_DEEP = (0xE8, 0x87, 0x4F, 255)   # cobre: segundo punto del degradado
SELECTION_BG_PCT = 12                   # seleccion discreta (no es acento)

FONT_STACK = ("Segoe UI Variable Display", "Segoe UI Variable Text",
              "Segoe UI", "Tahoma")
FONT_PX = 14
LETTER_SPACING_PCT = 100.5     # Qt: porcentaje TOTAL; aire fino, tipografia compacta

# ── efectos DWM: constantes y deteccion de build ────────────────────────────
_DWMWA_USE_IMMERSIVE_DARK_MODE = 20    # 19 en builds viejos; 20 en 19041+
_DWMWA_WINDOW_CORNER_PREF = 33         # esquinas del DWM (Win11)
_DWMWCP_ROUND = 2
_DWMWA_SYSTEMBACKDROP = 38             # material del sistema (Win11 22H2+)
_DWMBT_TRANSIENT_ACRYLIC = 3
_WIN11_22H2_BUILD = 22621              # primer build con SYSTEMBACKDROP

# ANIMATIONINFO para respetar "reducir animaciones" del sistema
_SPI_GETCLIENTAREAANIMATION = 0x1042


class _POINT(ctypes.Structure):
    _fields_ = (("x", ctypes.c_long), ("y", ctypes.c_long))


class _MSLLHOOKSTRUCT(ctypes.Structure):
    """Estructura del WH_MOUSE_LL (solo leemos el punto en pantalla)."""
    _fields_ = (("pt", _POINT),
                ("mouseData", ctypes.c_uint),
                ("flags", ctypes.c_uint),
                ("time", ctypes.c_uint),
                ("extraInfo", ctypes.c_void_p))


def windows_build() -> int:
    """Build del SO (0 si no se puede saber; tests lo parchean)."""
    try:
        return int(sys.getwindowsversion().build)     # type: ignore[attr-defined]
    except Exception:                                 # pragma: no cover
        return 0


def build_supports_acrylic(build: int) -> bool:
    """True en Windows 11 22H2+ (DWMWA_SYSTEMBACKDROP existe)."""
    return build >= _WIN11_22H2_BUILD


def animations_allowed(user32: Any = None) -> bool:
    """False cuando el usuario pidio 'reducir animaciones' en Windows."""
    try:
        user32 = user32 or ctypes.windll.user32

        class ANIMATIONINFO(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_uint),
                        ("iMinAnimate", ctypes.c_int)]

        info = ANIMATIONINFO(ctypes.sizeof(ANIMATIONINFO), 0)
        ok = user32.SystemParametersInfoW(
            _SPI_GETCLIENTAREAANIMATION, info.cbSize,
            ctypes.byref(info), 0)
        return bool(ok and info.iMinAnimate)
    except Exception:                                 # pragma: no cover
        return True          # ante la duda animamos (es cosmetico)


def immersive_dark_mode(hwnd: int, dwm: Any = None) -> bool:
    """DWMWA_USE_IMMERSIVE_DARK_MODE: best-effort, nunca lanza."""
    if not hwnd:
        return False
    try:
        dwm = dwm or ctypes.windll.dwmapi
        dark = ctypes.c_int(1)
        return dwm.DwmSetWindowAttribute(
            hwnd, _DWMWA_USE_IMMERSIVE_DARK_MODE,
            ctypes.byref(dark), 4) == 0
    except Exception:                                 # pragma: no cover
        return False


def apply_acrylic(hwnd: int, dwm: Any = None) -> bool:
    """Material acrilico + esquinas del DWM (solo Win11 22H2+).

    SIN SetWindowRgn aqui: una region recortada desactiva el backdrop del
    sistema. La esquina la redondea el DWM y la ventana ya pinta su tarjeta
    redondeada translucida encima.
    """
    try:
        dwm = dwm or ctypes.windll.dwmapi
        backdrop = ctypes.c_int(_DWMBT_TRANSIENT_ACRYLIC)
        if dwm.DwmSetWindowAttribute(
                hwnd, _DWMWA_SYSTEMBACKDROP, ctypes.byref(backdrop), 4) != 0:
            return False
        corner = ctypes.c_int(_DWMWCP_ROUND)
        dwm.DwmSetWindowAttribute(
            hwnd, _DWMWA_WINDOW_CORNER_PREF, ctypes.byref(corner), 4)
        return True
    except Exception:                                 # pragma: no cover
        log.debug("apply_acrylic fallo (cosmetico)", exc_info=True)
        return False


def apply_blur(hwnd: int, width: int, height: int,
               dwm: Any = None, gdi: Any = None,
               user32: Any = None) -> str:
    """Blur-behind redondeado de Win10 (envuelve aura.winglass)."""
    from aura import winglass

    mode = winglass.apply_backdrop(hwnd, width, height, dwm=dwm, gdi=gdi)
    if mode in ("acrylic", "blur"):
        winglass.shape_window(hwnd, width, height,
                              dpi=winglass.dpi_for_window(hwnd,
                                                          user32=user32),
                              user32=user32, gdi=gdi, dwm=dwm)
        return mode
    return "painted"


def select_effect(hwnd: int, build: int, width: int, height: int,
                  dwm: Any = None, gdi: Any = None,
                  user32: Any = None) -> str:
    """Elige y aplica: 'acrylic' | 'painted' (testeable con fakes).

    Win11 22H2+ prueba el backdrop del sistema (esquinas las redondea el
    propio DWM con anti-aliasing). Si el build no lo tiene o el DWM lo
    rechaza, la barra se PINTA ella misma: el blur-behind de Win10 pasa por
    una region GDI (CreateRoundRectRgn) que recorta sin anti-aliasing y
    granula el fondo — de ahi el "pixeleado" que el dueno reporto. La losa
    pintada + sombra Gaussiana propia es limpia en cualquier monitor.
    """
    if build_supports_acrylic(build) and apply_acrylic(hwnd, dwm=dwm):
        immersive_dark_mode(hwnd, dwm=dwm)
        return "acrylic"
    return "painted"


# ── geografia: donde aparece la barra (funciones puras para tests) ──────────
def clamp_width(wanted: Any) -> int:
    """Ancho saneado a los limites del diseno (400..620)."""
    try:
        value = int(wanted or BAR_W_DEFAULT)
    except (TypeError, ValueError):
        return BAR_W_DEFAULT
    return max(BAR_W_MIN, min(BAR_W_MAX, value))


def input_left() -> int:
    """X logico donde empieza el texto (acolchado + estrella + aire).

    Funcion pura a proposito: el layout y los tests comparten la MISMA
    cuenta, asi cambiar el icono nunca desalinea la entrada.
    """
    return PAD_X + ICON_D + ICON_GAP


def bar_position(screen_x: int, screen_y: int, screen_w: int, screen_h: int,
                 bar_w: int, bar_h: int) -> tuple[int, int]:
    """Centrada horizontal, en el tercio superior de ESA pantalla.

    Coordenadas logicas (Qt las lleva a fisicas segun el DPI del monitor).
    """
    x = screen_x + (screen_w - bar_w) // 2
    y = screen_y + round(screen_h / 3.0 / 2.0 - bar_h / 2.0)
    return x, max(y, screen_y + 8)       # nunca pegada al borde superior


def ensure_per_monitor_dpi() -> None:
    """Pide Per-Monitor V2 para este proceso (idempotente, best-effort).

    Qt 6 lo pide solo, pero si alguien antes fijo *system aware* el texto
    de la barra sale borroso al moverla entre monitores con distinta
    escala. Fallar aqui no rompe nada.
    """
    try:
        user32 = ctypes.windll.user32
        context = ctypes.c_void_p(-4)     # DPI_AWARENESS_CONTEXT_PM_V2
        if user32.SetProcessDpiAwarenessContext(context):
            return
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:                                 # pragma: no cover
        pass


# ── estado no visual: maquina de estados + retencion (testeable solo) ───────
class BarState:
    """Estado NO visual de la barra; la ventana barre esto y pinta segun el.

    Vive aparte del QWidget para poder probar la retencion y los estados
    sin mostrar nada.
    """

    HIDDEN = "hidden"
    OPENING = "opening"
    OPEN = "open"
    CLOSING = "closing"

    def __init__(self) -> None:
        self.state = self.HIDDEN
        self.thinking = False
        self._kept_text = ""
        self._kept_at = 0.0                 # momento del ultimo cierre

    # -- retencion de texto no enviado ---------------------------------------
    def stash_text(self, text: str) -> None:
        """Al esconder sin enviar: el texto queda 'un rato'."""
        self._kept_text = text
        self._kept_at = time.monotonic()

    def retained_text(self, now: float | None = None) -> str:
        """Texto a restaurar al reabrir ('' si expiro o se envio)."""
        now = time.monotonic() if now is None else now
        if now - self._kept_at > TEXT_RETENTION_S:
            return ""
        return self._kept_text

    def mark_submitted(self) -> None:
        """Enviar limpia la retencion (lo enviado ya no es 'no enviado')."""
        self._kept_text = ""
        self._kept_at = 0.0


# ── ajustes nativos: especificacion SIN Qt (testeable), la pinta el panel ────
# Filosofia: solo ajustes seguros y utiles desde la barra; nada de secretos
# (esos viven en Credential Manager) y nada que aplique a medias. Los que
# necesitan reabrir AURA lo dicen ('al reiniciar') — honestidad primero.
PANEL_PLACEHOLDER_ES = "Busca un ajuste…"
# Debe ESPEJAR app.SETTINGS_COMMANDS (se prueba en tests/test_qbar.py).
SETTINGS_COMMANDS = frozenset({
    "/settings", "/ajustes", "/config", "/opciones",
    "/configuracion", "/preferencias",
})

OVERLAY_COLOR_PALETTE = (
    ("Ámbar original", "#FFB25B"),
    ("Azul", "#4D9DE0"),
    ("Turquesa", "#45D6C5"),
    ("Violeta", "#9B7BFF"),
    ("Rosa", "#F27AA5"),
    ("Verde", "#62C88A"),
)

SETTINGS_ITEMS: tuple[dict, ...] = (
    {"group": "General", "category": "General"},
    {"key": "advanced_mode_enabled",
     "label": "Modo avanzado (PowerShell con revisión y confirmación)",
     "type": "toggle"},
    {"key": "autostart", "label": "Iniciar Aura con Windows",
     "type": "toggle"},
    {"key": "bar_width", "label": "Ancho de la barra",
     "type": "number", "min": BAR_W_MIN, "max": BAR_W_MAX, "step": 20},
    {"key": "power_commands_enabled", "label": "Comandos de energia",
     "type": "toggle"},
    {"key": "llm_streaming", "label": "Respuesta en vivo (streaming)",
     "type": "toggle"},
    {"group": "Voz y audio", "category": "Voz y orbe"},
    {"key": "tts_engine", "label": "Motor de voz",
     "type": "choice",
     "options": ("edge", "sapi", "kokoro", "elevenlabs", "openai", "piper"),
     "option_labels": ("Neuronal Edge", "Voz de Windows", "Kokoro local",
                       "ElevenLabs", "OpenAI", "Piper local")},
    {"key": "overlay_color", "label": "Color del orbe",
     "type": "color_palette"},
    {"key": "edge_voice", "label": "Modelo de voz (Edge)",
     "type": "choice",
     "options": ("", "es-MX-DaliaNeural", "es-ES-ElviraNeural",
                 "es-CL-CatalinaNeural", "es-DO-RamonaNeural",
                 "es-MX-JorgeNeural", "es-ES-AlvaroNeural",
                 "es-CL-LorenzoNeural", "es-DO-EmilioNeural"),
     "option_labels": ("Automático", "Dalia (México)", "Elvira (España)",
                       "Catalina (Chile)", "Ramona (Rep. Dominicana)",
                       "Jorge (México)", "Álvaro (España)",
                       "Lorenzo (Chile)", "Emilio (Rep. Dominicana)")},
    {"key": "edge_speed", "label": "Velocidad de voz",
     "type": "number", "min": 0.5, "max": 2.0, "step": 0.05,
     "decimals": 2},
    {"key": "edge_pitch", "label": "Tono de voz",
     "type": "number", "min": -50, "max": 50, "step": 1},
    {"key": "tts_volume", "label": "Volumen de la voz", "type": "number",
     "min": 0.0, "max": 1.0, "step": 0.05, "decimals": 2},
    {"key": "tts_warmup", "label": "Cargar la voz al arrancar",
     "type": "toggle"},
    {"key": "overlay_enabled", "label": "Animacion de audio (halo)",
     "type": "toggle", "restart": True},
    {"key": "overlay_style", "label": "Estilo del halo",
     "type": "choice", "options": ("waveform", "orb"), "restart": True},
    {"key": "overlay_position", "label": "Posicion del halo",
     "type": "choice",
     "options": ("center", "taskbar", "left", "right", "top-left",
                 "top-right", "bottom-left", "bottom-right"),
     "option_labels": ("Centro de pantalla", "Barra de tareas",
                       "Izquierda", "Derecha", "Arriba izquierda",
                       "Arriba derecha", "Abajo izquierda",
                       "Abajo derecha")},
    {"key": "overlay_screen", "label": "Pantalla del halo",
     "type": "choice", "options": ("primary", "cursor"),
     "option_labels": ("Pantalla principal", "Pantalla del cursor")},
    {"key": "connection_wave_enabled", "label": "Onda de conexion al iniciar",
     "type": "toggle", "restart": True},
    {"key": "connection_wave_sound", "label": "Sonido de la onda",
     "type": "toggle", "restart": True},
    {"group": "Microfono", "category": "Micrófono"},
    {"key": "push_to_talk_enabled", "label": "Push to talk (mantener)",
     "type": "toggle"},
    {"key": "voice_input_mode", "label": "Modo de entrada",
     "type": "choice", "options": ("off", "push_to_talk", "wake_word")},
    {"key": "voice_hotkey", "label": "Atajo del microfono", "type": "text",
     "restart": True},
    {"group": "Integraciones", "category": "Integraciones"},
    {"key": "integrations", "sub": "open",
     "label": "Conectar o administrar Notion y TickTick",
     "type": "action"},
    {"key": "spotify_integration_enabled", "label": "Integracion de Spotify",
     "type": "toggle"},
    {"key": "spotify_ui_automation",
     "label": "Automatizacion del cliente (pulsar Play)",
     "type": "toggle"},
    {"key": "spotify_uri_variant", "label": "Variante de URI",
     "type": "choice", "options": ("simple", "play", "user")},
    {"key": "spotify_user", "label": "Usuario de Spotify (sesgo de busqueda)",
     "type": "text"},
    {"group": "Perfil y personalidad de Aura", "category": "Perfil"},
    {"key": "presence", "sub": "enabled",
     "label": "Estados de presencia automáticos",
     "type": "toggle", "restart": True},
    {"key": "profile", "sub": "name", "label": "Mi nombre",
     "type": "text"},
    {"key": "profile", "sub": "address_style", "label": "Trato preferido",
     "type": "choice", "options": ("sir", "sir_name", "mixed", "name"),
     "option_labels": ("Señor", "Señor + nombre", "Mixto", "Solo nombre")},
    {"key": "profile", "sub": "formality", "label": "Formalidad (1–5)",
     "type": "number", "min": 1, "max": 5, "step": 1},
    {"key": "profile", "sub": "humor", "label": "Humor y sarcasmo (0–5)",
     "type": "number", "min": 0, "max": 5, "step": 1},
    {"key": "profile", "sub": "proactivity", "label": "Proactividad (0–4)",
     "type": "number", "min": 0, "max": 4, "step": 1},
    {"key": "profile", "sub": "response_length",
     "label": "Longitud de respuesta", "type": "choice",
     "options": ("very_brief", "normal", "detailed"),
     "option_labels": ("Muy breve", "Normal", "Detallada")},
    {"key": "profile", "sub": "personality_enabled",
     "label": "Personalidad configurable activada", "type": "toggle"},
    {"key": "profile", "sub": "quiet_hours_enabled",
     "label": "Horario silencioso", "type": "toggle"},
    {"key": "profile", "sub": "quiet_hours_start",
     "label": "Silencio desde (HH:MM)", "type": "text"},
    {"key": "profile", "sub": "quiet_hours_end",
     "label": "Silencio hasta (HH:MM)", "type": "text"},
    {"key": "profile", "sub": "reset",
     "label": "Restablecer perfil", "type": "action"},
    {"group": "Aura proactiva (apagada por defecto)",
     "category": "Proactividad"},
    {"key": "proactive", "sub": "enabled",
     "label": "Hablar sin que me hables (avisos)", "type": "toggle"},
    {"key": "proactive", "sub": "talkativeness",
     "label": "Cuánto habla", "type": "choice",
     "options": ("less", "normal", "more")},
    {"key": "proactive", "sub": "daily_cap",
     "label": "Tope de avisos al día", "type": "number",
     "min": 0, "max": 20, "step": 1},
    {"key": "proactive", "sub": "hourly_cap",
     "label": "Tope de avisos por hora", "type": "number",
     "min": 0, "max": 8, "step": 1},
    {"key": "proactive", "sub": "min_gap_seconds",
     "label": "Separación mínima entre avisos (seg)", "type": "number",
     "min": 60, "max": 3600, "step": 60},
    {"key": "proactive", "sub": "checkin_decline_cooldown_seconds",
     "label": "Silencio tras decir que no (seg)", "type": "number",
     "min": 60, "max": 86400, "step": 300},
    {"key": "proactive", "sub": "away_threshold_seconds",
     "label": "Considerarme ausente tras (seg)", "type": "number",
     "min": 60, "max": 3600, "step": 60},
    {"key": "proactive", "sub": "followup_seconds",
     "label": "Ventana para responderme (seg)", "type": "number",
     "min": 3, "max": 30, "step": 1},
    {"key": "proactive", "sub": "voice_volume",
     "label": "Volumen de la voz proactiva", "type": "number",
     "min": 0.0, "max": 1.0, "step": 0.05, "decimals": 2},
    {"key": "proactive", "sub": "sound_cue",
     "label": "Sonido suave antes de hablar", "type": "toggle"},
    {"key": "proactive", "sub": "triggers.reminders.enabled",
     "label": "Recordatorios y vencimientos", "type": "toggle"},
    {"key": "proactive", "sub": "triggers.reminders.speak",
     "label": "Recordatorios: hablar (si no, solo notificar)", "type": "toggle"},
    {"key": "proactive", "sub": "triggers.background_results.enabled",
     "label": "Resultados de trabajos en segundo plano", "type": "toggle"},
    {"key": "proactive", "sub": "triggers.background_results.speak",
     "label": "Trabajos: hablar (si no, solo notificar)", "type": "toggle"},
    {"key": "proactive", "sub": "triggers.integration_signals.enabled",
     "label": "Señales de integraciones (fallos/confirmaciones)",
     "type": "toggle"},
    {"key": "proactive", "sub": "triggers.integration_signals.speak",
     "label": "Integraciones: hablar (si no, solo notificar)",
     "type": "toggle"},
    {"key": "proactive", "sub": "triggers.screen_context.enabled",
     "label": "Comentarios del vigía (requiere permiso de pantalla)",
     "type": "toggle"},
    {"key": "proactive", "sub": "triggers.daily_briefing.enabled",
     "label": "Resumen diario", "type": "toggle"},
    {"key": "proactive", "sub": "triggers.daily_briefing.time",
     "label": "Hora del resumen (HH:MM)", "type": "text"},
    {"key": "proactive", "sub": "triggers.daily_briefing.speak",
     "label": "Resumen: hablar (si no, solo notificar)", "type": "toggle"},
    {"key": "proactive", "sub": "triggers.daily_briefing.llm_summary",
     "label": "Resumen con IA (máx. 1 llamada al día)", "type": "toggle"},
    {"key": "proactive", "sub": "triggers.return_away.enabled",
     "label": "Saludo al volver de estar fuera", "type": "toggle"},
    {"key": "proactive", "sub": "triggers.return_away.speak",
     "label": "Saludo al volver: hablar (si no, solo notificar)",
     "type": "toggle"},
    {"key": "proactive", "sub": "triggers.wellness.enabled",
     "label": "Pausas y enfoque", "type": "toggle"},
    {"key": "proactive", "sub": "triggers.wellness.speak",
     "label": "Pausas: hablar (si no, solo notificar)", "type": "toggle"},
    {"key": "proactive", "sub": "triggers.gmail_vip.enabled",
     "label": "Correos VIP (integración Gmail pendiente)", "type": "toggle"},
    {"key": "proactive", "sub": "triggers.gmail_vip.speak",
     "label": "Correos VIP: hablar (si no, solo notificar)", "type": "toggle"},
    {"key": "proactive", "sub": "gmail_vip_rules",
     "label": "Reglas VIP (separadas por coma)", "type": "text"},
    {"key": "proactive", "sub": "gmail_interval_minutes",
     "label": "Revisar correo cada (min)", "type": "number",
     "min": 10, "max": 120, "step": 5},
    {"key": "proactive", "sub": "test",
     "label": "Probar aviso proactivo", "type": "action"},
    {"group": "Narración del trabajo", "category": "Proactividad"},
    {"key": "narration", "sub": "verbosity",
     "label": "Cuánto narro lo que hago", "type": "choice",
     "options": ("silent", "minimal", "normal", "chatty")},
    {"group": "Seguridad y permisos", "category": "Seguridad"},
    {"key": "hotkey", "label": "Atajo de la barra", "type": "text",
     "restart": True},
    {"key": "stop_hotkey", "label": "Atajo de emergencia (para todo)",
     "type": "text", "restart": True},
    {"key": "grants", "sub": "open_apps_full",
     "label": "Abrir cualquier app sin preguntar", "type": "toggle"},
    {"key": "grants", "sub": "screen_vision",
     "label": "Ver la pantalla cuando lo pida", "type": "toggle"},
    {"key": "grants", "sub": "screen_watch",
     "label": "Modo vigia (mirar la pantalla de vez en cuando)",
     "type": "toggle"},
    {"group": "Cerebro (modelos IA)", "category": "Cerebro y memoria"},
    {"key": "llm", "sub": "provider",
     "label": "Proveedor principal de IA", "type": "choice",
     "options": ("groq", "openrouter", "local"),
     "option_labels": ("Groq", "OpenRouter", "Modelo local (sin nube)")},
    {"key": "llm", "sub": "groq_model",
     "label": "Modelo Groq (vacío = predeterminado)", "type": "text",
     "placeholder": "llama-3.3-70b-versatile"},
    {"key": "llm", "sub": "openrouter_model",
     "label": "Modelo OpenRouter (vacío = predeterminado)", "type": "text",
     "placeholder": "meta-llama/llama-3.3-70b-instruct"},
    {"key": "llm", "sub": "local_base_url",
     "label": "Dirección local compatible con OpenAI", "type": "text",
     "placeholder": "http://127.0.0.1:1234/v1"},
    {"key": "llm", "sub": "local_model",
     "label": "Identificador del modelo local", "type": "text",
     "placeholder": "local-model"},
    {"group": "Memoria de conversaciones", "category": "Cerebro y memoria"},
    {"key": "memory", "sub": "enabled",
     "label": "Recordar conversaciones pasadas", "type": "toggle"},
    {"key": "memory", "sub": "embeddings_enabled",
     "label": "Búsqueda semántica híbrida (local)", "type": "toggle"},
    {"key": "memory", "sub": "auto_facts",
     "label": "Resumir hilo y aprender hechos automáticamente",
     "type": "toggle"},
    {"key": "memory", "sub": "history_turns",
     "label": "Turnos activos en memoria corta", "type": "number",
     "min": 6, "max": 50, "step": 2},
    {"key": "memory", "sub": "recall_items",
     "label": "Recuerdos máximos por mensaje", "type": "number",
     "min": 2, "max": 15, "step": 1},
    {"key": "memory", "sub": "fact_batch",
     "label": "Resumir conversación cada (turnos)", "type": "number",
     "min": 2, "max": 20, "step": 1},
)

SETTINGS_CATEGORIES = (
    ("General", "Tema y opciones"),
    ("Cerebro y memoria", "Modelos e historial"),
    ("Habilidades", "Skills, alias y servicios"),
    ("Actividad", "Historial de acciones"),
    ("Voz y orbe", "Voz y posición"),
    ("Micrófono", "Entrada de voz"),
    ("Integraciones", "Notion y TickTick"),
    ("Perfil", "Trato y estilo"),
    ("Proactividad", "Avisos y tareas"),
    ("Seguridad", "Permisos"),
)


def filter_settings(items: tuple[dict, ...] = SETTINGS_ITEMS,
                    query: str = "") -> list[str]:
    """Claves visibles con un filtro (pura, sin Qt) — para tests y panel.

    Matchea todas las palabras del filtro contra el texto del ajuste
    (etiqueta + clave + grupo en minusculas, sin acentos).
    """
    import unicodedata

    def norm(text: str) -> str:
        stripped = unicodedata.normalize("NFKD", text or "")
        return "".join(c for c in stripped if not
                       unicodedata.combining(c)).lower()

    tokens = [t for t in norm(query).split() if t]
    if not tokens:
        return [item["key"] for item in items if "key" in item]
    visible: list[str] = []
    group = ""
    category = ""
    for item in items:
        if "group" in item:
            group = item["group"]
            category = item.get("category") or ""
            continue
        parts = (item.get("label") or "", item["key"],
                 item.get("sub") or "", group, category,
                 " ".join(item.get("option_labels") or ()))
        haystack = norm(" ".join(parts))
        if all(t in haystack for t in tokens):
            visible.append(item["key"])
    return visible


# ── fabrica de la clase ventana (importa Qt solo aqui) ───────────────────────
def build_bar_window(anim_ms: int | None = None,
                     forced_effect: str | None = None):
    """Construye la clase BarWindow. `anim_ms=0` apaga animaciones (tests
    y 'reducir animaciones'); `forced_effect` salta la deteccion DWM."""
    from PySide6.QtCore import (QEasingCurve, QEvent, QPoint, QPointF, QRect,
                                QRectF, QPropertyAnimation, QSize, Qt, QTimer,
                                QVariantAnimation, Signal, Slot)
    from PySide6.QtGui import (QBrush, QColor, QCursor, QFont,
                               QGuiApplication, QImage, QLinearGradient,
                               QPalette, QPainter, QPainterPath, QPen,
                               QPixmap, QRadialGradient, QTextCursor,
                               QTextOption)
    from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox,
                                   QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
                                   QPushButton, QScrollArea, QSizePolicy,
                                   QSpinBox, QTextEdit, QVBoxLayout, QWidget)

    def rgba(t: tuple[int, int, int, int]) -> QColor:
        return QColor(*t)

    class BarInput(QTextEdit):
        """La linea de entrada: edicion estandar (pegar, deshacer,
        seleccionar todo) sin nada de sistema. QTextEdit de una sola linea
        porque permite apagar el cursor propio (setCursorWidth) y pintar
        uno ambar acentuado en su lugar, en la posicion real (cursorRect).
        """

        escape = Signal()
        returnPressed = Signal()

        def __init__(self, parent: QWidget) -> None:
            super().__init__(parent)
            font = QFont()
            font.setFamilies(list(FONT_STACK))
            font.setPixelSize(FONT_PX)
            font.setLetterSpacing(QFont.SpacingType.PercentageSpacing,
                                  LETTER_SPACING_PCT)
            self.setFont(font)
            pal = self.palette()
            pal.setColor(QPalette.ColorRole.PlaceholderText,
                         rgba(PLACEHOLDER))
            pal.setColor(QPalette.ColorRole.Text, rgba(TEXT))
            pal.setColor(QPalette.ColorRole.Highlight,
                         QColor(255, 255, 255, 38))
            pal.setColor(QPalette.ColorRole.HighlightedText, rgba(TEXT))
            self.setPalette(pal)
            self.setFrameStyle(QTextEdit.Shape.NoFrame)
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
            self.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
            self.setPlaceholderText(PLACEHOLDER_ES)
            self.setWordWrapMode(QTextOption.WrapMode.NoWrap)
            self.setHorizontalScrollBarPolicy(
                Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            self.setVerticalScrollBarPolicy(
                Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            self.setTabChangesFocus(True)
            self.setAcceptRichText(False)
            self.setCursorWidth(0)          # el cursor se pinta aqui abajo
            self.document().setDocumentMargin(0)
            self.setStyleSheet(
                "QTextEdit { background: transparent; border: none;"
                " padding: 0; selection-background-color:"
                f" rgba(255,255,255,{SELECTION_BG_PCT}%);"
                " selection-color: #EDEEF2; }")
            self.setFixedHeight(self.fontMetrics().height() + 6)
            self._blink_on = True
            self._blink = QTimer(self)
            self._blink.setInterval(530)    # parpadeo estandar de Windows
            self._blink.timeout.connect(self._tick_blink)

        # -- API de una linea (la ventana habla con estas) -------------------
        def text(self) -> str:
            return self.toPlainText()

        def setText(self, value: str) -> None:
            self.setPlainText(value)

        def set_cursor_end(self) -> None:
            cursor = self.textCursor()
            cursor.movePosition(QTextCursor.MoveOperation.End)
            self.setTextCursor(cursor)

        def deselect(self) -> None:
            cursor = self.textCursor()
            cursor.clearSelection()
            self.setTextCursor(cursor)

        def start_blink(self) -> None:
            self._blink_on = True
            self._blink.start()

        def stop_blink(self) -> None:
            self._blink.stop()

        def _tick_blink(self) -> None:
            self._blink_on = not self._blink_on
            self.update()

        def paintEvent(self, event) -> None:
            super().paintEvent(event)
            # cursor acentuado propio: 2px ambar en la posicion real.
            if (self._blink_on and self.hasFocus()
                    and not self.textCursor().hasSelection()):
                rect = self.cursorRect()
                if rect.isValid():
                    painter = QPainter(self.viewport())
                    painter.setRenderHint(
                        QPainter.RenderHint.Antialiasing, True)
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(rgba(ACCENT))
                    painter.drawRoundedRect(
                        QRectF(rect.x() + 0.5, rect.y() + 2.0, 2.0,
                               max(2.0, rect.height() - 4.0)), 1.0, 1.0)

        def keyPressEvent(self, event) -> None:
            key = event.key()
            if key == Qt.Key.Key_Escape:
                self.escape.emit()
                return
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self.returnPressed.emit()
                return
            super().keyPressEvent(event)

    # ── panel de ajustes NATIVO: vive dentro de la ventana de la barra ─────
    PANEL_QSS = (
        "QScrollArea { background: transparent; }"
        "QLabel[class=\"panelGroup\"] { color: rgba(255,255,255,110);"
        " font-size: 10px; letter-spacing: 1.4px; padding: 6px 0 2px 0;"
        " background: transparent; }"
        "QLabel[class=\"panelHint\"] { color: rgba(255,255,255,66);"
        " font-size: 10px; background: transparent; }"
        "QWidget#panelContent { background: transparent; }"
        "QCheckBox { color: #EDEEF2; font-size: 12px; spacing: 9px;"
        " background: transparent; }"
        "QCheckBox::indicator { width: 15px; height: 15px; border-radius: 4px;"
        " border: 1px solid rgba(255,255,255,52);"
        " background: rgba(255,255,255,12); }"
        "QCheckBox::indicator:hover { border-color: rgba(255,255,255,96); }"
        "QCheckBox::indicator:checked { background: #F2B36B;"
        " border-color: #F2B36B; }"
        "QComboBox { background: rgba(255,255,255,13); color: #EDEEF2;"
        " border: 1px solid rgba(255,255,255,26); border-radius: 6px;"
        " padding: 2px 8px; min-height: 19px; max-width: 168px; }"
        "QComboBox::drop-down { width: 18px; border: none; }"
        "QComboBox QAbstractItemView { background: #14151A; color: #EDEEF2;"
        " selection-background-color: rgba(242,179,107,55);"
        " border-radius: 6px; outline: none; }"
        "QSpinBox, QDoubleSpinBox { background: rgba(255,255,255,13);"
        " color: #EDEEF2; border: 1px solid rgba(255,255,255,26);"
        " border-radius: 6px; padding: 2px 6px; min-height: 19px;"
        " max-width: 104px; }"
        "QSpinBox::up-button, QSpinBox::down-button,"
        "QDoubleSpinBox::up-button, QDoubleSpinBox::down-button"
        " { background: rgba(255,255,255,18); border: none; width: 14px; }"
        "QLineEdit { background: rgba(255,255,255,13); color: #EDEEF2;"
        " border: 1px solid rgba(255,255,255,26); border-radius: 6px;"
        " padding: 2px 8px; min-height: 19px; max-width: 220px;"
        " selection-background-color: rgba(255,255,255,38); }"
    )

    class SettingsPanel(QScrollArea):
        """Ajustes dentro de la ventana de la barra: cero web.

        Filas construidas desde qbar.SETTINGS_ITEMS (spec sin Qt).
        Cambiar un control ESCRIBE al instante (on_change -> app) y
        re-nunca lanza: si persistir falla, el panel sigue vivo.
        """

        def __init__(self, get_setting, on_change, parent=None,
                     on_back=None, get_skill_catalog=None,
                     get_activity=None) -> None:
            super().__init__(parent)
            self._get = get_setting
            self._on_change = on_change
            self._on_back = on_back
            self._get_skill_catalog = get_skill_catalog
            self._get_activity = get_activity
            self._active_category: str | None = None
            self._query = ""
            self._category_buttons: dict[str, QPushButton] = {}
            self._rows: list[dict] = []     # {match, key, frame, refresh}
            self._activity_widgets: list[tuple[QLabel, QLabel]] = []
            self._skill_controls: dict[str, tuple[QCheckBox, QCheckBox | None]] = {}
            self._skills_built = False
            self._activity_built = False
            self._built_categories: set[str] = set()
            self._alias_labels: list[QLabel] = []
            self._alias_delete_choice: QComboBox | None = None
            self._alias_list_layout: QVBoxLayout | None = None
            self._alias_feedback: QLabel | None = None
            self._credential_status_labels: dict[str, QLabel] = {}
            self._credential_fields: dict[str, QLineEdit] = {}
            self._twitch_fields: tuple[QLineEdit, QLineEdit] | None = None
            self.setWidgetResizable(True)
            self.setFrameShape(QScrollArea.Shape.NoFrame)
            self.setHorizontalScrollBarPolicy(
                Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            self.setVerticalScrollBarPolicy(
                Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            self.setStyleSheet(PANEL_QSS)
            self._content = QWidget(self)
            self._content.setObjectName("panelContent")
            self._content.setStyleSheet(
                "QWidget#panelContent { background: transparent; }")
            self._layout = QVBoxLayout(self._content)
            self._layout.setContentsMargins(4, 2, 6, 8)
            self._layout.setSpacing(3)
            self._navigation = QWidget(self._content)
            navigation_layout = QVBoxLayout(self._navigation)
            navigation_layout.setContentsMargins(0, 0, 0, 4)
            navigation_layout.setSpacing(5)
            self._back_button = QPushButton("← Todas las categorías",
                                            self._navigation)
            self._back_button.setCursor(Qt.CursorShape.PointingHandCursor)
            self._back_button.setStyleSheet(
                "QPushButton { color: #F2C48B; background: transparent;"
                " border: none; text-align: left; padding: 3px 4px; }"
                "QPushButton:hover { color: #FFE0B4; }")
            self._back_button.clicked.connect(self._back_to_categories)
            navigation_layout.addWidget(self._back_button)
            self._menu = QWidget(self._navigation)
            menu_layout = QGridLayout(self._menu)
            menu_layout.setContentsMargins(0, 0, 0, 0)
            menu_layout.setSpacing(5)
            menu_layout.setColumnStretch(0, 1)
            menu_layout.setColumnStretch(1, 1)
            for index, (category, description) in enumerate(
                    SETTINGS_CATEGORIES):
                button = QPushButton(
                    f"{category}\n{description}", self._menu)
                button.setCursor(Qt.CursorShape.PointingHandCursor)
                button.setMinimumHeight(49)
                button.setMinimumWidth(0)
                button.setSizePolicy(QSizePolicy.Policy.Ignored,
                                     QSizePolicy.Policy.Fixed)
                button.setStyleSheet(
                    "QPushButton { color: #EDEEF2; background:"
                    " rgba(255,255,255,12); border: 1px solid"
                    " rgba(255,255,255,26); border-radius: 7px;"
                    " padding: 6px 8px; text-align: left;"
                    " font-size: 11px; }"
                    "QPushButton:hover { background: rgba(242,179,107,24);"
                    " border-color: rgba(242,179,107,90); }")
                button.clicked.connect(
                    lambda _checked=False, value=category:
                    self.select_category(value))
                menu_layout.addWidget(button, index // 2, index % 2)
                self._category_buttons[category] = button
            navigation_layout.addWidget(self._menu)
            self._layout.addWidget(self._navigation)
            self.setWidget(self._content)

        def resizeEvent(self, event) -> None:
            super().resizeEvent(event)
            self._content.setFixedWidth(max(1, self.viewport().width()))

        def _back_to_categories(self) -> None:
            self.select_category(None)
            if self._on_back is not None:
                self._on_back()
            else:
                self.filter("")

        def select_category(self, category: str | None) -> None:
            self._active_category = (
                category if any(name == category
                                for name, _ in SETTINGS_CATEGORIES) else None)
            if self._active_category == "Actividad":
                if not self._activity_built:
                    self._build_activity_rows()
                    self._activity_built = True
                self._refresh_activity()
            elif self._active_category == "Habilidades":
                if not self._skills_built:
                    self._build_skill_rows()
                    self._skills_built = True
                else:
                    self._refresh_skill_preferences()
            elif self._active_category is not None:
                self._build_category_rows(self._active_category)
            self.filter(self._query)

        # -- valores ---------------------------------------------------------
        def _current(self, key: str, sub: str | None, default):
            try:
                value = self._get(key) if self._get else None
            except Exception:               # pragma: no cover
                value = None
            if sub is not None:
                for part in str(sub).split("."):
                    if not part:
                        continue
                    value = value.get(part) if isinstance(value, dict) else None
            return value if value is not None else default

        def _emit(self, key: str, sub: str | None, value) -> Any:
            """Sube el cambio: 'grants:x' para filas anidadas."""
            full_key = f"{key}:{sub}" if sub else key
            try:
                if self._on_change:
                    result = self._on_change(full_key, value)
                    if result is False:
                        return False
                    if key in {"aliases", "credential",
                               "twitch_credential"}:
                        if key == "aliases" and sub == "set":
                            self._alias_input.clear()
                            self._target_input.clear()
                        elif key == "credential" and sub == "save":
                            field = self._credential_fields.get(
                                str(value.get("provider", "")))
                            if field is not None:
                                field.clear()
                        elif key == "twitch_credential" and sub == "save":
                            if self._twitch_fields is not None:
                                self._twitch_fields[0].clear()
                                self._twitch_fields[1].clear()
                        self._refresh_dynamic_skill_data()
                    return result
            except Exception:               # pragma: no cover
                log.debug("persistir ajuste %s fallo", full_key,
                          exc_info=True)
            return None

        # -- construccion ------------------------------------------------------
        def _label_widget(self, text: str, parent: QWidget) -> QLabel:
            label = QLabel(text, parent)
            label.setStyleSheet(
                "color: #ECEDEF; font-size: 13px; background: transparent;")
            # puede ENCOGER (y recortar el texto) antes que empujar el
            # contenido mas ancho que el panel: sin scroll.horizontal nunca.
            label.setSizePolicy(QSizePolicy.Policy.Ignored,
                                QSizePolicy.Policy.Preferred)
            label.setMinimumWidth(1)
            label.setWordWrap(False)
            return label

        def _labelled_row(self, label: str, control: QWidget) -> QWidget:
            """Fila compuesta: etiqueta a la izquierda y control a la derecha."""
            frame = QFrame(self._content)
            frame.setStyleSheet("background: transparent;")
            lay = QHBoxLayout(frame)
            lay.setContentsMargins(2, 0, 0, 0)
            lay.setSpacing(8)
            # la etiqueta RECIBE el espacio sobrante (stretch 1). Antes iba
            # con un addStretch aparte y, al ser Ignored, terminaba en 1 px:
            # los combos/spines salian SIN nombre al lado.
            lay.addWidget(self._label_widget(label, frame), 1)
            lay.addWidget(control)
            return frame

        def _build_category_rows(self, category: str) -> None:
            if category in self._built_categories:
                return
            self._built_categories.add(category)
            group_label: QLabel | None = None
            group_label_text = ""
            group_category = ""
            for spec in SETTINGS_ITEMS:
                if "group" in spec:
                    group_label_text = spec.get("group") or ""
                    group_category = spec.get("category") or ""
                    if group_category != category:
                        continue
                    group_label = QLabel(
                        group_label_text, self._content)
                    group_label.setProperty("class", "panelGroup")
                    self._layout.addWidget(group_label)
                    self._rows.append({"group": True,
                                       "label": group_label_text,
                                       "category": spec.get("category") or "",
                                       "keys": (), "frame": group_label})
                    continue
                if group_category != category:
                    continue
                key = spec.get("key") or ""
                sub = spec.get("sub")
                label = (spec.get("label") or key) + (
                    " (al reiniciar AURA)" if spec.get("restart") else "")
                option_labels = list(spec.get("option_labels") or ())
                match_text = f"{label} {key} {sub or ''} " \
                    f"{group_label_text} {group_category} " \
                    + " ".join(str(item) for item in option_labels)
                match_text = match_text.lower()
                kind = spec.get("type")
                control = None
                if kind == "toggle":
                    control = QCheckBox(label, self._content)
                    control.setChecked(bool(self._current(key, sub, False)))

                    def refresh(c=control, k=key, s=sub):
                        c.blockSignals(True)
                        c.setChecked(bool(self._current(k, s, False)))
                        c.blockSignals(False)

                    control.toggled.connect(
                        lambda checked, k=key, s=sub:
                        self._emit(k, s, checked))
                elif kind == "choice":
                    options = list(spec.get("options") or ())
                    control = QComboBox(self._content)
                    for index, option in enumerate(options):
                        display = (option_labels[index]
                                   if index < len(option_labels) else option)
                        control.addItem(str(display), option)
                    value = self._current(key, sub, None)
                    if value in options:
                        control.setCurrentIndex(options.index(value))

                    def refresh(c=control, k=key, s=sub, o=options):
                        c.blockSignals(True)
                        current = self._current(k, s, None)
                        c.setCurrentIndex(
                            o.index(current) if current in o else 0)
                        c.blockSignals(False)

                    control.activated.connect(
                        lambda index, c=control, k=key, s=sub:
                        self._emit(k, s, c.itemData(index)))
                elif kind == "color_palette":
                    control = QWidget(self._content)
                    palette_layout = QHBoxLayout(control)
                    palette_layout.setContentsMargins(0, 0, 0, 0)
                    palette_layout.setSpacing(4)
                    swatches: list[tuple[str, QPushButton]] = []
                    for color_name, color_value in OVERLAY_COLOR_PALETTE:
                        swatch = QPushButton(control)
                        swatch.setCheckable(True)
                        swatch.setFixedSize(22, 22)
                        swatch.setCursor(Qt.CursorShape.PointingHandCursor)
                        swatch.setToolTip(f"{color_name} ({color_value})")
                        swatch.setAccessibleName(color_name)
                        swatch.setStyleSheet(
                            "QPushButton { background: "
                            f"{color_value}; border: 2px solid "
                            "rgba(255,255,255,42); border-radius: 11px; }"
                            "QPushButton:hover { border-color: white; }"
                            "QPushButton:checked { border: 3px solid white; }")
                        swatch.clicked.connect(
                            lambda _checked=False, k=key, c=color_value:
                            self._emit(k, None, c))
                        palette_layout.addWidget(swatch)
                        swatches.append((color_value, swatch))

                    def refresh(items=swatches, k=key):
                        current = str(self._current(
                            k, None, OVERLAY_COLOR_PALETTE[0][1])).upper()
                        for color_value, swatch in items:
                            swatch.setChecked(
                                color_value.upper() == current)

                elif kind == "action":
                    # Explicit one-shot action (e.g. "Probar aviso proactivo").
                    # The value is not persisted: the app handles the key.
                    control = QPushButton(label, self._content)
                    control.setCursor(Qt.CursorShape.PointingHandCursor)
                    control.setStyleSheet(
                        "QPushButton { color: #F2C48B; background:"
                        " rgba(255,255,255,12); border: 1px solid"
                        " rgba(255,255,255,28); border-radius: 7px;"
                        " padding: 3px 10px; }"
                        "QPushButton:hover { background: rgba(255,255,255,22); }")
                    control.clicked.connect(
                        lambda _checked=False, k=key, s=sub:
                        self._emit(k, s, True))

                    def refresh() -> None:
                        return None
                elif kind == "number":
                    decimals = int(spec.get("decimals") or 0)
                    if decimals:
                        control = QDoubleSpinBox(self._content)
                        control.setDecimals(decimals)
                        control.setSingleStep(float(spec.get("step") or 1))
                        control.setRange(float(spec.get("min") or 0),
                                         float(spec.get("max") or 100))
                        control.setValue(
                            float(self._current(key, sub,
                                                spec.get("min") or 0)))

                        def refresh(c=control, k=key, s=sub, mn=spec.get("min") or 0):
                            c.blockSignals(True)
                            c.setValue(float(self._current(k, s, mn)))
                            c.blockSignals(False)

                        control.valueChanged.connect(
                            lambda value, k=key, s=sub:
                            self._emit(k, s, round(float(value), 2)))
                    else:
                        control = QSpinBox(self._content)
                        control.setSingleStep(int(spec.get("step") or 1))
                        control.setRange(int(spec.get("min") or 0),
                                         int(spec.get("max") or 9999))
                        control.setValue(
                            int(self._current(key, sub,
                                              spec.get("min") or 0)))

                        def refresh(c=control, k=key, s=sub, mn=spec.get("min") or 0):
                            c.blockSignals(True)
                            c.setValue(int(self._current(k, s, mn) or 0))
                            c.blockSignals(False)

                        control.valueChanged.connect(
                            lambda value, k=key, s=sub:
                            self._emit(k, s, int(value)))
                else:                      # text (nunca claves: solo config)
                    control = QLineEdit(self._content)
                    if spec.get("placeholder"):
                        control.setPlaceholderText(str(spec["placeholder"]))
                    control.setText(str(self._current(key, sub, "")))

                    def refresh(c=control, k=key, s=sub):
                        c.blockSignals(True)
                        c.setText(str(self._current(k, s, "")))
                        c.blockSignals(False)

                    control.editingFinished.connect(
                        lambda c=control, k=key, s=sub:
                        self._emit(k, s, c.text().strip()))
                refresh()
                if kind in ("toggle", "action"):
                    frame = control          # el checkbox/boton YA trae el texto
                else:
                    frame = self._labelled_row(label, control)
                self._rows.append({
                    "group": False, "match": match_text, "key": key,
                    "frame": frame, "control": control,
                    "refresh": refresh, "kind": kind, "label": label})
                self._layout.addWidget(frame)

        def _add_dynamic_group(self, title: str, category: str) -> None:
            label = QLabel(title, self._content)
            label.setProperty("class", "panelGroup")
            self._layout.addWidget(label)
            self._rows.append({
                "group": True, "label": title, "category": category,
                "keys": (), "frame": label})

        def _add_dynamic_hint(self, text: str, category: str,
                              match: str = "") -> QLabel:
            label = QLabel(text, self._content)
            label.setWordWrap(True)
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setStyleSheet(
                "color: rgba(255,255,255,150); font-size: 11px;"
                " padding: 2px 4px; background: transparent;")
            self._layout.addWidget(label)
            self._rows.append({
                "group": False, "match": (match or text).casefold(),
                "frame": label, "category": category})
            return label

        def _build_skill_rows(self) -> None:
            self._add_dynamic_group("Habilidades instaladas", "Habilidades")
            try:
                catalog = (self._get_skill_catalog()
                           if self._get_skill_catalog else {})
            except Exception:
                log.exception("cargar catalogo de habilidades fallo")
                catalog = {"error": "No se pudo cargar el catálogo."}
            if catalog.get("error"):
                self._add_dynamic_hint(
                    str(catalog["error"]), "Habilidades", "error catálogo")
            skills = catalog.get("skills", [])
            if not skills:
                self._add_dynamic_hint(
                    "No hay habilidades disponibles.", "Habilidades")
            for skill in skills:
                skill_id = str(skill.get("id", ""))
                name = str(skill.get("name") or skill_id)
                risk = int(skill.get("risk_level", 0))
                locked = bool(skill.get("confirmation_locked"))
                row = QFrame(self._content)
                row.setStyleSheet("background: transparent;")
                column = QVBoxLayout(row)
                column.setContentsMargins(2, 2, 2, 5)
                column.setSpacing(2)
                enabled = QCheckBox(f"{name}  ·  {skill_id}", row)
                enabled.setChecked(bool(skill.get("enabled", True)))
                enabled.setEnabled(risk < 3)
                enabled.toggled.connect(
                    lambda value, sid=skill_id:
                    self._emit("skill_enabled", sid, value))
                column.addWidget(enabled)
                risk_label = ("Bloqueada por política" if risk >= 3 else
                              "Libre" if risk == 0 else
                              "Requiere confirmación")
                description = str(skill.get("description") or "")
                detail = QLabel(
                    f"Riesgo: {risk_label}. {description}", row)
                detail.setWordWrap(True)
                detail.setTextFormat(Qt.TextFormat.PlainText)
                detail.setStyleSheet(
                    "color: rgba(255,255,255,130); font-size: 10px;"
                    " padding-left: 24px; background: transparent;")
                column.addWidget(detail)
                self._layout.addWidget(row)
                self._rows.append({
                    "group": False,
                    "match": f"{name} {skill_id} {risk_label} "
                             f"{description}".casefold(),
                    "frame": row, "category": "Habilidades"})
                if risk < 3:
                    confirmation_text = (
                        f"Confirmación obligatoria · {skill_id}"
                        if locked else f"Pedir confirmación · {skill_id}")
                    confirmation = QCheckBox(confirmation_text, self._content)
                    confirmation.setEnabled(not locked)
                    confirmation.setChecked(
                        True if locked else
                        bool(skill.get("confirmation_enabled", True)))
                    confirmation.toggled.connect(
                        lambda value, sid=skill_id:
                        self._emit("skill_confirmations", sid, value))
                    self._layout.addWidget(confirmation)
                    self._rows.append({
                        "group": False,
                        "match": confirmation_text.casefold(),
                        "frame": confirmation, "category": "Habilidades"})
                else:
                    confirmation = None
                self._skill_controls[skill_id] = (enabled, confirmation)

            self._add_dynamic_group("Alias guardados", "Habilidades")
            if catalog.get("aliases_error"):
                self._add_dynamic_hint(
                    str(catalog["aliases_error"]), "Habilidades",
                    "error alias")
            else:
                self._build_alias_controls(catalog.get("aliases", []))

            self._add_dynamic_group(
                "Claves y credenciales", "Habilidades")
            credential_status = catalog.get("credentials", [])
            if catalog.get("credentials_error"):
                self._add_dynamic_hint(
                    str(catalog["credentials_error"]), "Habilidades",
                    "error credential manager")
            else:
                self._build_credential_controls(credential_status)

        def _build_alias_controls(self, aliases: list[dict]) -> None:
            form = QFrame(self._content)
            form.setStyleSheet("background: transparent;")
            layout = QVBoxLayout(form)
            layout.setContentsMargins(2, 2, 2, 5)
            layout.setSpacing(4)
            self._alias_input = QLineEdit(form)
            self._alias_input.setPlaceholderText("Alias")
            self._target_input = QLineEdit(form)
            self._target_input.setPlaceholderText("Nombre real o destino")
            self._alias_feedback = QLabel("", form)
            self._alias_feedback.setWordWrap(True)
            self._alias_feedback.setStyleSheet(
                "color: rgba(255,255,255,145); font-size: 10px;"
                " background: transparent;")
            self._alias_service = QComboBox(form)
            for service, title in (
                    ("any", "Todos"), ("twitch", "Twitch"),
                    ("youtube", "YouTube"), ("tiktok", "TikTok"),
                    ("spotify", "Spotify")):
                self._alias_service.addItem(title, service)
            add_button = QPushButton("Guardar alias", form)
            add_button.clicked.connect(self._save_alias_from_panel)
            layout.addWidget(self._alias_input)
            layout.addWidget(self._target_input)
            layout.addWidget(self._alias_service)
            layout.addWidget(add_button)
            layout.addWidget(self._alias_feedback)
            self._layout.addWidget(form)
            self._rows.append({
                "group": False,
                "match": "guardar crear alias twitch youtube tiktok spotify",
                "frame": form, "category": "Habilidades"})

            self._alias_list = QWidget(self._content)
            self._alias_list.setStyleSheet("background: transparent;")
            self._alias_list_layout = QVBoxLayout(self._alias_list)
            self._alias_list_layout.setContentsMargins(0, 0, 0, 0)
            self._alias_list_layout.setSpacing(2)
            self._layout.addWidget(self._alias_list)
            self._alias_delete_choice = QComboBox(self._content)
            delete_button = QPushButton("Eliminar alias seleccionado",
                                        self._content)
            delete_button.clicked.connect(self._delete_alias_from_panel)
            self._layout.addWidget(self._alias_delete_choice)
            self._layout.addWidget(delete_button)
            self._rows.append({
                "group": False, "match": "eliminar borrar alias",
                "frame": self._alias_delete_choice,
                "category": "Habilidades"})
            self._rows.append({
                "group": False, "match": "eliminar borrar alias",
                "frame": delete_button, "category": "Habilidades"})
            self._refresh_alias_list(aliases)

        def _save_alias_from_panel(self) -> None:
            alias = self._alias_input.text().strip()
            target = self._target_input.text().strip()
            if not alias or not target:
                self._add_alias_feedback(
                    "Escribe un alias y su destino antes de guardarlo.")
                return
            self._emit("aliases", "set", {
                "alias": alias, "target": target,
                "service": self._alias_service.currentData(),
            })

        def _delete_alias_from_panel(self) -> None:
            selected = (self._alias_delete_choice.currentData()
                        if self._alias_delete_choice is not None else None)
            if not selected:
                self._add_alias_feedback("No hay ningún alias seleccionado.")
                return
            self._emit("aliases", "delete", {
                "alias": selected[0], "service": selected[1],
            })

        def _add_alias_feedback(self, message: str) -> None:
            if self._alias_feedback is not None:
                self._alias_feedback.setText(message)

        def _build_credential_controls(
                self, credentials: list[dict]) -> None:
            statuses = {str(item.get("id")): item for item in credentials}
            provider_names = (
                ("groq", "Groq"), ("openrouter", "OpenRouter"),
                ("elevenlabs", "ElevenLabs"), ("openai", "OpenAI"),
                ("github", "GitHub"), ("youtube", "YouTube"),
                ("tavily", "Tavily"),
            )
            for provider, name in provider_names:
                credential = statuses.get(provider, {})
                status = self._add_dynamic_hint(
                    f"{name}: "
                    + ("Configurada" if credential.get("configured")
                       else "No configurada"),
                    "Habilidades", f"{name} {provider} clave")
                self._credential_status_labels[provider] = status
                self._add_secret_field(provider, name)
            twitch = statuses.get("twitch", {})
            self._credential_status_labels["twitch"] = \
                self._add_dynamic_hint(
                    "Twitch: " + ("Configurada"
                                  if twitch.get("configured")
                                  else "No configurada"),
                    "Habilidades", "twitch credenciales")
            self._add_twitch_fields()
            self._add_dynamic_hint(
                "Las claves se envían directamente a Credential Manager. "
                "Aura no las conserva en Ajustes ni en el historial.",
                "Habilidades", "credenciales clave credential manager")

        def _secret_line_edit(self, placeholder: str,
                              parent: QWidget) -> QLineEdit:
            field = QLineEdit(parent)
            field.setPlaceholderText(placeholder)
            field.setEchoMode(QLineEdit.EchoMode.Password)
            field.setClearButtonEnabled(True)
            return field

        def _add_secret_field(self, provider: str, name: str) -> None:
            row = QFrame(self._content)
            row.setStyleSheet("background: transparent;")
            layout = QVBoxLayout(row)
            layout.setContentsMargins(2, 1, 2, 3)
            layout.setSpacing(3)
            field = self._secret_line_edit(f"Clave de {name}", row)
            self._credential_fields[provider] = field
            save = QPushButton(f"Guardar clave de {name}", row)
            save.clicked.connect(
                lambda _checked=False, p=provider, f=field:
                self._emit("credential", "save", {
                    "provider": p, "secret": f.text(),
                }))
            delete = QPushButton(f"Borrar clave de {name}", row)
            delete.clicked.connect(
                lambda _checked=False, p=provider:
                self._emit("credential", "delete", p))
            layout.addWidget(field)
            layout.addWidget(save)
            layout.addWidget(delete)
            self._layout.addWidget(row)
            self._rows.append({
                "group": False,
                "match": f"clave credencial {provider} {name}".casefold(),
                "frame": row, "category": "Habilidades"})

        def _add_twitch_fields(self) -> None:
            row = QFrame(self._content)
            row.setStyleSheet("background: transparent;")
            layout = QVBoxLayout(row)
            layout.setContentsMargins(2, 1, 2, 3)
            layout.setSpacing(3)
            client_id = self._secret_line_edit("Twitch Client ID", row)
            client_secret = self._secret_line_edit(
                "Twitch Client Secret", row)
            self._twitch_fields = (client_id, client_secret)
            save = QPushButton("Guardar credenciales Twitch", row)
            save.clicked.connect(lambda: self._emit(
                "twitch_credential", "save", {
                    "client_id": client_id.text(),
                    "client_secret": client_secret.text(),
                }))
            delete = QPushButton("Borrar credenciales Twitch", row)
            delete.clicked.connect(
                lambda: self._emit("twitch_credential", "delete", True))
            layout.addWidget(client_id)
            layout.addWidget(client_secret)
            layout.addWidget(save)
            layout.addWidget(delete)
            self._layout.addWidget(row)
            self._rows.append({
                "group": False, "match": "twitch client id secret",
                "frame": row, "category": "Habilidades"})

        def _refresh_skill_preferences(self) -> None:
            if not self._skill_controls:
                return
            enabled_values = self._current("skill_enabled", None, {})
            confirmation_values = self._current(
                "skill_confirmations", None, {})
            advanced_enabled = bool(self._current(
                "advanced_mode_enabled", None, True))
            if not isinstance(enabled_values, dict):
                enabled_values = {}
            if not isinstance(confirmation_values, dict):
                confirmation_values = {}
            for skill_id, (enabled, confirmation) in \
                    self._skill_controls.items():
                enabled.blockSignals(True)
                enabled.setChecked(
                    enabled_values.get(skill_id, True) is not False)
                enabled.blockSignals(False)
                if confirmation is not None:
                    confirmation.blockSignals(True)
                    confirmation.setChecked(
                        confirmation_values.get(skill_id, True) is not False)
                    confirmation.blockSignals(False)
            if "powershell_run" in self._skill_controls:
                self._skill_controls["powershell_run"][0].setEnabled(
                    advanced_enabled)

        def _apply_skill_preferences(self, catalog: dict) -> None:
            for skill in catalog.get("skills", []):
                controls = self._skill_controls.get(str(skill.get("id", "")))
                if controls is None:
                    continue
                enabled, confirmation = controls
                enabled.blockSignals(True)
                enabled.setChecked(bool(skill.get("enabled", True)))
                enabled.setEnabled(int(skill.get("risk_level", 0)) < 3)
                enabled.blockSignals(False)
                if confirmation is not None:
                    confirmation.blockSignals(True)
                    confirmation.setChecked(
                        bool(skill.get("confirmation_enabled", True)))
                    confirmation.blockSignals(False)

        def _refresh_dynamic_skill_data(self) -> None:
            if self._get_skill_catalog is None:
                return
            try:
                catalog = self._get_skill_catalog()
            except Exception:
                log.exception("actualizar datos de skills fallo")
                return
            if catalog.get("error"):
                return
            self._apply_skill_preferences(catalog)
            self._refresh_alias_list(catalog.get("aliases", []))
            self._refresh_credential_status(catalog.get("credentials", []))

        def _refresh_alias_list(self, aliases: list[dict]) -> None:
            if self._alias_list_layout is None:
                return
            while self._alias_list_layout.count():
                item = self._alias_list_layout.takeAt(0)
                widget = item.widget()
                if widget is not None:
                    widget.deleteLater()
            self._alias_labels = []
            if self._alias_delete_choice is not None:
                self._alias_delete_choice.blockSignals(True)
                self._alias_delete_choice.clear()
            if aliases:
                for alias in aliases:
                    display = (f"{alias.get('alias', '')} → "
                               f"{alias.get('target', '')} "
                               f"({alias.get('service', 'any')})")
                    label = QLabel(display, self._alias_list)
                    label.setWordWrap(True)
                    label.setTextFormat(Qt.TextFormat.PlainText)
                    label.setStyleSheet(
                        "color: rgba(255,255,255,150); font-size: 11px;"
                        " padding: 2px 4px; background: transparent;")
                    self._alias_list_layout.addWidget(label)
                    self._alias_labels.append(label)
                    if self._alias_delete_choice is not None:
                        self._alias_delete_choice.addItem(
                            display, (alias.get("alias", ""),
                                     alias.get("service", "any")))
            else:
                label = QLabel(
                    "Aún no hay alias. Por ejemplo: el pelado → Ibai "
                    "(Twitch).", self._alias_list)
                label.setWordWrap(True)
                label.setStyleSheet(
                    "color: rgba(255,255,255,145); font-size: 11px;"
                    " background: transparent;")
                self._alias_list_layout.addWidget(label)
            if self._alias_delete_choice is not None:
                self._alias_delete_choice.blockSignals(False)

        def _refresh_credential_status(self, credentials: list[dict]) -> None:
            statuses = {str(item.get("id")): item for item in credentials}
            for provider, label in self._credential_status_labels.items():
                item = statuses.get(provider, {})
                name = str(item.get("name") or provider.title())
                state = ("Configurada" if item.get("configured")
                         else "No configurada")
                label.setText(f"{name}: {state}")

        def _build_activity_rows(self) -> None:
            self._add_dynamic_group("Actividad reciente", "Actividad")
            refresh = QPushButton("Actualizar actividad", self._content)
            refresh.setCursor(Qt.CursorShape.PointingHandCursor)
            refresh.setStyleSheet(
                "QPushButton { color: #F2C48B; background:"
                " rgba(255,255,255,12); border: 1px solid"
                " rgba(255,255,255,28); border-radius: 7px;"
                " padding: 3px 10px; text-align: left; }"
                "QPushButton:hover { background: rgba(255,255,255,22); }")
            refresh.clicked.connect(self._refresh_activity)
            self._layout.addWidget(refresh)
            self._rows.append({
                "group": False, "match": "actualizar actividad",
                "frame": refresh, "category": "Actividad"})
            for _ in range(12):
                frame = QFrame(self._content)
                frame.setStyleSheet("background: transparent;")
                column = QVBoxLayout(frame)
                column.setContentsMargins(3, 3, 3, 5)
                column.setSpacing(1)
                title = QLabel("", frame)
                title.setTextFormat(Qt.TextFormat.PlainText)
                title.setStyleSheet(
                    "color: #F2C48B; font-size: 11px;"
                    " background: transparent;")
                body = QLabel("", frame)
                body.setWordWrap(True)
                body.setTextFormat(Qt.TextFormat.PlainText)
                body.setStyleSheet(
                    "color: rgba(255,255,255,145); font-size: 10px;"
                    " background: transparent;")
                column.addWidget(title)
                column.addWidget(body)
                self._layout.addWidget(frame)
                self._activity_widgets.append((title, body))
                self._rows.append({
                    "group": False, "match": "actividad historial acción",
                    "frame": frame, "category": "Actividad"})

        def _refresh_activity(self) -> None:
            try:
                entries = self._get_activity() if self._get_activity else []
            except Exception:
                log.exception("cargar actividad fallo")
                entries = [{"title": "No se pudo cargar la actividad",
                            "detail": "Revisa el registro local de Aura."}]
            if not entries:
                entries = [{
                    "title": "Sin actividad de habilidades todavía",
                    "detail": "Las acciones confirmadas o rechazadas "
                              "aparecerán aquí.",
                }]
            for index, (title, body) in enumerate(self._activity_widgets):
                entry = entries[index] if index < len(entries) else None
                title.setText(str(entry.get("title", ""))[:180] if entry else "")
                body.setText(str(entry.get("detail", ""))[:360] if entry else "")
                title.parentWidget().setVisible(entry is not None)

        def _build_matching_categories(self, query: str) -> None:
            import unicodedata

            def norm(text: str) -> str:
                decomposed = unicodedata.normalize("NFKD", text or "")
                return "".join(char for char in decomposed
                               if not unicodedata.combining(char)).casefold()

            tokens = [token for token in norm(query).split() if token]
            if not tokens or len(query.strip()) < 3 or len(tokens[-1]) < 2:
                return
            matched: set[str] = set()
            group = ""
            category = ""
            for spec in SETTINGS_ITEMS:
                if "group" in spec:
                    group = str(spec.get("group") or "")
                    category = str(spec.get("category") or "")
                    continue
                haystack = norm(" ".join((
                    str(spec.get("label") or ""),
                    str(spec.get("key") or ""),
                    str(spec.get("sub") or ""),
                    group, category,
                    " ".join(spec.get("option_labels") or ()),
                )))
                if all(token in haystack for token in tokens):
                    matched.add(category)
            for name, description in SETTINGS_CATEGORIES:
                if all(token in norm(f"{name} {description}")
                       for token in tokens):
                    matched.add(name)
            if any(token in {"skill", "skills", "habilidad", "habilidades",
                             "alias", "credencial", "credenciales"}
                   for token in tokens):
                matched.add("Habilidades")
            if any(token in {"actividad", "historial", "acciones"}
                   for token in tokens):
                matched.add("Actividad")
            for name in matched:
                if name == "Habilidades" and not self._skills_built:
                    self._build_skill_rows()
                    self._skills_built = True
                elif name == "Actividad" and not self._activity_built:
                    self._build_activity_rows()
                    self._activity_built = True
                else:
                    self._build_category_rows(name)

        def apply_values(self) -> None:
            """Refresca los controles desde settings (sin re-disparo)."""
            for row in self._rows:
                refresh = row.get("refresh")
                if refresh is not None:
                    try:
                        refresh()
                    except Exception:       # pragma: no cover
                        log.debug("refresh %s fallo", row.get("key"),
                                  exc_info=True)

        def filter(self, query: str) -> None:
            """Navega categorías o filtra ajustes por su etiqueta."""
            import unicodedata

            def norm(text: str) -> str:
                stripped = unicodedata.normalize("NFKD", text or "")
                return "".join(c for c in stripped if not
                               unicodedata.combining(c)).lower()

            tokens = [t for t in norm(query).split() if t]
            self._query = query
            if self._active_category is None and tokens:
                self._build_matching_categories(query)
            show_menu = self._active_category is None and not tokens
            self._menu.setVisible(show_menu)
            self._back_button.setVisible(not show_menu)
            last_group: dict | None = None
            for row in self._rows:
                frame = row.get("frame")
                if row.get("group"):
                    if last_group is not None:
                        last_group["frame"].setVisible(
                            bool(last_group.get("any")))
                    last_group = row
                    row["any"] = (
                        self._active_category is not None
                        and row.get("category") == self._active_category
                        and not tokens)
                    continue
                group_matches = (
                    self._active_category is None
                    or (last_group is not None and
                        last_group.get("category") == self._active_category))
                ok = (not show_menu and group_matches
                      and (not tokens or all(t in row["match"]
                                             for t in tokens)))
                frame.setVisible(ok)
                if ok and last_group is not None:
                    last_group["any"] = True
            if last_group is not None:
                last_group["frame"].setVisible(bool(last_group.get("any")))

        def preferred_height(self, width: int) -> int:
            """Alto que PIDEN las filas (con techo PANEL_MAX_H)."""
            content = self.widget()
            hint = 0
            try:
                hint = content.sizeHint().height()
            except Exception:               # pragma: no cover
                hint = 0
            if hint <= 0:                   # pragma: no cover
                hint = 24 * sum(1 for row in self._rows)
            return max(96, min(int(hint), PANEL_MAX_H))

    class BarWindow(QWidget, BarState):
        """La barra: frameless, tool (sin taskbar), always-on-top,
        translucida, pintada a mano con QPainter. Con modo AJUSTES:
        escribir /settings expande el panel nativo (sin web, sin WebView2)."""

        submitted = Signal(str)
        gone = Signal()                     # quedo oculta del todo

        def __init__(self, on_submit: Callable[[str], None] | None = None,
                     bar_w: Any = None,
                     on_setting: Callable[[str, Any], None] | None = None,
                     get_setting: Callable[[str], Any] | None = None,
                     get_skill_catalog: Callable[[], dict] | None = None,
                     get_activity: Callable[[], list] | None = None) -> None:
            QWidget.__init__(self)
            BarState.__init__(self)
            self._on_submit = on_submit
            self._on_setting = on_setting
            self._get_setting = get_setting
            self._get_skill_catalog = get_skill_catalog
            self._get_activity = get_activity
            self._bar_w = clamp_width(bar_w)
            self._anim_enabled = anim_ms is None or anim_ms > 0
            scale = (anim_ms / OPEN_MS) if (anim_ms and anim_ms > 0) else 1.0
            self._open_ms = max(1, int(OPEN_MS * scale))
            self._close_ms = max(1, int(CLOSE_MS * scale))
            self._forced_effect = forced_effect
            self._effect = "painted"        # hasta detectar lo contrario
            self._margin = 0
            self._target = (0, 0)
            self._open_t = 1.0              # progreso de apertura (0..1)
            self._hint_t = 0.0              # opacidad del "↵"
            self._think_phase = 0.0
            self._shadow: QPixmap | None = None
            self._t_open_called = 0.0
            self._t_first_paint = 0.0
            self._last_report = 0.0
            # guard de clic-fuera (WH_MOUSE_LL): nulo cuando esta oculta
            self._shown_at = 0.0
            self._click_hook = None
            self._hook_ref: Any = None
            # modo AJUSTES: /settings expande el panel nativo (sin web)
            self._settings_mode = False
            self._pending_panel = False
            self._panel_t = 0.0
            self._panel_full = 0
            self._panel = None
            self._panel_anim = QVariantAnimation(self)
            self._panel_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
            self._panel_anim.valueChanged.connect(self._apply_panel)
            self._panel_anim.finished.connect(self._panel_done)

            self.setWindowFlags(Qt.WindowType.FramelessWindowHint
                                | Qt.WindowType.WindowStaysOnTopHint
                                | Qt.WindowType.Tool)
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
            self.setWindowTitle("AURA Bar")     # nunca visible (frameless)

            self._input = BarInput(self)
            self._input.escape.connect(self._on_input_escape)
            self._input.returnPressed.connect(self._send)
            self._input.textChanged.connect(self._text_changed)

            # animaciones: fade por propiedad + desliz por valor + hint
            self._fade = QPropertyAnimation(self, b"windowOpacity", self)
            self._fade.setEasingCurve(QEasingCurve.Type.OutQuart)
            self._slide = QVariantAnimation(self)
            self._slide.setEasingCurve(QEasingCurve.Type.OutQuart)
            self._slide.valueChanged.connect(self._apply_slide)
            self._slide.finished.connect(self._slide_done)
            self._hint = QVariantAnimation(self)
            self._hint.setDuration(HINT_FADE_MS)
            self._hint.setEasingCurve(QEasingCurve.Type.OutCubic)
            self._hint.valueChanged.connect(self._set_hint_t)
            # "thinking": linea fina que recorre el borde inferior
            self._think = QTimer(self)
            self._think.setInterval(33)          # ~30 fps, solo visible
            self._think.timeout.connect(self._tick_think)
            # foco ajeno: breve gracia antes de esconder
            self._focus_grace = QTimer(self)
            self._focus_grace.setSingleShot(True)
            self._focus_grace.setInterval(FOCUS_GRACE_MS)
            self._focus_grace.timeout.connect(self._focus_lost_now)
            # red de seguridad: si el event loop se cuelga un momento y la
            # QPropertyAnimation queda a medias (barra a la vista, estado
            # CLOSING/OPENING), esto la termina. Nunca corre mas que el
            # intervalo de su animacion + margen.
            self._safety = QTimer(self)
            self._safety.setSingleShot(True)
            self._safety.timeout.connect(self._safety_net)

            self._layout()
            self._install_effects()
            # pre-calienta fuentes/sombra SIN mostrar nada: el primer show
            # no paga nada y no parpadea (nunca hubo fondo blanco).
            _ = self.grab()

        # -- medidas ----------------------------------------------------------
        def _base_height(self) -> int:
            return BAR_H + 2 * self._margin

        def _layout(self) -> None:
            self._margin = 26 if self._effect_mode() == "painted" else 0
            self.resize(QSize(self._bar_w + 2 * self._margin,
                              self._base_height()
                              + int(round(self._panel_full
                                          * self._panel_t))))
            left = self._margin + input_left()
            right = self._bar_w - PAD_X - 22       # hueco del "↵"
            h = self._input.height()               # alto del texto, centrado
            self._input.setGeometry(left, self._margin + (BAR_H - h) // 2,
                                    max(20, right - left), h)
            panel = self._panel
            if panel is not None:
                panel.setGeometry(self._margin,
                                  self._margin + BAR_H + PANEL_VPADDING,
                                  self._bar_w,
                                  max(1, panel.height()))

        def _bar_rect(self) -> QRectF:
            m = self._margin
            return QRectF(m, m, float(self._bar_w), float(BAR_H))

        def _effect_mode(self) -> str:
            return self._forced_effect or self._effect

        # -- efectos nativos ---------------------------------------------------
        def _physical_size(self) -> tuple[int, int]:
            """Tamano de ventana en PIXELES FISICOS (las regiones de GDI/
            DWM se dan en fisicos; Qt reporta logicos por DPI del monitor).
            No confundir nunca con el tamano logico del widget."""
            try:
                dpr = float(self.devicePixelRatioF())
            except Exception:               # pragma: no cover
                dpr = 1.0
            return (max(2, round(self.width() * dpr)),
                    max(2, round(self.height() * dpr)))

        def _install_effects(self) -> None:
            """Detecta y aplica el modo de efecto UNA vez (nunca lanza)."""
            if self._forced_effect:
                self._effect = self._forced_effect
                self._layout()
                return
            try:
                hwnd = int(self.winId())     # fuerza la ventana nativa
            except Exception:               # pragma: no cover
                log.warning("sin HWND para efectos; barra pintada")
                self._effect = "painted"
                self._layout()
                return
            phys_w, phys_h = self._physical_size()
            mode = select_effect(hwnd, windows_build(), phys_w, phys_h)
            self._effect = mode
            self._layout()
            if mode == "blur":
                # la region se calculo con el tamano de arranque; con el
                # tamano final (sin margenes) se re-aplica exacta.
                try:
                    from aura import winglass

                    winglass.shape_window(
                        hwnd, *self._physical_size(),
                        dpi=winglass.dpi_for_window(hwnd))
                except Exception:           # pragma: no cover
                    log.debug("shape final fallo (cosmetico)", exc_info=True)
            log.info("bar efectos: %s (build=%d)", mode, windows_build())

        def _reapply_shape(self) -> None:
            """Re-aplica la forma al cambiar de monitor (DPI distinto)."""
            if self._effect_mode() != "blur" or not self.isVisible():
                return
            try:
                from aura import winglass

                winglass.shape_window(int(self.winId()),
                                      *self._physical_size(),
                                      dpi=winglass.dpi_for_window(
                                          int(self.winId())))
            except Exception:               # pragma: no cover
                log.debug("reapply shape fallo (cosmetico)", exc_info=True)

        # -- modo AJUSTES (/settings): panel nativo, cero web -----------------
        def _ensure_panel(self):
            if self._panel is None:
                self._panel = SettingsPanel(
                    self._get_setting, self._on_setting_change, self,
                    on_back=self._input.clear,
                    get_skill_catalog=self._get_skill_catalog,
                    get_activity=self._get_activity)
                self._panel.setVisible(False)
                self._layout()
            return self._panel

        def _panel_done(self) -> None:
            """Termina el despliegue: si quedo a mitad, ciérralo de una."""
            if self._panel_t < 1.0:
                self._apply_panel(0.0)

        def _apply_panel(self, value) -> None:
            t = max(0.0, min(1.0, float(value)))
            self._panel_t = t
            panel = self._ensure_panel()
            grow = int(round(self._panel_full * t))
            panel.setGeometry(self._margin,
                              self._margin + BAR_H + PANEL_VPADDING,
                              self._bar_w, max(1, grow))
            panel.setVisible(self._settings_mode and grow > 0)
            target_h = self._base_height() + grow
            if self.height() != target_h:
                self.resize(self.width(), target_h)
            if self._effect_mode() == "blur":
                # la region del DWM fue cortada para la BARRA; con el panel
                # desplegado la ventana crece y la forma debe cubrirla
                # completa, si no el panel queda RECORTADO (invisible).
                self._reapply_shape()
            self.update()

        @Slot()
        def open_settings(self) -> None:
            """Orden de la app (hilo al hilo Qt): /settings -> panel."""
            self._pending_panel = True
            if (self.state in (BarState.HIDDEN, BarState.CLOSING)
                    or not self.isVisible()):
                self.open_bar()
            else:
                self._enter_settings()

        def _enter_settings(self) -> None:
            self._pending_panel = False
            self._settings_mode = True
            panel = self._ensure_panel()
            panel.apply_values()
            panel.select_category(None)
            panel.filter("")
            self._panel_full = panel.preferred_height(self._bar_w)
            self._panel_t = 0.0
            self._hint.stop()
            self._set_hint_t(0.0)
            self._input.setPlaceholderText(PANEL_PLACEHOLDER_ES)
            self._input.clear()          # la linea filtra; el comando no queda
            self._input.deselect()
            self._input.set_cursor_end()
            self.state = BarState.OPEN
            if self._anim_enabled:
                self._panel_anim.stop()
                self._panel_anim.setDuration(PANEL_OPEN_MS)
                self._panel_anim.setStartValue(0.0)
                self._panel_anim.setEndValue(1.0)
                self._panel_anim.start()
            else:
                self._apply_panel(1.0)
            self._input.setFocus(Qt.FocusReason.ShortcutFocusReason)
            self._input.start_blink()
            self.update()

        def _exit_settings(self, hide_after: bool = False) -> None:
            if not self._settings_mode:
                if hide_after:
                    self.close_without_send()
                return
            self._settings_mode = False
            self._input.setPlaceholderText(PLACEHOLDER_ES)
            self._input.clear()          # la linea vuelve a ser de comandos
            self._panel_anim.stop()
            if self._anim_enabled:
                self._panel_anim.setDuration(PANEL_CLOSE_MS)
                self._panel_anim.setStartValue(self._panel_t)
                self._panel_anim.setEndValue(0.0)
                self._panel_anim.start()
            else:
                self._apply_panel(0.0)
            if hide_after:
                self.close_without_send()

        def _on_input_escape(self) -> None:
            """Esc: 1) cierra el panel de ajustes; 2) cierra la barra."""
            if self._settings_mode:
                self._exit_settings(hide_after=False)
            else:
                self.close_without_send()

        def _on_setting_change(self, key: str, value) -> None:
            if key == "bar_width" and isinstance(value, (int, float)):
                try:
                    self._reposition_for_width(clamp_width(int(value)))
                except Exception:           # pragma: no cover
                    log.debug("ancho en vivo fallo", exc_info=True)
            try:
                if self._on_setting is not None:
                    result = self._on_setting(key, value)
                    if result is False:
                        return False
                if key == "profile:reset" and self._panel is not None:
                    self._panel.apply_values()
                return True
            except Exception:               # pragma: no cover
                log.debug("persistir ajuste %s fallo", key, exc_info=True)

        def _reposition_for_width(self, width: int) -> None:
            """Cambia el ancho de la barra EN VIVO (desde el panel)."""
            self._bar_w = clamp_width(width)
            self._layout()
            if self._panel is not None:
                self._apply_panel(self._panel_t)
            if self._effect_mode() == "blur":
                self._reapply_shape()
            self.update()

        # -- abrir / cerrar ---------------------------------------------------
        def _try_disconnect(self, signal) -> None:
            """disconnect() sin warning cuando nadie estaba conectado."""
            import warnings

            with warnings.catch_warnings():
                warnings.simplefilter("ignore", RuntimeWarning)
                try:
                    signal.disconnect()
                except (RuntimeError, TypeError):
                    pass

        def _refocus_soon(self) -> None:
            """Re-chequea el primer plano a los 40/90/180 ms.

            Windows a veces entrega el foco a medias al mostrar desde atras:
            si no lo logro, se insiste con el rodeo completo ( AttachThread,
            ALT ) hasta ~0.8 s — justo DENTRO de la ventana de reagrupacion
            REFOLLOW_WINDOW_S, para que la gracia de foco ajeno no mate
            la barra en el intento de abrirla.
            """
            from PySide6.QtCore import QTimer

            def check(escalate: bool = False) -> None:
                if not self.isVisible() or self.isActiveWindow():
                    return                 # cerrada o YA enfocada: listo
                self._force_foreground(escalate)

            QTimer.singleShot(40, check)
            QTimer.singleShot(90, check)
            QTimer.singleShot(180, check)
            QTimer.singleShot(300, check)
            QTimer.singleShot(500, check)
            # ULTIMA carta: robo de foco por restaurar (CoreWindow UWP)
            QTimer.singleShot(800, lambda: check(True))

        @Slot()
        def open_bar(self) -> None:
            self._t_open_called = time.perf_counter()
            self._focus_grace.stop()
            self._safety.stop()
            self._try_disconnect(self._fade.finished)
            self._fade.stop()
            self._slide.stop()
            # texto retenido (si expiro o se envio, se limpia)
            keep = self.retained_text()
            if not keep:
                self._input.clear()
            elif self._input.text() != keep:
                self._input.setText(keep)
            self._input.deselect()
            self._input.set_cursor_end()
            # geografia: monitor del cursor, tercio superior
            screen = (QGuiApplication.screenAt(QCursor.pos())
                      or QGuiApplication.primaryScreen())
            geom = screen.availableGeometry()
            x, y = bar_position(geom.x(), geom.y(), geom.width(),
                                geom.height(), self._bar_w, BAR_H)
            m = self._margin
            self._target = (x - m, y - m)
            if self._settings_mode:
                # re-entrando en modo ajustes: el panel nace ya abierto
                self._panel_full = self._ensure_panel().preferred_height(
                    self._bar_w)
                self._apply_panel(1.0)
            self._open_t = 1.0 if not self._anim_enabled else 0.0
            self._move_to(*self._target, self._open_t)
            self.setWindowOpacity(1.0 if not self._anim_enabled else 0.0)
            self._t_first_paint = 0.0        # el primer paint tras show()
            self.show()
            self.raise_()
            self.activateWindow()
            self._force_foreground()
            self._refocus_soon()
            self._input.setFocus(Qt.FocusReason.ShortcutFocusReason)
            self._input.start_blink()
            # a partir de AQUI cualquier clic fuera de la barra la despide
            self._shown_at = time.monotonic()
            self._install_click_guard()
            if self._anim_enabled:
                self.state = self.OPENING
                self._safety.setInterval(self._open_ms + 400)
                self._safety.start()
                self._slide.stop()
                self._slide.setEasingCurve(QEasingCurve.Type.OutQuart)
                self._slide.setDuration(self._open_ms)
                self._slide.setStartValue(0.0)
                self._slide.setEndValue(1.0)
                self._slide.start()
            else:
                self.state = self.OPEN
                if self._pending_panel:
                    self._enter_settings()
            if self.thinking and self._anim_enabled:
                self._think.start()
            self._report_latency()

        def _report_latency(self) -> None:
            """Log de latencia open->primer paint (DEBUG; sin contenido)."""
            if not self._t_open_called:
                return
            if self.isVisible() and self._t_first_paint:
                delta = (self._t_first_paint - self._t_open_called) * 1000.0
                now = time.monotonic()
                if now - self._last_report > 30.0:   # no spamear el log
                    self._last_report = now
                    log.debug("latencia open->paint: %.1f ms", delta)
                self._t_first_paint = 0.0

        def _move_to(self, gx: int, gy: int, t: float) -> None:
            """Posicion para progreso t: sube SLIDE_PX al abrir."""
            self.setGeometry(gx, gy + round((1.0 - t) * SLIDE_PX),
                             self.width(), self.height())

        def _apply_slide(self, value) -> None:
            t = max(0.0, min(1.0, float(value)))
            self._open_t = t
            if getattr(self, "_target", None):
                self._move_to(*self._target, t)
            # la opacidad llega a 1 un pelin antes que el desliz: la
            # pildora se siente solida mientras termina de asentarse
            self.setWindowOpacity(min(1.0, t * 1.15))

        def _slide_done(self) -> None:
            if self._slide.endValue() == 1.0:
                self._safety.stop()
                self.state = self.OPEN
                if self._pending_panel:
                    self._enter_settings()
            elif self.state == self.CLOSING:
                self._hide_now()

        @Slot()
        def toggle_bar(self) -> None:
            """Atajo: oculta lo abierto y activo; abre/cobra foco el resto.

            La decision se toma con el FOREGROUND REAL de Windows, no con
            el cache de Qt (isActiveWindow se desincroniza despues de un
            foco perdido: una segunda pulsacion cerraria en vez de abrir).
            """
            fg_ok = self._is_windows_foreground()
            if self.state in (self.HIDDEN, self.CLOSING) or not fg_ok:
                self.open_bar()
            else:
                self.close_without_send()

        def _is_windows_foreground(self) -> bool:
            """True solo si Windows considera esta ventana el foreground."""
            try:
                user32 = ctypes.windll.user32
                return user32.GetForegroundWindow() == int(self.winId())
            except Exception:               # pragma: no cover
                return self.isActiveWindow()

        @Slot()
        def close_without_send(self) -> None:
            """Esc / foco ajeno: esconde sin enviar, texto retenido."""
            if self.state in (self.HIDDEN, self.CLOSING):
                return
            self.stash_text(self._input.text())
            self._hide_with_animation()

        def _send(self) -> None:
            text = self._input.text().strip()
            if self._settings_mode:
                # Enter en el panel = 'listo': los cambios ya se aplicaron
                self._input.clear()
                self.mark_submitted()    # el filtro no es un borrador
                self._exit_settings(hide_after=True)
                return
            if text and text.lower().rstrip("!") in SETTINGS_COMMANDS:
                # /settings no viaja a la app: la barra abre SU panel
                self.mark_submitted()
                self._input.clear()
                self._enter_settings()
                return
            if not text:
                self.close_without_send()   # Enter vacio: solo cierra
                return
            self.mark_submitted()
            try:
                if self._on_submit:
                    self._on_submit(text)
                self.submitted.emit(text)
            except Exception:               # pragma: no cover
                log.warning("on_submit fallo", exc_info=True)
            self._input.clear()
            self._hide_with_animation()

        def _safety_net(self) -> None:
            """Termina en seco una animacion que quedo a medias."""
            if self.state == self.CLOSING:
                self._hide_now()
            elif self.state == self.OPENING:
                self._slide.stop()
                self.setWindowOpacity(1.0)
                self._open_t = 1.0
                if self._target:
                    self._move_to(*self._target, 1.0)
                self.state = self.OPEN
                self.update()

        def _hide_with_animation(self) -> None:
            self._think.stop()
            self._input.stop_blink()
            self._focus_grace.stop()
            self._slide.stop()
            if not self._anim_enabled or not self.isVisible():
                self._hide_now()
                return
            self.state = self.CLOSING
            self._safety.setInterval(self._close_ms + 250)
            self._safety.start()
            # salida SIMETRICA a la entrada: se va hacia abajo mientras
            # se desvanece (el mismo _slide al reves), facilito y sin
            # dos animaciones peleando por la opacidad.
            self._slide.stop()
            self._slide.setEasingCurve(QEasingCurve.Type.InCubic)
            self._slide.setDuration(self._close_ms)
            self._slide.setStartValue(self._open_t)
            self._slide.setEndValue(0.0)
            self._slide.start()

        def _hide_now(self) -> None:
            self._remove_click_guard()
            self._try_disconnect(self._fade.finished)
            self._think.stop()
            self._input.stop_blink()
            self._safety.stop()
            self._panel_anim.stop()
            self._panel_t = 0.0
            self._panel_full = 0
            self._layout()
            self.hide()
            self.setWindowOpacity(1.0)
            self._open_t = 1.0
            self.state = self.HIDDEN
            self.gone.emit()

        # -- foco ---------------------------------------------------------------
        def _force_foreground(self, escalate: bool = False) -> bool:
            """Rodeo del foreground-lock de Windows (ventana desde atras).

            Escalonado por fiabilidad (los launchers usan esto mismo):
            1) valor del lock leido, puesto a 0 durante la llamada y
               restaurado (SPI_SETFOREGROUNDLOCKTIMEOUT: invisible, sin
               parpadeo) — Windows permite el Set sin objecion;
            2) AttachThreadInput con la ventana activa y SetForegroundWindow;
            3) toque de ALT (metodo clasico) y reintento;
            4) (escalada, ULTIMO intento) minimizar+restaurar: la unica
              via que le gana a un UWP CoreWindow que no suelta el foco.
            """
            try:
                user32 = ctypes.windll.user32
                hwnd = int(self.winId())
                if user32.GetForegroundWindow() == hwnd:
                    return True
                import ctypes.wintypes as wt

                spi = user32.SystemParametersInfoW
                spi.argtypes = (wt.UINT, wt.UINT, ctypes.c_void_p, wt.UINT)
                spi.restype = wt.BOOL
                set_fg = user32.SetForegroundWindow
                set_fg.argtypes = (wt.HWND,)
                set_fg.restype = wt.BOOL
                got = user32.GetForegroundWindow
                SPI_GETLOCK, SPI_SETLOCK = 0x2001, 0x2002
                old = wt.UINT()
                if spi(SPI_GETLOCK, 0, ctypes.byref(old), 0):
                    spi(SPI_SETLOCK, 0, None, 0)   # lock=0: libre acceso
                try:
                    if set_fg(hwnd) and got() == hwnd:
                        log.debug("foreground adquirido (lock 0)")
                        return True
                finally:
                    if old.value:
                        spi(SPI_SETLOCK, 0, ctypes.byref(old), 0)
                # vias clasicas
                fg = got()
                tid_fg = (user32.GetWindowThreadProcessId(fg, None)
                          if fg else 0)
                tid_ours = user32.GetWindowThreadProcessId(hwnd, None)
                attached = False
                if fg and tid_fg and tid_ours and tid_fg != tid_ours:
                    attached = bool(user32.AttachThreadInput(
                        ctypes.c_ulong(tid_ours), ctypes.c_ulong(tid_fg),
                        True))
                try:
                    if set_fg(hwnd) and got() == hwnd:
                        return True
                    user32.keybd_event(0x12, 0, 0, 0)     # ALT down
                    user32.keybd_event(0x12, 0, 2, 0)     # ALT up
                    if set_fg(hwnd) and got() == hwnd:
                        return True
                    if escalate:
                        # ULTIMO recurso: un CoreWindow UWP (escritorio,
                        # centro de acciones) no suelta el foco; el
                        # minimizar+restaurar consigue el robo SIEMPRE.
                        user32.ShowWindow(hwnd, 6)        # SW_MINIMIZE
                        user32.ShowWindow(hwnd, 9)        # SW_RESTORE
                        got_fg = got() == hwnd
                        log.debug("foreground por restauracion: %s", got_fg)
                        return got_fg
                    return False
                finally:
                    if attached:
                        user32.AttachThreadInput(
                            ctypes.c_ulong(tid_ours), ctypes.c_ulong(tid_fg),
                            False)
            except Exception:               # pragma: no cover
                log.debug("force foreground fallo", exc_info=True)
                return False

        def event(self, ev) -> bool:
            etype = ev.type()
            if etype == QEvent.Type.ActivationChange:
                if (self.isVisible() and not self.isActiveWindow()
                        and self.state in (self.OPEN, self.OPENING)):
                    if (time.monotonic() - self._shown_at) < REFOLLOW_WINDOW_S:
                        # recien NACIO nuestra: el foreground lo nego Windows:
                        # insistir en tomarlo, NO esconder la barra.
                        self._refocus_soon()
                    else:
                        self._focus_grace.start()
                else:
                    self._focus_grace.stop()
            elif etype in (QEvent.Type.ScreenChangeInternal,
                           QEvent.Type.DevicePixelRatioChange):
                self._reapply_shape()
            return super().event(ev)

        def _focus_lost_now(self) -> None:
            if self.isVisible() and not self.isActiveWindow():
                self.close_without_send()

        # -- guard de "clic fuera cierra" (WH_MOUSE_LL) -------------------------
        # ActivationChange no siempre llega: clic en el escritorio, en ventanas
        # que no roban el foreground, etc. El hook de mouse (SOLO con la barra
        # a la vista) ve TODO clic dePress y decide con un chequeo barato.
        def _install_click_guard(self) -> None:
            if self._click_hook is not None or sys.platform != "win32":
                return
            try:
                import ctypes.wintypes as wt

                user32 = ctypes.windll.user32
                # firmas explícitas: HWND/HHOOK NO caben en un c_int default
                # en Windows de 64 bits (restype truncado = handle podrido).
                user32.SetWindowsHookExW.argtypes = [
                    ctypes.c_int, ctypes.WINFUNCTYPE(
                        ctypes.c_ssize_t, ctypes.c_int, wt.WPARAM,
                        wt.LPARAM), wt.HANDLE, wt.DWORD]
                user32.SetWindowsHookExW.restype = ctypes.c_void_p
                user32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
                user32.UnhookWindowsHookEx.restype = wt.BOOL
                user32.WindowFromPoint.argtypes = [_POINT]
                user32.WindowFromPoint.restype = wt.HWND
                user32.GetAncestor.argtypes = [wt.HWND, ctypes.c_uint]
                user32.GetAncestor.restype = wt.HWND
                user32.CallNextHookEx.argtypes = [
                    ctypes.c_void_p, ctypes.c_int, wt.WPARAM, wt.LPARAM]
                user32.CallNextHookEx.restype = ctypes.c_ssize_t
                # la ref al callback se guarda: un hook con callback GC-eado
                # tumba el proceso nada mas pasar por el GC. Nunca se borra.
                proc = ctypes.WINFUNCTYPE(
                    ctypes.c_ssize_t, ctypes.c_int, wt.WPARAM,
                    wt.LPARAM)(self._hook_proc)
                self._hook_ref = proc
                self._click_hook = user32.SetWindowsHookExW(
                    WH_MOUSE_LL, proc, None, 0)
                if not self._click_hook:
                    self._hook_ref = None
                    log.debug("guard de clic no instalo (cosmetico)")
            except Exception:               # pragma: no cover
                log.debug("guard de clic no disponible", exc_info=True)

        def _remove_click_guard(self) -> None:
            if self._click_hook:
                try:
                    ctypes.windll.user32.UnhookWindowsHookEx(self._click_hook)
                except Exception:           # pragma: no cover
                    log.debug("unhook del guard fallo", exc_info=True)
            self._click_hook = None
            self._hook_ref = None

        def _hook_proc(self, n_code: int, wparam: int, lparam: int) -> int:
            """Callback del hook: barato y NUNCA puede tirar la barra.

            Nada de trabajo real aqui (el hook es critico): solo leer el
            punto y encolar la decision en el event loop de Qt.
            """
            if n_code == 0 and wparam in _CLICK_DOWN and lparam:
                try:
                    ms = ctypes.cast(
                        lparam, ctypes.POINTER(_MSLLHOOKSTRUCT)).contents
                    self._click_guard_hit(ms.pt.x, ms.pt.y)
                except Exception:           # pragma: no cover
                    log.debug("guard de clic: evento ilegible", exc_info=True)
            return ctypes.windll.user32.CallNextHookEx(
                None, n_code, wparam, lparam)

        def _bar_screen_rect(self) -> QRect:
            """Rect en coordenadas de pantalla (incluye slide de la anim)."""
            window = self.window()
            return QRect(window.mapToGlobal(QPoint(0, 0)), window.size())

        def _click_guard_hit(self, x: int, y: int) -> None:
            """Un clic dePress en (x,y) de pantalla: cerrar si es ajeno.

            Dentro de la barra (o en una ventana PROPIA, como el popup del
            combo) no toca nada. El clic que abrio la barra desde la bandeja
            queda dentro de la gracia: no re-cierra en el mismo gesto.
            """
            if (self.state not in (self.OPEN, self.OPENING)
                    or not self.isVisible()):
                return
            if (time.monotonic() - self._shown_at) * 1000.0 < FOCUS_GRACE_MS:
                return
            if self._bar_screen_rect().contains(QPoint(x, y)):
                return
            try:
                user32 = ctypes.windll.user32
                hwnd = int(self.winId())
                if sys.platform == "win32":
                    hit = user32.WindowFromPoint(_POINT(x, y))
                    if hit:
                        root = (user32.GetAncestor(hit, GA_ROOTOWNER)
                                or hit)
                        if root == hwnd:
                            return          # ventana propiedad: popup del combo
            except Exception:               # pragma: no cover
                log.debug("guard de clic: WindowFromPoint fallo",
                          exc_info=True)
            QTimer.singleShot(0, self.close_without_send)

        # -- thinking -----------------------------------------------------------
        @Slot(bool)
        def set_thinking(self, on: bool) -> None:
            self.thinking = bool(on)
            if self.thinking and self.isVisible() and self._anim_enabled:
                self._think.start()
            else:
                self._think.stop()
            self.update()

        def _tick_think(self) -> None:
            self._think_phase = (self._think_phase + 0.033) % 1.0
            self.update()

        # -- entrada ------------------------------------------------------------
        def _text_changed(self) -> None:
            if self._settings_mode:
                # en modo ajustes la linea FILTRA el panel (no envia)
                if self._panel is not None:
                    self._panel.filter(self._input.text())
                self._hint.stop()
                self._set_hint_t(0.0)
                return
            # el "↵" aparece solo cuando hay texto; animado si estamos visibles
            target = 1.0 if self._input.text() else 0.0
            self._hint.stop()
            if not self.isVisible():
                self._set_hint_t(target)
                return
            self._hint.setStartValue(self._hint_t)
            self._hint.setEndValue(target)
            self._hint.start()

        def _set_hint_t(self, value) -> None:
            self._hint_t = float(value)
            self.update()

        # -- pintado --------------------------------------------------------------
        def paintEvent(self, event) -> None:
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            if self._t_first_paint == 0.0:
                self._t_first_paint = time.perf_counter()
            mode = self._effect_mode()
            card = self._bar_rect()
            t = self._open_t
            if mode == "painted" and t < 1.0:
                # escala muy leve de la tarjeta mientras abre (spec 5);
                # con margenes hay sitio para crecer sin recortarse.
                s = SCALE_FROM + (1.0 - SCALE_FROM) * t
                painter.translate(card.center())
                painter.scale(s, s)
                painter.translate(-card.center())
            self._draw_panel_card(painter, card)
            self._draw_shadow(painter, card)
            self._draw_card(painter, card, mode, t)
            self._draw_mark(painter, card)
            self._draw_hint(painter, card)
            if self.thinking:
                self._draw_thinking_line(painter, card)

        def _draw_panel_card(self, painter: QPainter, card: QRectF) -> None:
            """Tarjeta SOLIDA del panel de ajustes (debajo de la barra).

            Con acrilico, la zona del panel es mas opaca que la barra: el
            texto se lee sobre el fondo que sea. Las esquinas superiores
            quedan cuadradas porque se funden con el borde de la barra.
            """
            if self._panel_t <= 0.01:
                return
            panel = self._panel
            if panel is None or not panel.isVisible():
                return
            grow = panel.height()
            if grow <= 2:
                return
            r = float(RADIUS)
            # Superficie UNICA: la pildora se estira en una tarjeta con las
            # mismas esquinas. Si se pintara solo debajo, con radio 23 los
            # bordes curvos de la barra dejarian "orejas" cuadradas.
            path = QPainterPath()
            path.addRoundedRect(
                QRectF(card.left(), card.top(), card.width(),
                       card.height() + grow + 1.0), r, r)
            painter.setPen(Qt.PenStyle.NoPen)
            # panel casi SOLIDO (losa continua bajo la barra): texto legible
            painter.setBrush(rgba((0x0B, 0x0C, 0x10, 0xF4)))
            painter.drawPath(path)
            pen = QPen(rgba(BORDER), 1.0)
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(path)

        def _draw_shadow(self, painter: QPainter, card: QRectF) -> None:
            if self._effect_mode() != "painted":
                return
            if self._shadow is None or self._shadow.devicePixelRatio() \
                    != self.devicePixelRatioF() \
                    or self._shadow.size() != self.size() * \
                    self.devicePixelRatioF():
                self._shadow = self._render_shadow()
            if self._shadow is not None:
                painter.drawPixmap(0, 0, self._shadow)

        def _render_shadow(self):
            """Sombra suave pre-renderizada (pintada una vez, dibujada barato).

            La silueta se supersamplea 2x y Pillow aplica el desenfoque
            gaussiano sin cargar NumPy/OpenBLAS en el proceso principal."""
            dpr = self.devicePixelRatioF()
            try:
                from PIL import Image, ImageFilter
            except ImportError:                 # pragma: no cover
                return self._render_shadow_rings(dpr)
            return self._render_shadow_gauss(Image, ImageFilter, dpr)

        def _render_shadow_gauss(self, Image, ImageFilter, dpr: float):
            ss = 2.0                            # supersample del paso de dibujo
            s = max(1.0, dpr) * ss
            w = max(2, round(self.width() * s))
            h = max(2, round(self.height() * s))
            img = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
            img.fill(0)                          # todo transparente
            p = QPainter(img)
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            p.setPen(Qt.PenStyle.NoPen)
            p.scale(s, s)
            card = self._bar_rect()
            silhouette = QPainterPath()
            silhouette.addRoundedRect(card, float(RADIUS), float(RADIUS))
            p.setBrush(QColor(0, 0, 0, 88))     # pico de sombra ~35%
            p.drawPath(silhouette)
            p.end()
            alpha_image = img.convertToFormat(QImage.Format.Format_Alpha8)
            mask = Image.frombytes(
                "L", (w, h), alpha_image.constBits().tobytes(),
                "raw", "L", alpha_image.bytesPerLine(), 1)
            blurred_mask = mask.filter(ImageFilter.GaussianBlur(17))
            rgba = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            rgba.putalpha(blurred_mask)
            blurred = QImage(
                rgba.tobytes(), w, h, w * 4,
                QImage.Format.Format_ARGB32_Premultiplied).copy()
            physical = QSize(max(2, round(self.width() * dpr)),
                             max(2, round(self.height() * dpr)))
            final = blurred.scaled(physical,
                                   Qt.AspectRatioMode.IgnoreAspectRatio,
                                   Qt.TransformationMode.SmoothTransformation)
            pixmap = QPixmap.fromImage(final)
            pixmap.setDevicePixelRatio(dpr)
            return pixmap

        def _render_shadow_rings(self, dpr: float):
            """Fallback sin numpy: anillos concentricos (menos suave)."""
            pixmap = QPixmap(self.size() * dpr)
            pixmap.setDevicePixelRatio(dpr)
            pixmap.fill(Qt.GlobalColor.transparent)
            p = QPainter(pixmap)
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            p.setPen(Qt.PenStyle.NoPen)
            card = self._bar_rect()
            for i in range(10, 0, -1):          # de lo difuso a lo solido
                grow = i * 2.2
                alpha = int(2.1 * (10 - i) ** 1.35) + 3
                p.setBrush(QColor(0, 0, 0, alpha))
                path = QPainterPath()
                path.addRoundedRect(
                    card.adjusted(-grow, -grow + 1.0, grow, grow + 2.0),
                    RADIUS + grow, RADIUS + grow)
                p.drawPath(path)
            p.end()
            return pixmap

        def _draw_card(self, painter: QPainter, card: QRectF,
                       mode: str, t: float = 1.0) -> None:
            """Pildora de vidrio ahumado, premium y sobria.

            Gradiente vertical (luz desde arriba) + tinte calido radial muy
            leve + hairline que se apaga hacia abajo + brillo interior de
            1 px. Todo anti-aliased por Qt: nitido en cualquier monitor.
            Durante la apertura, un halo ambar se disuelve alrededor de la
            tarjeta (bloom de entrada, sin pelear con la opacidad).
            """
            path = QPainterPath()
            path.addRoundedRect(card, float(RADIUS), float(RADIUS))
            alpha = BASE[3]
            if mode == "acrylic":
                alpha = BASE_ACRYLIC_ALPHA  # deja ver el acrilico del DWM
            top = QColor(*BASE_TOP, alpha)
            bottom = QColor(*BASE_BOTTOM, alpha)
            grad = QLinearGradient(card.left(), card.top(),
                                   card.left(), card.bottom())
            grad.setColorAt(0.0, top)
            grad.setColorAt(0.55, QColor(0x11, 0x12, 0x17, alpha))
            grad.setColorAt(1.0, bottom)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(grad))
            painter.drawPath(path)
            # tinte calido detras de la estrella: identidad sin ruido
            warm = QRadialGradient(
                QPointF(card.x() + PAD_X + ICON_D / 2.0,
                        card.center().y()), 96.0)
            warm.setColorAt(0.0, QColor(ACCENT[0], ACCENT[1], ACCENT[2], 14))
            warm.setColorAt(1.0, QColor(ACCENT[0], ACCENT[1], ACCENT[2], 0))
            painter.setBrush(QBrush(warm))
            painter.drawPath(path)
            # brillo interior: 1 px de luz en el borde superior, recortado
            painter.save()
            painter.setClipPath(path)
            shine = QLinearGradient(card.left(), card.top(),
                                    card.left(), card.top() + 10.0)
            shine.setColorAt(0.0, QColor(255, 255, 255, 40))
            shine.setColorAt(1.0, QColor(255, 255, 255, 0))
            pen = QPen(QBrush(shine), 1.6)
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.drawLine(QPointF(card.left() + RADIUS, card.top() + 0.8),
                             QPointF(card.right() - RADIUS, card.top() + 0.8))
            painter.restore()
            # hairline gradiente: arriba se ve la luz, abajo se disuelve
            bgrad = QLinearGradient(card.left(), card.top(),
                                    card.left(), card.bottom())
            bgrad.setColorAt(0.0, QColor(255, 255, 255, BORDER_TOP_ALPHA))
            bgrad.setColorAt(1.0,
                             QColor(255, 255, 255, BORDER_BOTTOM_ALPHA))
            pen = QPen(QBrush(bgrad), 1.0)
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(path)
            if mode == "painted" and t < 0.999:
                bloom = (1.0 - t) ** 2
                halo = QPen(QColor(ACCENT[0], ACCENT[1], ACCENT[2],
                                   int(90 * bloom)), 2.4)
                halo.setCosmetic(True)
                painter.setPen(halo)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRoundedRect(
                    card.adjusted(-2.0, -2.0, 2.0, 2.0),
                    RADIUS + 2.0, RADIUS + 2.0)

        @staticmethod
        def _spark_path(cx: float, cy: float, r: float):
            """Estrella de cuatro puntas con lados concavos (marca AURA)."""
            path = QPainterPath()
            waist = r * 0.14
            path.moveTo(cx, cy - r)
            path.quadTo(cx + waist, cy - waist, cx + r, cy)
            path.quadTo(cx + waist, cy + waist, cx, cy + r)
            path.quadTo(cx - waist, cy + waist, cx - r, cy)
            path.quadTo(cx - waist, cy - waist, cx, cy - r)
            path.closeSubpath()
            return path

        def _draw_mark(self, painter: QPainter, card: QRectF) -> None:
            """Estrella de Aura: identidad real de la app, no un punto.

            Quieta y calida en reposo; al pensar gira y respira en ambar
            (un spinner con la MISMA forma de marca, sin anillos ajenos).
            """
            cx = card.x() + PAD_X + ICON_D / 2.0
            cy = card.center().y()
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setPen(Qt.PenStyle.NoPen)
            if self.thinking:
                pulse = 0.5 + 0.5 * math.sin(self._think_phase * 2 * math.pi)
                halo_r = ICON_D * (0.95 + 0.10 * pulse)
                halo = QRadialGradient(QPointF(cx, cy), halo_r)
                halo.setColorAt(0.0, QColor(ACCENT[0], ACCENT[1], ACCENT[2],
                                            int(46 + 28 * pulse)))
                halo.setColorAt(1.0, QColor(ACCENT[0], ACCENT[1], ACCENT[2], 0))
                painter.setBrush(QBrush(halo))
                painter.drawEllipse(QPointF(cx, cy), halo_r, halo_r)
                painter.translate(cx, cy)
                painter.rotate(self._think_phase * 360.0)
                r = ICON_D * (0.52 + 0.03 * pulse)
            else:
                # halo apenas visible en reposo: la pildora "respira"
                halo = QRadialGradient(QPointF(cx, cy), ICON_D * 1.25)
                halo.setColorAt(0.0, QColor(ACCENT[0], ACCENT[1], ACCENT[2], 18))
                halo.setColorAt(1.0, QColor(ACCENT[0], ACCENT[1], ACCENT[2], 0))
                painter.setBrush(QBrush(halo))
                painter.drawEllipse(QPointF(cx, cy), ICON_D * 1.25,
                                    ICON_D * 1.25)
                painter.translate(cx, cy)
                r = ICON_D * 0.52
            # degradado ambar -> cobre, la firma calida de AURA
            grad = QLinearGradient(-r, -r, r, r)
            grad.setColorAt(0.0, QColor(ACCENT[0], ACCENT[1], ACCENT[2], 255))
            grad.setColorAt(0.55, QColor(ACCENT[0], ACCENT[1], ACCENT[2], 240))
            grad.setColorAt(1.0,
                            QColor(ACCENT_DEEP[0], ACCENT_DEEP[1],
                                   ACCENT_DEEP[2], 245))
            painter.setBrush(QBrush(grad))
            painter.drawPath(self._spark_path(0.0, 0.0, r))
            # chispa central: punto de luz, no un agujero
            painter.setBrush(QColor(255, 246, 235, 210))
            painter.drawEllipse(QPointF(0.0, 0.0), max(0.9, r * 0.11),
                                max(0.9, r * 0.11))
            painter.restore()

        def _draw_hint(self, painter: QPainter, card: QRectF) -> None:
            if self._hint_t <= 0.01:
                return
            font = painter.font()
            font.setFamilies(list(FONT_STACK))
            font.setPixelSize(12)
            painter.setFont(font)
            painter.setPen(QColor(255, 255, 255, int(96 * self._hint_t)))
            painter.drawText(
                QRectF(card.right() - PAD_X - 22, card.y(), 26,
                       card.height()),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                "\u21b5")

        def _draw_thinking_line(self, painter: QPainter, card: QRectF) -> None:
            phase = (math.sin(self._think_phase * 2 * math.pi) + 1.0) / 2.0
            track_w = card.width() - 2 * RADIUS
            seg_w = max(42.0, track_w * 0.20)
            x = card.x() + RADIUS + phase * (track_w - seg_w)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(ACCENT[0], ACCENT[1], ACCENT[2], 185))
            painter.drawRoundedRect(
                QRectF(x, card.bottom() - 1.6, seg_w, 1.6), 0.8, 0.8)

    return BarWindow


# ── controlador: el hilo Qt y la API segura entre hilos ──────────────────────
class BarController:
    """Posee el hilo Qt con la UNICA QApplication del proceso.

    API thread-safe (la usan el hilo del atajo, el del cerebro, la bandeja):
    toda orden viaja encolada al hilo Qt (QMetaObject.invokeMethod); jamas
    se toca un widget desde otro hilo. Si Qt no arranca, `start()` devuelve
    False: AURA avisa por log y no abre NINGUNA ventana web como barra
    (el rescate manual queda en la bandeja: 'Abrir chat').
    """

    START_TIMEOUT_S = 45.0
    # En arranques frios (PySide6 importado de disco,pytest de otra sesion
    # pisando CPU) el hilo Qt puede tardar 12-16 s en estar listo; 12 s
    # mato la barra nativa por poco margen y AURA caia al fallback
    # WebView2 abriendo DOS barras. El wait solo ha de ser largo el dia
    # que Qt tarde de verdad; un boot normal queda listo en 2-3 s.

    def __init__(self, on_submit: Callable[[str], None],
                 bar_w: Any = None,
                 on_connection_wave_started: Callable[[float], None] | None = None,
                 on_setting: Callable[[str, Any], None] | None = None,
                 get_setting: Callable[[str], Any] | None = None,
                 on_typing: Callable[[], None] | None = None,
                 get_skill_catalog: Callable[[], dict] | None = None,
                 get_activity: Callable[[], list] | None = None) -> None:
        self._on_submit = on_submit
        self._bar_w = bar_w
        self._on_connection_wave_started = on_connection_wave_started
        self._on_setting = on_setting
        self._get_setting = get_setting
        self._on_typing = on_typing
        self._get_skill_catalog = get_skill_catalog
        self._get_activity = get_activity
        self._ready = threading.Event()
        self._failed = False
        self._thread: threading.Thread | None = None
        self._window: Any = None            # vive en el hilo Qt
        self._app: Any = None
        self._connection_wave: Any = None   # Qt-thread owned

    # -- ciclo de vida -------------------------------------------------------
    def start(self) -> bool:
        self._thread = threading.Thread(target=self._run,
                                        name="aura-bar-qt", daemon=True)
        self._thread.start()
        log.info("barra nativa: esperando hilo Qt (timeout %.0f s)",
                 self.START_TIMEOUT_S)
        if not self._ready.wait(self.START_TIMEOUT_S):
            log.error("la barra nativa no arranco a tiempo")
            return False
        return not self._failed

    def _run(self) -> None:
        try:
            from PySide6.QtWidgets import QApplication

            ensure_per_monitor_dpi()
            app = QApplication.instance() or QApplication([])
            app.setQuitOnLastWindowClosed(False)
            self._app = app
            from aura.connection_wave import (ConnectionWaveManager,
                                              WAVE_ACCENT)

            self._connection_wave = ConnectionWaveManager(
                WAVE_ACCENT, self._on_connection_wave_started, parent=app)
            anim_ms = None
            if not animations_allowed():
                anim_ms = 0                 # el usuario reduce animaciones
            BarWindow = build_bar_window(anim_ms=anim_ms)
            win = BarWindow(on_submit=self._on_submit, bar_w=self._bar_w,
                            on_setting=self._on_setting,
                            get_setting=self._get_setting,
                            get_skill_catalog=self._get_skill_catalog,
                            get_activity=self._get_activity)
            self._window = win
            # Event-driven typing signal for the proactive gate; the text is
            # never read or logged, only the fact that the user is typing.
            if self._on_typing is not None:
                try:
                    win._input.textEdited.connect(
                        lambda *_: self._on_typing())
                except Exception:            # pragma: no cover - Qt quirk
                    log.debug("typing signal hook failed", exc_info=True)
            self._ready.set()
            autoshow = os.environ.get("AURA_QBAR_AUTOSHOW", "")
            if autoshow:                    # ganancia solo de mediciones
                self._schedule_autoshow(autoshow)
            app.exec()
        except Exception:                    # pragma: no cover
            self._failed = True
            self._ready.set()
            log.exception("hilo Qt de la barra murio")

    def _schedule_autoshow(self, spec: str) -> None:
        """AURA_QBAR_AUTOSHOW='1500 show;4000 hide;4500 type' (mediciones)."""
        from PySide6.QtCore import QTimer

        for part in spec.split(";"):
            part = part.strip()
            if not part:
                continue
            try:
                when, action = part.split()
                delay, action = int(when), action.strip().lower()
            except ValueError:
                continue
            if action == "show":
                QTimer.singleShot(delay, self._window.open_bar)
            elif action == "hide":
                QTimer.singleShot(delay, self._window.close_without_send)
            elif action == "type":           # escribe texto de prueba
                QTimer.singleShot(
                    delay, lambda: self._window._input.setText(
                        "prueba de la barra nativa"))

    def stop(self) -> None:
        if self._connection_wave is not None:
            self._connection_wave.cancel()
        if self._app is not None:
            try:
                from PySide6.QtCore import QMetaObject, Qt

                QMetaObject.invokeMethod(
                    self._app, "quit",
                    Qt.ConnectionType.QueuedConnection)
            except Exception:                # pragma: no cover
                log.debug("quit encolado fallo", exc_info=True)
        if self._thread is not None:
            self._thread.join(timeout=4)

    @property
    def ready(self) -> bool:
        return self._ready.is_set() and not self._failed

    # -- ordenes (encoladas al hilo Qt) ---------------------------------------
    def _invoke(self, method: str, *args) -> None:
        win = self._window
        if win is None or self._failed:
            return
        try:
            from PySide6.QtCore import QMetaObject, Qt

            if args:
                QMetaObject.invokeMethod(
                    win, method, Qt.ConnectionType.QueuedConnection,
                    *args)
            else:
                QMetaObject.invokeMethod(
                    win, method, Qt.ConnectionType.QueuedConnection)
        except Exception:                    # pragma: no cover
            log.debug("invoke %s fallo", method, exc_info=True)

    def show_bar(self) -> None:
        self._invoke("open_bar")

    def show_settings_panel(self) -> None:
        """/settings: abre la barra en modo AJUSTES (panel nativo)."""
        self._invoke("open_settings")

    def hide_bar(self) -> None:
        self._invoke("close_without_send")

    def toggle(self) -> None:
        self._invoke("toggle_bar")

    def play_connection_wave(self, settings: dict[str, Any]) -> None:
        manager = self._connection_wave
        if manager is not None:
            manager.request(settings)

    def set_thinking(self, on: bool) -> None:
        try:
            from PySide6.QtCore import Q_ARG

            self._invoke("set_thinking", Q_ARG(bool, bool(on)))
        except Exception:                    # pragma: no cover
            pass
