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
from concurrent.futures import TimeoutError as FutureTimeoutError
from datetime import timedelta
import math
import threading

_MANAGER_UNLOADED = object()
_Manager = _MANAGER_UNLOADED
_manager_lock = threading.Lock()
_PLAYING = "PLAYING"
_TIMEOUT = 3.0
_background_loop: asyncio.AbstractEventLoop | None = None
_background_loop_lock = threading.Lock()
_pending_current_snapshots: dict[asyncio.AbstractEventLoop, asyncio.Task] = {}
_pending_spotify_snapshots: dict[asyncio.AbstractEventLoop, asyncio.Task] = {}


def _get_manager():
    """Load WinRT only when a media command or snapshot is requested."""
    global _Manager
    if _Manager is _MANAGER_UNLOADED:
        with _manager_lock:
            if _Manager is _MANAGER_UNLOADED:
                try:      # pragma: no cover — pip install winsdk
                    from winsdk.windows.media.control import (
                        GlobalSystemMediaTransportControlsSessionManager)
                except ImportError:
                    _Manager = None
                else:
                    _Manager = GlobalSystemMediaTransportControlsSessionManager
    return _Manager


def _get_background_loop() -> asyncio.AbstractEventLoop | None:
    global _background_loop
    with _background_loop_lock:
        if _background_loop is not None and _background_loop.is_running():
            return _background_loop

        ready = threading.Event()

        def run_loop() -> None:
            global _background_loop
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            _background_loop = loop
            ready.set()
            loop.run_forever()

        threading.Thread(
            target=run_loop,
            name="aura-media-winrt",
            daemon=True,
        ).start()
        if not ready.wait(5):
            return None
        return _background_loop


def _run_sync(awaitable, timeout: float, fallback):
    loop = _get_background_loop()
    if loop is None:
        return fallback
    future = asyncio.run_coroutine_threadsafe(awaitable, loop)
    try:
        return future.result(timeout)
    except FutureTimeoutError:
        return fallback
    except Exception:
        return fallback


async def _await_without_cancelling(awaitable, timeout: float):
    task = asyncio.create_task(awaitable)
    done, _ = await asyncio.wait({task}, timeout=timeout)
    if not done:
        def consume_late_error(completed: asyncio.Task) -> None:
            if not completed.cancelled():
                completed.exception()

        task.add_done_callback(consume_late_error)
        raise asyncio.TimeoutError
    return task.result()


async def _shared_snapshot(
    pending: dict[asyncio.AbstractEventLoop, asyncio.Task],
    operation,
    timeout: float,
):
    loop = asyncio.get_running_loop()
    task = pending.get(loop)
    if task is None or task.done():
        task = loop.create_task(operation())
        pending[loop] = task

        def cleanup(completed: asyncio.Task) -> None:
            if pending.get(loop) is completed:
                pending.pop(loop, None)
            if not completed.cancelled():
                completed.exception()

        task.add_done_callback(cleanup)

    done, _ = await asyncio.wait({task}, timeout=timeout)
    return task.result() if done else None


def _playback_name(session) -> str:
    try:
        return getattr(
            session.get_playback_info().playback_status, "name", "")
    except Exception:
        return ""


def _sessions(manager) -> list:
    sessions = list(manager.get_sessions())
    current_getter = getattr(manager, "get_current_session", None)
    try:
        current = current_getter() if current_getter else None
    except Exception:
        current = None
    ordered = []
    if current is not None and _playback_name(current) == _PLAYING:
        ordered.append(current)
    ordered.extend(session for session in sessions
                   if _playback_name(session) == _PLAYING
                   and all(session is not item for item in ordered))
    if current is not None and all(current is not item for item in ordered):
        ordered.append(current)
    ordered.extend(session for session in sessions
                   if all(session is not item for item in ordered))
    return ordered


def _app_name(source: str) -> str:
    source = source or ""
    normalized = source.lower()
    known = (
        ("spotify", "Spotify"),
        ("microsoftedge", "Microsoft Edge"),
        ("msedge", "Microsoft Edge"),
        ("chrome", "Google Chrome"),
        ("firefox", "Firefox"),
        ("vlc", "VLC"),
        ("foobar", "foobar2000"),
        ("iTunes", "iTunes"),
    )
    for token, name in known:
        if token.lower() in normalized:
            return name
    if "!" in source:
        source = source.split("!", 1)[0]
    if "_" in source:
        source = source.split("_", 1)[0]
    return source.rsplit("\\", 1)[-1].rsplit("/", 1)[-1][:80] or "Reproductor"


def _seconds(value) -> float | None:
    if value is None:
        return None
    try:
        result = value.total_seconds() if isinstance(value, timedelta) else float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return max(0.0, result) if math.isfinite(result) else None


async def snapshot_current_async(timeout: float = _TIMEOUT) -> dict | None:
    """Obtiene metadatos de la sesión multimedia activa de Windows."""
    manager_type = _get_manager()
    if manager_type is None:
        return None

    async def _grab() -> dict | None:
        manager = await manager_type.request_async()
        for session in _sessions(manager):
            try:
                info = await session.try_get_media_properties_async()
            except Exception:
                continue
            title = str(info.title or "").strip()[:300]
            artist = str(info.artist or "").strip()[:300]
            if not title and not artist:
                continue
            source = str(session.source_app_user_model_id or "")[:200]
            try:
                timeline = session.get_timeline_properties()
            except Exception:
                timeline = None
            return {
                "title": title or "Reproducción multimedia",
                "artist": artist,
                "appName": _app_name(source),
                "sourceAppUserModelId": source,
                "playing": _playback_name(session) == _PLAYING,
                "positionSeconds": _seconds(getattr(timeline, "position", None)),
                "durationSeconds": _seconds(getattr(timeline, "end_time", None)),
            }
        return None

    try:
        return await _shared_snapshot(_pending_current_snapshots, _grab, timeout)
    except Exception:
        return None


def snapshot_current(timeout: float = _TIMEOUT) -> dict | None:
    """Synchronous bounded view of the current SMTC session, if available."""
    timeout = max(0.1, float(timeout))
    if _get_manager() is None:
        return None
    return _run_sync(snapshot_current_async(timeout), timeout + 0.1, None)


async def control_current_async(action: str, timeout: float = _TIMEOUT) -> bool:
    """Controla solo la sesión multimedia actual con métodos nativos WinRT."""
    manager_type = _get_manager()
    methods = {
        "play": "try_play_async",
        "pause": "try_pause_async",
        "next": "try_skip_next_async",
        "previous": "try_skip_previous_async",
    }
    if manager_type is None or action not in {*methods, "toggle"}:
        return False

    async def _run() -> bool:
        manager = await manager_type.request_async()
        for session in _sessions(manager):
            method = methods.get(action)
            if action == "toggle":
                method = ("try_pause_async" if _playback_name(session) == _PLAYING
                          else "try_play_async")
            command = getattr(session, method or "", None)
            if command is None:
                continue
            result = await command()
            return result is not False
        return False

    try:
        return await _await_without_cancelling(_run(), timeout)
    except Exception:
        return False


def _spotify_session():
    """La sesion multimedia de Spotify (o None)."""
    manager_type = _get_manager()
    if manager_type is None:
        return None

    async def _grab():
        manager = await manager_type.request_async()
        for session in manager.get_sessions():
            source = (session.source_app_user_model_id or "").lower()
            if "spotify" in source:
                return session
        return None

    return _run_sync(_grab(), _TIMEOUT, None)


def snapshot(timeout: float = 3.0) -> dict | None:
    """Dict {'title','artist','playing'} de la sesion de Spotify, o None.

    {'title': 'Blinding Lights', 'artist': 'The Weeknd', 'playing': True}
    None = no hay libreria / no hay sesion de Spotify / fallo WinRT.
    """
    manager_type = _get_manager()
    if manager_type is None:
        return None

    async def _grab() -> dict | None:
        manager = await manager_type.request_async()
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

    return _run_sync(
        _shared_snapshot(_pending_spotify_snapshots, _grab, timeout),
        timeout,
        None,
    )


def _command(method: str, timeout: float = 3.0) -> bool:
    """Ejecuta un comando de la sesion de Spotify (play/pausa/next/prev).

    True si el comando se mando; False si no hay sesion o falla.
    """
    manager_type = _get_manager()
    if manager_type is None:
        return False

    async def _run() -> bool:
        manager = await manager_type.request_async()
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

    return _run_sync(_run(), timeout, False)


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
