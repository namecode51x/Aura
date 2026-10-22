"""Poner una playlist de Spotify SONANDO (cuenta FREE, sin Premium).

La cadena, en orden, parando en el primer exito VERIFICADO:

a) abrir la URI de la playlist en el cliente de escritorio (launcher
   allowlisted + os.startfile con la URI). En esta maquina esto SI abre la
   playlist (incluso las privadas) pero NO arranca la musica.
b) sesion multimedia de Windows (SMTC): try_play_async. Solo se usa si
   NO hay contexto sonando antes (si hay, Play solo reanuda lo viejo).
c) automatizacion de la interfaz (UI Automation, pywinauto): buscar el
   boton "Play <playlist>" de la pagina y pulsarlo. Es el paso que
   funciona en el cliente real de esta maquina. Va apagado por defecto
   y se activa en Ajustes (spotify_ui_automation).

Verificacion: antes de empezar se anota la sesion multimedia; despues se
sondea cada 0.5 s hasta 8 s. Solo hay exito si el estado es PLAYING y la
pista cambio (o antes no sonaba nada). NUNCA se dice "suena" sin eso.
"""

from __future__ import annotations

import logging
import os
import time

log = logging.getLogger("aura.spotify")

POLL_SECONDS = 0.5
VERIFY_TIMEOUT = 8.0
OPEN_WAIT = 3.0
# Espera maxima tras abrir la URI (antes de pasar al siguiente paso).
URI_VERIFY_TIMEOUT = 3.0


class PlaybackResult:
    """Como termino el intento de poner la playlist."""

    def __init__(self, ok: bool, step: str, message: str = "",
                 status: dict | None = None, changed: bool = False):
        self.ok = ok
        self.step = step          # 'uri' | 'smtc' | 'uia' | 'timeout'...
        self.message = message    # texto honesto para hablar
        self.status = status      # {'title','artist','playing'}
        self.changed = changed

    def __repr__(self) -> str:  # pragma: no cover - ayuda en logs
        return (f"PlaybackResult(ok={self.ok}, step={self.step!r}, "
                f"changed={self.changed}, status={self.status!r})")


def playlist_uri(playlist_id: str, variant: str = "simple") -> str:
    """URI de la playlist segun la variante configurada.

    Variantes (TODAS no oficiales y sujetas a cambio):
      simple  -> spotify:playlist:ID
      play    -> spotify:playlist:ID:play
      user    -> spotify:user:NAME:playlist:ID
    """
    playlist_id = (playlist_id or "").strip()
    if variant == "play":
        return f"spotify:playlist:{playlist_id}:play"
    if variant == "user":
        return f"spotify:user:NAME:playlist:{playlist_id}"
    return f"spotify:playlist:{playlist_id}"


def open_playlist(playlist_id: str, variant: str = "simple") -> bool:
    """Abre la playlist en el cliente de escritorio (os.startfile)."""
    uri = playlist_uri(playlist_id, variant)
    try:
        os.startfile(uri)
        return True
    except OSError:
        log.warning("no se pudo abrir la URI de Spotify", exc_info=True)
        return False


def current_status(mediasess) -> dict | None:
    """Estado actual de la sesion multimedia (o None)."""
    try:
        return mediasess.snapshot()
    except Exception:
        return None


def wait_for_change(mediasess, before: dict | None,
                    timeout: float | None = None) -> PlaybackResult:
    """Sondea hasta que suene algo NUEVO (o se agote el tiempo)."""
    if timeout is None:
        timeout = VERIFY_TIMEOUT
    deadline = time.time() + timeout
    last: dict | None = None
    while time.time() < deadline:
        status = current_status(mediasess)
        if status:
            last = status
            if status.get("playing"):
                before_title = (before or {}).get("title")
                if not before_title or status.get("title") != before_title:
                    return PlaybackResult(True, "verify", status=status,
                                          changed=True)
        time.sleep(POLL_SECONDS)
    if last and last.get("playing"):
        # sonaba ALGO, pero no cambio: no es lo pedido
        return PlaybackResult(False, "same-track", status=last, changed=False)
    return PlaybackResult(False, "timeout", status=last, changed=False)


def play_playlist(playlist_id: str, display_name: str = "",
                  mediasess=None, spotify_name: str = "",
                  ui_automation: bool = False,
                  variant: str = "simple",
                  launch: bool = False) -> PlaybackResult:
    """Pone la playlist sonando y lo VERIFICA.

    ui_automation: habilita el paso (c). Apagado por defecto.
    launch: arranca Spotify primero si no esta corriendo.
    """
    if mediasess is None:
        from aura import mediasess as _mediasess
        mediasess = _mediasess

    before = current_status(mediasess)
    if launch:
        from aura import spotaut
        if not spotaut.find_spotify_hwnd():
            try:
                os.startfile("spotify:")
            except OSError:
                log.warning("no se pudo lanzar Spotify", exc_info=True)
            time.sleep(6.0)

    # (a) abrir la playlist
    if not open_playlist(playlist_id, variant):
        return PlaybackResult(False, "uri", "no se pudo abrir la playlist")
    time.sleep(OPEN_WAIT)

    result = wait_for_change(mediasess, before, timeout=URI_VERIFY_TIMEOUT)
    if result.ok:
        return result

    # (b) sesion multimedia: Play (no toggle). Solo si no habia contexto
    # sonando: con una pista vieja, Play solo la reanuda.
    if not (before and before.get("playing")) and not (before or {}).get("title"):
        try:
            if mediasess.play():
                result = wait_for_change(mediasess, before)
                if result.ok:
                    return result
        except Exception:
            log.warning("SMTC play fallo", exc_info=True)

    # (c) automatizacion de la interfaz: el boton "Play <playlist>"
    if ui_automation:
        from aura import spotify_uia
        clicked = spotify_uia.click_play_button(display_name)
        if clicked:
            result = wait_for_change(mediasess, before)
            if result.ok:
                result.step = "uia"
                return result
            return result
        return PlaybackResult(
            False, "uia",
            "no encontre el boton de play en la ventana de Spotify",
            status=result.status)

    return PlaybackResult(
        False, "timeout",
        "la playlist se abrio pero no empezo a sonar",
        status=result.status)
