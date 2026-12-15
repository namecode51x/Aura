"""Speech-to-Text: escucha al micrófono y devuelve texto (fase 4).

Usa speech_recognition con el micrófono por defecto de Windows.
- listen_once(): escucha una frase, devuelve el texto o lanza STTError.
- listen_continuous(on_text, on_error): bucle de escucha en segundo plano.
- Backend predeterminado: Groq Whisper, con la clave Groq del usuario.

Precisión (2026-10): el audio se manda a 16 kHz mono (lo óptimo para
Whisper), con `temperature=0` y un prompt corto de vocabulario/contexto
(nombres propios, jerga del usuario). El umbral de ruido se calibra UNA vez
por sesión en vez de medio segundo en cada frase; después el umbral es
dinámico. Las alucinaciones típicas de Whisper en silencio se descartan.

Contrato honesto: si no hay micrófono, no hay internet o no se entiende,
devuelve un error claro sin fingir que escuchó nada. Nunca graba ni guarda
audio; solo lo pasa al proveedor de STT en el momento.
"""

from __future__ import annotations

import logging
import re
import threading
from typing import Callable, Optional

log = logging.getLogger("aura.stt")

DEFAULT_MODEL = "whisper-large-v3-turbo"
GROQ_MODEL = DEFAULT_MODEL
# Whisper usa el prompt como "texto previo": sesga ortografía y nombres, no
# obedece instrucciones. Corto a propósito (el límite del proveedor es 224
# tokens) y en el mismo idioma del audio.
DEFAULT_CONTEXT_PROMPT = (
    "Conversación en español entre el usuario y Aura, su asistente de "
    "escritorio. Nombres y términos frecuentes: Aura, Vyncs, Notion, "
    "TickTick, Spotify, GitHub, Groq, VS Code, WhatsApp."
)

# Whisper inventa frases hechas cuando recibe silencio o ruido constante.
# Se descartan SOLO si el texto completo es una de ellas (una frase real más
# larga que las mencione no se toca).
_HALLUCINATION_RE = re.compile(
    r"^(?:¡?gracias por ver (?:el|este) v[ií]deo!?|"
    r"subt[ií]tulos? (?:realizados|hechos) por .+|"
    r"subtitled by .+|thanks for watching!?)$",
    re.IGNORECASE,
)


class STTError(RuntimeError):
    """Error de reconocimiento de voz con copy honesto para el usuario."""


def _build_microphone(sr, device_index: int):
    """Micrófono vía sounddevice con tasas alternativas remuestreadas a 16 kHz.

    PyAudio falla en algunos endpoints de Windows (host error) y
    speech_recognition oculta el fallo con ``'NoneType' object has no
    attribute 'close'``. sounddevice ya se usa para la palabra de activación
    y aquí se re-muestrea a 16 kHz si el micrófono solo acepta 44.1/48 kHz.
    """
    import queue

    import sounddevice as sd

    from aura import audio_input

    class _SoundDeviceStream:
        def __init__(self, index: int):
            self._index = index
            self._queue: "queue.Queue[bytes]" = queue.Queue()
            self._buffer = bytearray()
            self._stream = None
            self._capture_rate = 0
            self._resample_state: dict[str, float | int | None] = {}

        def open(self) -> int:
            errors: list[str] = []
            for rate in audio_input.try_rates():
                def _callback(indata, _frames, _time_info, _status) -> None:
                    self._queue.put(bytes(indata))

                try:
                    stream = sd.RawInputStream(
                        samplerate=rate,
                        blocksize=1024 * rate // 16000,
                        dtype="int16", channels=1, device=self._index,
                        callback=_callback)
                    stream.start()
                except Exception as exc:
                    errors.append(f"{rate} Hz: {exc}")
                    continue
                self._stream = stream
                self._capture_rate = rate
                return rate
            raise RuntimeError(
                "no pude abrir el micrófono a ninguna tasa de muestreo ("
                + "; ".join(errors) + ")")

        def read(self, size: int) -> bytes:
            if self._stream is None:
                return b""
            silent_rate = self._capture_rate or 16000
            while len(self._buffer) < size:
                try:
                    data = self._queue.get(timeout=0.06)
                except queue.Empty:
                    silent_frames = max(1, int(round(size * silent_rate / 16000)))
                    data = b"\x00\x00" * silent_frames
                if self._capture_rate == 16000:
                    self._buffer.extend(data)
                else:
                    self._buffer.extend(audio_input.resample_pcm16(
                        data, self._capture_rate, 16000, self._resample_state))
            chunk = bytes(self._buffer[:size])
            del self._buffer[:size]
            return chunk

        def close(self) -> None:
            stream = self._stream
            self._stream = None
            if stream is not None:
                try:
                    stream.stop()
                finally:
                    stream.close()

    class _AdaptiveMicrophone(sr.AudioSource):
        SAMPLE_RATE = 16000
        SAMPLE_WIDTH = 2
        CHUNK = 1024

        def __init__(self, index: int):
            self.device_index = index
            self.stream = None
            self.capture_rate = 0
            self._logged_rate = False

        def __enter__(self):
            stream = _SoundDeviceStream(self.device_index)
            rate = stream.open()
            self.stream = stream
            self.capture_rate = rate
            if rate != self.SAMPLE_RATE and not self._logged_rate:
                self._logged_rate = True
                log.info("stt: capturo a %d Hz y remuestreo a 16 kHz", rate)
            return self

        def __exit__(self, exc_type, exc_value, traceback):
            try:
                if self.stream is not None:
                    self.stream.close()
            finally:
                self.stream = None
                self.capture_rate = 0

    return _AdaptiveMicrophone(device_index)


class STTListener:
    """Wrapper sobre speech_recognition.

    backends:
      - "groq": Groq Whisper API; requiere la clave propia guardada en
        Credential Manager. El audio WAV vive solo en memoria durante la petición.
      - "google": Google Web Speech API (gratis, requiere internet).
      - "sphinx": CMU Sphinx offline (no requiere internet, necesita pocketsphinx).
    """

    GROQ_TRANSCRIPTION_URL = (
        "https://api.groq.com/openai/v1/audio/transcriptions")
    GROQ_MODEL = DEFAULT_MODEL

    def __init__(self, backend: str = "groq", language: str = "es",
                 secrets=None, http=None, model: str = DEFAULT_MODEL,
                 context_prompt: str = DEFAULT_CONTEXT_PROMPT,
                 pause_threshold: float = 0.7):
        self.backend = backend
        self.language = (language or "").strip()
        self.model = (model or DEFAULT_MODEL).strip()
        self.context_prompt = (context_prompt or "").strip()
        try:
            self.pause_threshold = float(pause_threshold)
        except (TypeError, ValueError):
            self.pause_threshold = 0.7
        self._secrets = secrets
        self._http = http
        self._recognizer = None
        self._microphone = None
        self._init_error: Optional[str] = None
        self._calibrated = False
        self._stop_event = threading.Event()
        # Media dúplex: mientras Aura habla el hilo sigue vivo pero no
        # escucha, para no transcribir su propia voz por los altavoces.
        self._paused = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._on_text: Optional[Callable[[str], None]] = None
        self._on_error: Optional[Callable[[str], None]] = None
        self._init()

    def _init(self) -> None:
        try:
            import speech_recognition as sr  # noqa: F401
        except ImportError as exc:
            self._init_error = (
                "speech_recognition no instalado. Ejecuta: "
                "pip install speech_recognition pyaudio"
            )
            log.warning("stt init failed: %s", self._init_error)
            return
        self._recognizer = sr.Recognizer()
        # Frases que terminan un pelín antes: una pausa de 0.8 s se siente
        # lenta al dictar. 0.7 s sigue dando margen para respirar.
        try:
            self._recognizer.pause_threshold = max(
                0.35, min(1.5, self.pause_threshold))
            self._recognizer.non_speaking_duration = min(
                0.5, self._recognizer.pause_threshold)
            # El ruido de fondo cambia (ventilador, música): que se adapte
            # solo después de la calibración inicial.
            self._recognizer.dynamic_energy_threshold = True
        except (AttributeError, TypeError, ValueError):
            log.debug("parametros de escucha no ajustables", exc_info=True)
        try:
            # Dispositivo REAL: el default de Windows puede ser un
            # endpoint que no graba (altavoces como entrada) y quedaria
            # sorda. Mismos criterios que la escucha local (wake word).
            from aura import audio_input

            device_index, name, why = audio_input.resolve()
            if device_index is None:
                self._init_error = f"No hay microfono real: {why}."
                self._microphone = None
                log.warning("stt sin microfono real: %s", why)
            else:
                self._microphone = _build_microphone(sr, device_index)
                log.info("stt input device: idx=%s name=%r (%s)",
                         device_index, name, why)
        except Exception as exc:  # no microphone / PortAudio error
            self._microphone = None
            self._init_error = (
                f"No se encontró micrófono disponible: {exc}. "
                "Conecta un micrófono y vuelve a intentar."
            )
            log.warning("stt no microphone: %s", exc)

    def available(self) -> bool:
        return self._init_error is None and self._recognizer is not None \
            and self._microphone is not None

    def init_error(self) -> Optional[str]:
        return self._init_error

    # -- single shot -----------------------------------------------------------
    def listen_once(self, timeout: float = 5.0,
                    phrase_timeout: float = 8.0) -> str:
        """Escucha una frase del micrófono y devuelve el texto reconocido.

        Bloquea hasta que el usuario termine de hablar o se agote el timeout.
        Lanza STTError si algo falla.
        """
        if not self.available():
            raise STTError(self._init_error or "STT no disponible")
        if self.backend == "groq":
            self._groq_key()
        import speech_recognition as sr

        try:
            with self._microphone as source:
                if not self._calibrated:
                    # Una sola calibración por sesión: recalibrar en cada
                    # frase se comía medio segundo Y podía calibrar con la
                    # voz del usuario ya empezada. El umbral dinámico se
                    # encarga de los cambios de ruido posteriores.
                    self._recognizer.adjust_for_ambient_noise(
                        source, duration=0.4)
                    self._calibrated = True
                try:
                    audio = self._recognizer.listen(
                        source, timeout=timeout,
                        phrase_time_limit=phrase_timeout)
                except sr.WaitTimeoutError as exc:
                    raise STTError(
                        "No se oyó nada. Habla más cerca del micrófono.") \
                        from exc
        except STTError:
            raise
        except Exception as exc:
            raise STTError(
                f"No pude usar el micrófono: {exc}. Revisa que esté "
                "conectado y que otra app no lo esté usando.") from exc

        try:
            if self.backend == "sphinx":
                text = self._recognizer.recognize_sphinx(
                    audio, language=self.language)
            elif self.backend == "groq":
                text = self._recognize_groq(audio)
            else:
                text = self._recognizer.recognize_google(
                    audio, language=self.language)
        except sr.UnknownValueError as exc:
            raise STTError(
                "No te entendí. ¿Puedes repetirlo más claro?") from exc
        except sr.RequestError as exc:
            raise STTError(
                f"El servicio de reconocimiento falló: {exc}") from exc

        return (text or "").strip()

    def _groq_key(self) -> str:
        if self._secrets is None:
            from aura.secrets import SecretStore

            self._secrets = SecretStore()
        try:
            key = self._secrets.get_key("groq")
        except Exception as exc:
            raise STTError(
                "No pude leer la clave Groq del Credential Manager.") from exc
        if not key:
            raise STTError(
                "Para transcribir voz, guarda tu propia clave Groq en Ajustes.")
        return key

    def _recognize_groq(self, audio) -> str:
        key = self._groq_key()
        # 16 kHz mono PCM es exactamente lo que Whisper usa internamente:
        # menos bytes, misma calidad de reconocimiento y menos latencia.
        wav = audio.get_wav_data(convert_rate=16000, convert_width=2)
        if not wav:
            raise STTError("El micrófono no entregó audio para transcribir.")
        fields: dict = {"model": self.model, "temperature": 0}
        if self.language:
            fields["language"] = self.language
        if self.context_prompt:
            fields["prompt"] = self.context_prompt
        try:
            if self._http is None:
                import requests

                self._http = requests.post
            response = self._http(
                self.GROQ_TRANSCRIPTION_URL,
                headers={"Authorization": f"Bearer {key}"},
                files={"file": ("aura.wav", wav, "audio/wav")},
                data=fields,
                timeout=30.0)
        except Exception as exc:
            raise STTError(
                "No pude conectar con Groq para transcribir. Revisa internet.") \
                from exc
        if response.status_code in (401, 403):
            raise STTError(
                "Groq rechazó la clave. Revísala en el Credential Manager.")
        if response.status_code == 429:
            raise STTError(
                "Groq llegó al límite de transcripción de tu cuenta.")
        if response.status_code != 200:
            raise STTError(
                f"Groq no pudo transcribir (HTTP {response.status_code}).")
        try:
            data = response.json()
            text = data.get("text", "")
        except (ValueError, AttributeError) as exc:
            raise STTError("Groq devolvió una respuesta de voz inválida.") \
                from exc
        clean = self._clean_transcript(text)
        if not clean:
            raise STTError("No se entendió el audio. Prueba otra vez.")
        return clean

    @staticmethod
    def _clean_transcript(text: str) -> str:
        """Texto útil o '' (silencio/alucinación conocida de Whisper)."""
        clean = " ".join((text or "").split()).strip()
        if not clean:
            return ""
        plain = clean.strip(" .,!?¿¡\"'")
        if not any(char.isalnum() for char in plain):
            return ""
        if _HALLUCINATION_RE.fullmatch(plain):
            log.debug("stt: alucinacion descartada (%d chars)", len(plain))
            return ""
        return clean

    # -- continuous background --------------------------------------------------
    def start_continuous(self, on_text: Callable[[str], None],
                         on_error: Optional[Callable[[str], None]] = None) -> None:
        """Inicia escucha continua en un hilo daemon.

        Llama on_text con cada frase reconocida. on_error recibe mensajes
        de error honestos.
        """
        if self._thread is not None and self._thread.is_alive():
            return
        self._on_text = on_text
        self._on_error = on_error
        self._stop_event.clear()
        self._paused.clear()
        self._thread = threading.Thread(
            target=self._continuous_loop, name="aura-stt", daemon=True)
        self._thread.start()

    def stop_continuous(self) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=3)
            self._thread = None

    def pause(self) -> None:
        """Deja de escuchar sin cerrar el hilo (Aura está hablando)."""
        self._paused.set()

    def resume(self) -> None:
        """Vuelve a escuchar (terminó la voz de Aura)."""
        self._paused.clear()

    def is_paused(self) -> bool:
        return self._paused.is_set()

    def _continuous_loop(self) -> None:
        import speech_recognition as sr
        while not self._stop_event.is_set():
            if self._paused.is_set():
                self._stop_event.wait(0.05)
                continue
            try:
                text = self.listen_once(timeout=1.0, phrase_timeout=8.0)
            except STTError as exc:
                msg = str(exc)
                # timeouts silenciosos entre frases no saturan la UI
                if "No se oyó nada" in msg:
                    self._stop_event.wait(0.4)
                    continue
                if self._on_error:
                    try:
                        self._on_error(msg)
                    except Exception:
                        log.debug("stt error callback failed", exc_info=True)
                if msg.startswith("Para transcribir voz") \
                        or msg.startswith("Groq rechazó la clave"):
                    self._stop_event.set()
                    break
                self._stop_event.wait(0.5)
                continue
            if text and self._on_text:
                try:
                    self._on_text(text)
                except Exception:
                    log.debug("stt text callback failed", exc_info=True)
