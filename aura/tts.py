"""Windows SAPI text-to-speech worker (phase 3).

Design constraints carried over from phase 1 (spec §1/§2/§13):
    - Lazy: pyttsx3/comtypes import and engine construction happen inside a
      dedicated daemon thread on the FIRST spoken phrase, never at startup
      (idle RAM/CPU stay at phase-1 budget when voice is unused).
    - Event-driven: speech requests go through one queue; no polling.
    - Mute persists to settings (`voice_muted_user`) and drops queued text.
    - Stop support (`stop()`) cancels the current utterance and drains.
    - Spanish-first voice discovery (es-*), honest fallback to the system
      default voice with a logged warning.

The engine is abstracted behind a tiny duck-type so tests never touch SAPI.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from typing import Any, Callable, Optional

from aura.kokoro_engine import KokoroEngine, KokoroUnavailable
from aura.tts_provider import SpeechContinuationError

log = logging.getLogger("aura.tts")

DEFAULT_RATE = 175
DEFAULT_IDLE_RELEASE_S = 600.0   # 10 min: evita recargar Kokoro (~5 s) a cada rato
MERGE_WINDOW_S = 0.35            # ventana para agrupar frases del streaming
MERGE_RECENT_S = 2.0             # la ventana aplica si say() recibio texto hace < 2 s
ENGINE_NAMES = {                 # nombre humano del motor para avisos honestos
    "edge": "la voz neuronal (Edge)",
    "kokoro": "Kokoro",
    "sapi": "la voz de Windows",
}


def _unpack(item: Any) -> tuple[str, float | None, str]:
    """Queue items are (text, volume|None, priority); old tests put strings."""
    if isinstance(item, tuple):
        if len(item) >= 3:
            return str(item[0]), item[1], str(item[2])
        return str(item[0]), item[1], "normal"
    return str(item), None, "normal"


def engine_key(settings) -> str:
    """Clave del motor seleccionado ('edge' | 'kokoro' | 'sapi' | ...)."""
    return str(settings.get("tts_engine") or "edge").strip().lower()


def _unavailable_copy(settings, exc: Exception) -> str:
    """Aviso honesto: el motor que falló, no 'Kokoro' siempre."""
    name = ENGINE_NAMES.get(engine_key(settings), engine_key(settings))
    return f"{name}: no disponible ahora ({exc})"


class Voice:
    """Plain struct mirroring a SAPI voice entry (also used by tests)."""

    def __init__(self, voice_id: str, name: str, languages: list[str]) -> None:
        self.id = voice_id
        self.name = name
        self.languages = languages


def find_spanish(voices) -> Optional[object]:
    """Pick the first es-* voice; speak-ready None means 'no Spanish voice'.

    Preference order: explicit language tags listed on the voice, then the
    registry id/name (Helena ships as ..._ES-ES_HELENA_...).
    """
    for voice in voices or []:
        for lang in (getattr(voice, "languages", None) or []):
            if str(lang).lower().startswith("es"):
                return voice
    for voice in voices or []:
        text = f"{getattr(voice, 'id', '')} {getattr(voice, 'name', '')}".lower()
        if "es-es" in text or "spanish" in text:
            return voice
    return None


class SpeechWorker:
    """Speak queue + engine lifecycle owned by one daemon thread.

    Idle release: after `idle_release_seconds` with an empty queue, the SAPI
    engine is disposed (RAM drops back to the no-voice footprint, measured
    ~37.5 MB) and is rebuilt hot in ~0.6 s on the next phrase. Keeps the
    ultra-light idle promise even when voice is used regularly.
    """

    def __init__(self, settings: Any,
                 engine_factory: Optional[Callable[[], Any]] = None,
                 on_status: Optional[Callable[[bool], None]] = None,
                 idle_release_seconds: Optional[float] = None,
                 on_fallback: Optional[Callable[[str], None]] = None,
                 on_playback: Optional[Callable[[bool], None]] = None) -> None:
        self.settings = settings
        self._engine_factory = engine_factory or self._default_engine
        self.on_status = on_status or (lambda speaking: None)
        self.on_fallback = on_fallback or (lambda message: None)
        self.on_playback = on_playback or (lambda speaking: None)
        self._playback_active = False
        self.idle_release_seconds = float(
            idle_release_seconds
            if idle_release_seconds is not None
            else (settings.get("tts_idle_release_seconds")
                  or DEFAULT_IDLE_RELEASE_S))
        self._queue: "queue.Queue[Optional[str]]" = queue.Queue()
        self._thread: Optional[threading.Thread] = None
        self._engine: Any = None
        self._last_fallback_at = 0.0   # para el cooldown del aviso de cambio a SAPI
        self._last_feed = 0.0          # ultima vez que say() recibio texto
        self._thread_ready = threading.Event()
        self._WARM = object()         # sentinel: build the engine, say nothing
        self._RELEASE = object()      # release loaded models on DESCANSO
        self._pending_priority = "normal"
        self._current_priority: str | None = None
        self._drop_lock = threading.Lock()

    # -- public ----------------------------------------------------------------
    def warm(self) -> None:
        """Pide al hilo de voz que construya el motor YA (en segundo plano).

        Motivo: Kokoro (y en menor medida edge/SAPI) tarda varios segundos en
        cargar; haciéndolo al arrancar, la primera frase sale al instante. El
        motor queda vivo en el hilo de voz y se libera con el mismo esquema de
        reposo que el resto, así que el coste es solo RAM mientras no se use.
        """
        self._ensure_thread()
        self._queue.put(self._WARM)

    def say(self, text: str, volume: float | None = None,
            priority: str = "normal") -> None:
        """Enqueue text for speech; no-op when muted or empty.

        `volume` (0..1) scales this utterance only, for engines that support
        it (edge/SAPI today; Kokoro keeps its own setting). Kept out of the
        settings file so proactive lines never mutate the user's TTS volume.

        `priority="low"` marks live narration: it can be dropped from the
        queue (and cut if already speaking) when the user barges in, without
        touching a normal answer or a proactive message.
        """
        if self.muted or not (text or "").strip():
            return
        self._ensure_thread()
        value = text.strip()
        level = "low" if str(priority).lower() == "low" else "normal"
        cleaned_volume = (None if volume is None
                          else max(0.0, min(1.0, float(volume))))
        self._queue.put((value, cleaned_volume, level))
        self._last_feed = time.monotonic()   # el streaming sigue vivo
        self.on_status(True)

    def drop_low_priority(self) -> int:
        """Drop queued narration and cut it if it is the current utterance.

        Normal answers and proactive messages stay untouched. This is the
        barge-in path: the user typed/spoke a new command, so old narration
        must not keep talking over the new request.
        """
        with self._drop_lock:
            kept: list = []
            dropped = 0
            while True:
                try:
                    item = self._queue.get_nowait()
                except queue.Empty:
                    break
                _text, _volume, level = _unpack(item)
                if level == "low":
                    dropped += 1
                else:
                    kept.append(item)
                self._queue.task_done()
            for item in kept:
                self._queue.put(item)
            if self._current_priority == "low":
                engine = self._engine
                if engine is not None:
                    try:
                        engine.stop()
                    except Exception:      # pragma: no cover - engine quirk
                        log.debug("tts low-priority stop failed", exc_info=True)
            return dropped

    @property
    def muted(self) -> bool:
        return bool(self.settings.get("voice_muted_user"))

    def set_muted(self, muted: bool) -> None:
        """Persist the user mute preference; muting also drops queued text."""
        self.settings.set("voice_muted_user", bool(muted))
        if muted:
            self.stop()

    def stop(self) -> None:
        """Cancel current utterance and drop everything queued.

        In-flight semantics: the current item remains "started" for the
        Queue accounting (task_done pairing happens there) and is cancelled
        through engine.stop(); any items still queued are drained with
        matching task_done() calls so queue.join() stays honest.
        """
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break
            else:
                self._queue.task_done()
        engine = self._engine
        if engine is not None and self._current_priority is not None:
            try:
                engine.stop()
            except Exception:                  # pragma: no cover - safety net
                log.warning("tts stop() raised; continuing", exc_info=True)
        self.on_status(False)

    def shutdown(self) -> None:
        """Ask the worker to exit at app shutdown; daemon anyway."""
        self.stop()
        self._queue.put(None)
        feed = getattr(self, "_overlay_publisher", None)
        if feed is not None:
            feed.close()
            self._overlay_publisher = None

    def release_when_idle(self) -> None:
        """Release the active TTS engine on its owner thread, without loading it."""
        thread = self._thread
        if thread is not None and thread.is_alive():
            self._queue.put(self._RELEASE)

    # -- internals ---------------------------------------------------------------
    def _ensure_thread(self) -> None:
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._run,
                                            name="aura-tts", daemon=True)
            self._thread.start()
            self._thread_ready.wait(timeout=60)

    def _run(self) -> None:
        self._thread_ready.set()      # thread lives even without an engine
        while True:
            try:
                text = self._queue.get(timeout=self.idle_release_seconds)
            except queue.Empty:
                self._release_engine()
                continue
            if text is None:                   # shutdown sentinel
                return
            if text is self._RELEASE:
                self._release_engine()
                self._queue.task_done()
                continue
            if text is self._WARM:             # calentar el motor sin hablar
                try:
                    self._speak_one("", warm=True)
                except Exception:              # pragma: no cover
                    log.debug("tts warm-up failed", exc_info=True)
                self._queue.task_done()
                continue
            group = self._collect(text)
            if len(group) > 1:
                log.info("tts agrupa %d frases en una sola emision "
                         "(con pausa de frase entre cada una)", len(group))
            self._current_priority = self._pending_priority
            # Prosodia: las frases agrupadas (streaming) van separadas por
            # linea: el motor marca pausa corta de frase donde antes iba " "
            # corrido (la voz se ajetra menos y se entiende mejor).
            self._speak_one("\n".join(group),
                            volume=getattr(self, "_pending_volume", None))
            self._current_priority = None
            for _ in group:                    # un task_done por frase junta
                self._queue.task_done()

    def _collect(self, first: str) -> list:
        """Junta en una sola emision las frases que ya estan en cola.

        Con streaming el cerebro entrega frase por frase; si cada una
        habla sola, Kokoro la sintetiza recien al tocarle (2-4 s de
        silencio entre frases) y la voz suena a tirones. Aqui se
        agrupan: el motor recibe el bloque completo y lo dice corrido.
        La ventana de espera solo aplica si say() recibio texto hace
        menos de MERGE_RECENT_S (streaming activo), asi la primera
        frase suelta nunca gana latencia.
        """
        text, volume, priority = _unpack(first)
        group = [text]
        self._pending_volume = volume
        self._pending_priority = priority
        window = MERGE_WINDOW_S if (time.monotonic() - self._last_feed) \
            < MERGE_RECENT_S else 0.0
        drain = window > 0.0
        while True:
            try:
                nxt = self._queue.get_nowait()
            except queue.Empty:
                if not drain:
                    break
                try:
                    nxt = self._queue.get(timeout=window)
                except queue.Empty:
                    break
                drain = False          # una sola ventana: no esperar por mas
            if nxt is None:            # shutdown: devuelvelo al loop principal
                self._queue.put(nxt)
                break
            if nxt is self._WARM:      # ya se va a hablar: el motor esta listo
                self._queue.task_done()
                continue
            ntext, _nvolume, npriority = _unpack(nxt)
            group.append(ntext)
            # A group containing any normal content is not disposable: barge-
            # in must never cut an answer or a proactive message.
            if npriority != "low":
                self._pending_priority = "normal"
        return group

    def _speak_one(self, text: str, warm: bool = False,
                   volume: float | None = None) -> None:
        restore: tuple[Any, Any, Any] | None = None
        try:
            engine = self._engine
            if engine is None:                 # cold start / idle-rebuilt
                engine = self._engine_factory()
                if hasattr(engine, "getProperty"):   # SAPI-shaped engine
                    self._configure(engine)
                self._engine = engine
            if warm:
                return                    # ya cargado: no se dice nada
            if volume is not None and not warm:
                if hasattr(engine, "volume_override"):
                    engine.volume_override = max(0.0, min(1.0, volume))
                    restore = ("attr", engine, None)
                elif hasattr(engine, "getProperty"):
                    try:
                        base = float(engine.getProperty("volume") or 1.0)
                        engine.setProperty("volume", base * volume)
                        restore = ("sapi", engine, base)
                    except Exception:          # pragma: no cover - engine quirk
                        restore = None
            engine.say(text)
            self._set_playback_active(True)
            engine.runAndWait()
            self._last_fallback_at = 0.0   # la voz volvio: proximo corte avisa
            return
        except (KokoroUnavailable, SpeechContinuationError) as exc:
            # Honest fallback: tell the app once and speak with SAPI so the
            # user is never left in silence. El aviso nombra el motor REAL
            # que falló (antes siempre decía Kokoro y con edge mentía).
            log.warning("%s tts unavailable: %s", engine_key(self.settings),
                        exc)
            self._engine = None
            self._note_fallback(_unavailable_copy(self.settings, exc))
            fallback_text = (exc.remaining_text
                             if isinstance(exc, SpeechContinuationError)
                             else text)
            if fallback_text.strip():
                self._speak_sapi_once(fallback_text)
        except Exception:
            if warm:
                # quedarse sin motor calentado es solo un debug, no un aviso
                log.debug("tts warm-up engine build failed", exc_info=True)
                self._engine = None
                return
            log.warning("tts say failed", exc_info=True)
            self._engine = None
            self._note_fallback(
                "La voz seleccionada falló; Aura intentará responder con la voz de Windows.")
            self._speak_sapi_once(text)
        finally:
            if restore is not None:
                kind, target, previous = restore
                try:
                    if kind == "attr":
                        target.volume_override = None
                    else:
                        target.setProperty("volume", previous)
                except Exception:              # pragma: no cover
                    log.debug("tts volume restore failed", exc_info=True)
            if not warm:
                self._set_playback_active(False)
                self.on_status(False)          # halo/status se apagan al fin

    def _set_playback_active(self, active: bool) -> None:
        if self._playback_active == active:
            return
        self._playback_active = active
        self._overlay_speaking(active)
        self.on_playback(active)

    def _overlay_speaking(self, on: bool) -> None:
        """Eventos UDP para el overlay de la aura (SAPI no tiene PCM, pero
        el halo pulsa con el modo idle del overlay). Kokoro/edge mandan
        tambien sus niveles FFT; estos eventos extra son idempotentes."""
        try:
            from aura.audio_analyzer import LevelPublisher
        except Exception:                      # pragma: no cover
            return
        feed = getattr(self, "_overlay_publisher", None)
        if feed is None:
            feed = self._overlay_publisher = LevelPublisher()
        try:
            feed.speaking(on)
        except Exception:                      # pragma: no cover
            pass

    def configure_overlay(self, **config: Any) -> None:
        """Actualiza opciones visuales del overlay en la sesión actual."""
        try:
            from aura.audio_analyzer import LevelPublisher

            feed = getattr(self, "_overlay_publisher", None)
            if feed is None:
                feed = self._overlay_publisher = LevelPublisher()
            feed.config(**config)
        except OSError:
            log.warning("no pude actualizar la configuración del overlay",
                        exc_info=True)

    def set_overlay_presence(self, mode: str | None) -> None:
        """Publish the real presence mode to the optional visual overlay."""
        try:
            from aura.audio_analyzer import LevelPublisher

            feed = getattr(self, "_overlay_publisher", None)
            if feed is None:
                feed = self._overlay_publisher = LevelPublisher()
            feed.presence(mode)
        except OSError:
            log.warning("no pude actualizar la presencia del overlay",
                        exc_info=True)

    def _speak_sapi_once(self, text: str) -> None:
        """Throwaway SAPI speak used when Kokoro can't right now."""
        playback_started = False
        try:
            import pyttsx3

            engine = pyttsx3.init()
            self._configure(engine)
            engine.say(text)
            self._set_playback_active(True)
            playback_started = True
            engine.runAndWait()
        except Exception:                      # pragma: no cover
            log.warning("sapi fallback failed", exc_info=True)
        finally:
            if playback_started:
                self._set_playback_active(False)

    FALLBACK_NOTICE_COOLDOWN_S = 120.0   # un aviso por corte, no por frase

    def _note_fallback(self, message: str) -> None:
        """Aviso con cooldown: en un corte de red caen varias frases seguidas
        y cada una hablaria con Windows + avisaria al chat; con esto el aviso
        sale una vez y la voz vuelve sola cuando la red regresa."""
        now = time.monotonic()
        if now - self._last_fallback_at < self.FALLBACK_NOTICE_COOLDOWN_S:
            log.info("fallback notice suppressed (cooldown): %s",
                     str(message)[:110])
            return
        self._last_fallback_at = now
        try:
            self.on_fallback(message)
        except Exception:                      # pragma: no cover
            log.debug("tts fallback notify failed", exc_info=True)

    def reset_engine(self) -> None:
        """Drop the built engine; next phrase builds from current settings
        (used when the user switches engines mid-session)."""
        self._release_engine()

    def _release_engine(self) -> None:
        engine, self._engine = self._engine, None
        if engine is None:
            return
        try:
            engine.stop()
        except Exception:                      # pragma: no cover
            pass
        try:
            release = getattr(engine, "release", None)
            if callable(release):
                release()
        except Exception:                      # pragma: no cover
            log.debug("engine release ignored", exc_info=True)
        del engine
        import gc

        gc.collect()
        log.debug("tts engine released after idle")

    def _configure(self, engine: Any) -> None:
        try:
            spanish = find_spanish(engine.getProperty("voices"))
            if spanish is not None:
                engine.setProperty("voice", spanish)
                log.info("tts voice: %s", getattr(spanish, "name", "?"))
            else:
                log.warning("tts: no Spanish voice installed; "
                            "speaking with the system default")
            engine.setProperty("rate", int(self.settings.get("tts_rate")
                                           or DEFAULT_RATE))
            engine.setProperty("volume", float(self.settings.get("tts_volume")
                                               or 1.0))
        except Exception:                      # pragma: no cover
            log.warning("tts configure failed; using engine defaults",
                        exc_info=True)

    def _default_engine(self) -> Any:
        """Build the real engine inside the daemon thread (heavy imports
        stay lazy): Kokoro when selected + wanted, SAPI cuando se pide, y
        el pipeline de proveedores (edge/elevenlabs/openai/piper)
        para todo lo demas."""
        engine_name = engine_key(self.settings)
        if engine_name == "kokoro":
            return KokoroEngine(self.settings)     # reads settings live
        if engine_name == "sapi":
            import pyttsx3

            return pyttsx3.init()
        from aura.edge_engine import EdgeEngine   # lazy: numpy/edge_tts/etc

        return EdgeEngine(self.settings)       # lee settings en cada frase
