"""Automatizacion de la interfaz del cliente de Spotify (UI Automation).

Solo se usa como ULTIMO recurso, cuando la URI abrio la playlist pero la
musica no arranco, y solo si el usuario la activo en Ajustes
(spotify_ui_automation). Reglas:

- solo se mira la ventana de Spotify (nunca otra);
- se busca un control REAL con nombre "Play <playlist>" (el boton verde
  de la pagina). Los botones de cancion sueltan se llaman
  "Play <cancion> by <artista>" y se descartan;
- si el control no esta expuesto, se REPORTA (no se hace click a ciegas
  en coordenadas);
- nunca se leen teclas ni se captura lo que teclea el usuario.

pywinauto es una dependencia opcional: sin el, este modulo dice que no
puede y el flujo sigue por los otros pasos.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import logging
import time

log = logging.getLogger("aura.spotify_uia")

user32 = ctypes.windll.user32

# Rectangulo del boton: en el cliente real mide ~48x48 px.
MIN_BUTTON_SIZE = 24


def _children(hwnd: int) -> list[int]:
    """HWNDs hijos de la ventana (en Chromium el arbol vive en el
    renderer: Chrome_RenderWidgetHostHWND)."""
    out: list[int] = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def _cb(child, _lparam):
        out.append(int(child))
        return True

    try:
        user32.EnumChildWindows(hwnd, _cb, 0)
    except Exception:
        log.debug("no se pudieron enumerar las ventanas hijas",
                  exc_info=True)
    return out


def _is_play_button(name: str, wanted: str) -> bool:
    """True si el nombre corresponde al boton de play de la playlist."""
    low = (name or "").strip().lower()
    if not low.startswith("play"):
        return False
    if " by " in low:                 # boton de una cancion suelta
        return False
    if wanted:
        return low.startswith("play " + wanted.strip().lower())
    return True


def _find_buttons(hwnd: int):
    """Botones del cliente de Spotify (arbol de accesibilidad)."""
    try:
        from pywinauto import Desktop
    except ImportError:
        return []
    try:
        desktop = Desktop(backend="uia")
    except Exception:
        return []
    found = []
    for child in _children(hwnd):
        try:
            elements = desktop.window(handle=child).descendants()
        except Exception:
            continue
        for element in elements:
            try:
                if element.element_info.control_type != "Button":
                    continue
                name = (element.element_info.name
                        or element.window_text() or "")
            except Exception:
                continue
            found.append((element, name))
        if found:
            break
    return found


def click_liked_songs(timeout: float = 8.0) -> bool:
    """Abre el 'Me gusta' (Liked Songs) del cliente y le da play.

    El cliente lo expone en la barra lateral como 'Liked Songs ...' y en
    la pagina como 'Play Liked Songs'. Devuelve True si se pudo.
    """
    from aura import spotaut

    deadline = time.time() + timeout
    while time.time() < deadline:
        hwnd = spotaut.find_spotify_hwnd()
        if hwnd:
            try:
                spotaut.activate(hwnd)
            except Exception:
                log.debug("no se pudo activar la ventana", exc_info=True)
            buttons = _find_buttons(hwnd)
            # 1) el boton de la pagina ('Play Liked Songs')
            for element, name in buttons:
                low = (name or "").strip().lower()
                if low.startswith("play liked songs") or \
                        low.startswith("play me gusta"):
                    try:
                        element.invoke()
                        log.info("UI Automation: 'Play Liked Songs' invocado")
                        return True
                    except Exception:
                        log.info("UI Automation: invoke fallo en Liked Songs",
                                 exc_info=True)
            # 2) el item de la barra lateral ('Liked Songs ...')
            for element, name in buttons:
                low = (name or "").strip().lower()
                if low.startswith("liked songs"):
                    try:
                        element.invoke()
                        log.info("UI Automation: 'Liked Songs' abierto")
                        time.sleep(2.0)
                        return click_liked_songs(timeout=4.0)
                    except Exception:
                        log.info("UI Automation: no se pudo abrir Liked Songs",
                                 exc_info=True)
        time.sleep(0.8)
    return False


def find_play_button(display_name: str = "", timeout: float = 6.0,
                     poll: float = 0.6):
    """Devuelve (boton, nombre) del boton de play, o (None, "") si no.

    Reintenta hasta 'timeout' porque el arbol de accesibilidad del
    cliente tarda en poblarse tras abrir una playlist.
    """
    try:
        from pywinauto import Desktop
    except ImportError:
        return None, ""
    from aura import spotaut

    deadline = time.time() + timeout
    want = (display_name or "").strip()
    while time.time() < deadline:
        hwnd = spotaut.find_spotify_hwnd()
        if hwnd:
            try:
                spotaut.activate(hwnd)
            except Exception:
                log.debug("no se pudo activar la ventana", exc_info=True)
            try:
                desktop = Desktop(backend="uia")
            except Exception:
                return None, ""
            for child in _children(hwnd):
                try:
                    elements = desktop.window(handle=child).descendants()
                except Exception:
                    continue
                for element in elements:
                    try:
                        if element.element_info.control_type != "Button":
                            continue
                        name = (element.element_info.name
                                or element.window_text() or "")
                    except Exception:
                        continue
                    if not _is_play_button(name, want):
                        continue
                    try:
                        rect = element.rectangle()
                        if (rect.right - rect.left) < MIN_BUTTON_SIZE:
                            continue
                    except Exception:
                        pass
                    return element, name
        time.sleep(poll)
    return None, ""


def click_play_button(display_name: str = "", timeout: float = 6.0) -> bool:
    """Busca el boton 'Play <playlist>' y lo pulsa. True si lo pulso."""
    element, name = find_play_button(display_name, timeout=timeout)
    if element is None:
        log.info("UI Automation: no se encontro el boton de play")
        return False
    try:
        element.invoke()
        log.info("UI Automation: boton '%s' invocado", name)
        return True
    except Exception:
        log.info("UI Automation: invoke fallo, uso click_input", exc_info=True)
    try:
        element.click_input()
        return True
    except Exception:
        log.warning("UI Automation: no se pudo pulsar el boton",
                    exc_info=True)
        return False


def available() -> bool:
    """True si pywinauto esta instalado (dependencia opcional)."""
    try:
        import pywinauto  # noqa: F401
        return True
    except ImportError:
        return False


def describe() -> dict:
    """Resumen para el diagnostico (sin tocar nada)."""
    info = {"pywinauto": available()}
    from aura import spotaut
    hwnd = spotaut.find_spotify_hwnd()
    info["spotify_window"] = bool(hwnd)
    if not hwnd:
        return info
    try:
        from pywinauto import Desktop
        desktop = Desktop(backend="uia")
        found = []
        for child in _children(hwnd):
            try:
                elements = desktop.window(handle=child).descendants()
            except Exception:
                continue
            for element in elements:
                try:
                    if element.element_info.control_type != "Button":
                        continue
                    name = (element.element_info.name
                            or element.window_text() or "")
                except Exception:
                    continue
                low = name.lower()
                if low.startswith("play") and " by " not in low:
                    found.append(name)
            if found:
                break
        info["play_buttons"] = found[:8]
        info["play_buttons_count"] = len(found)
    except Exception:
        log.debug("descripcion UIA fallo", exc_info=True)
    return info
