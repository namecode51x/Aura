"""Que esta sonando AHORA en Windows (WinRT media transport).

Lee la sesion multimedia del sistema (la misma que usa la UI de
volumen): app, titulo, artista y si esta PLAYING. Es como el usuario
mirando la mini-window de audio de Windows — sin permission dialogs.

Tambien manda comandos a ESA sesion (play/pausa/siguiente/anterior) con
los metodos propios de WinRT (try_play_async, try_pause_async...): nunca
el toggle a ciegas, porque un toggle podria PAUSAR la musica que ya
esta sonando en vez de arrancarla.

Si winsdk no esta instalado o Windows no entrega sesiones devuelve
None: app.py interpreta None como "no puedo confirmar".
"""
import asyncio

try:      # pragma: no cover — pip install winsdk
    from winsdk.windows.media.control import (
        GlobalSystemMediaTransportControlsSessionManager as _Manager)
except ImportError:
    _Manager = None

_PLAYING = "PLAYING"
_TIMEOUT = 3.0


def _spotify_session():
    """La sesion multimedia de Spotify (o None)."""
    if _Manager is None:
        return None

    async def _grab():
        manager = await _Manager.request_async()
        for session in manager.get_sessions():
            source = (session.source_app_user_model_id or "").lower()
            if "spotify" in source:
                return session
        return None

    try:
        return asyncio.run(asyncio.wait_for(_grab(), _TIMEOUT))
    except Exception:
        return None


def snapshot(timeout: float = 3.0) -> dict | None:
    """Dict {'title','artist','playing'} de la sesion de Spotify, o None.

    {'title': 'Blinding Lights', 'artist': 'The Weeknd', 'playing': True}
    None = no hay libreria / no hay sesion de Spotify / fallo WinRT.
    """
    if _Manager is None:
        return None

    async def _grab() -> dict | None:
        manager = await _Manager.request_async()
        for session in manager.get_sessions():
            source = (session.source_app_user_model_id or "").lower()
            if "spotify" not in source:
                continue
            try:
                info = await session.try_get_media_properties_async()
            except Exception:
                continue
            status = session.get_playback_info().playback_status
            return {"title": info.title or "",
                    "artist": info.artist or "",
                    "playing": getattr(status, "name", "") == _PLAYING}
        return None

    try:
        return asyncio.run(asyncio.wait_for(_grab(), timeout))
    except Exception:
        return None


def _command(method: str, timeout: float = 3.0) -> bool:
    """Ejecuta un comando de la sesion de Spotify (play/pausa/next/prev).

    True si el comando se mando; False si no hay sesion o falla.
    """
    if _Manager is None:
        return False

    async def _run() -> bool:
        manager = await _Manager.request_async()
        for session in manager.get_sessions():
            source = (session.source_app_user_model_id or "").lower()
            if "spotify" not in source:
                continue
            action = getattr(session, method, None)
            if action is None:
                return False
            await action()
            return True
        return False

    try:
        return asyncio.run(asyncio.wait_for(_run(), timeout))
    except Exception:
        return False


def play() -> bool:
    """Arranca la reproduccion de la sesion de Spotify (no es un toggle)."""
    return _command("try_play_async")


def pause() -> bool:
    """Pausa la sesion de Spotify (no es un toggle)."""
    return _command("try_pause_async")


def next_track() -> bool:
    """Salta a la siguiente cancion de la sesion de Spotify."""
    return _command("try_skip_next_async")


def previous_track() -> bool:
    """Vuelve a la cancion anterior de la sesion de Spotify."""
    return _command("try_skip_previous_async")
