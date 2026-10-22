"""Speech-to-Text: escucha al micrófono y devuelve texto (fase 4).

Usa speech_recognition con el micrófono por defecto de Windows.
- listen_once(): escucha una frase, devuelve el texto o lanza STTError.
- listen_continuous(on_text, on_error): bucle de escucha en segundo plano.
- Backend predeterminado: Groq Whisper, con la clave Groq del usuario.

Contrato honesto: si no hay micrófono, no hay internet o no se entiende,
devuelve un error claro sin fingir que escuchó nada. Nunca graba ni guarda
audio; solo lo pasa al proveedor de STT en el momento.
"""

from __future__ import annotations

import logging
import threading
from typing import Callable, Optional

log = logging.getLogger("aura.stt")


class STTError(RuntimeError):
    """Error de reconocimiento de voz con copy honesto para el usuario."""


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
    GROQ_MODEL = "whisper-large-v3-turbo"

    def __init__(self, backend: str = "groq", language: str = "es",
                 secrets=None, http=None):
        self.backend = backend
        self.language = language
        self._secrets = secrets
        self._http = http
        self._recognizer = None
        self._microphone = None
        self._init_error: Optional[str] = None
        self._stop_event = threading.Event()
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
        try:
            self._microphone = sr.Microphone()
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

        with self._microphone as source:
            self._recognizer.adjust_for_ambient_noise(source, duration=0.5)
            try:
                audio = self._recognizer.listen(
                    source, timeout=timeout,
                    phrase_time_limit=phrase_timeout)
            except sr.WaitTimeoutError as exc:
                raise STTError(
                    "No se oyó nada. Habla más cerca del micrófono.") from exc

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
        wav = audio.get_wav_data()
        if not wav:
            raise STTError("El micrófono no entregó audio para transcribir.")
        try:
            if self._http is None:
                import requests

                self._http = requests.post
            response = self._http(
                self.GROQ_TRANSCRIPTION_URL,
                headers={"Authorization": f"Bearer {key}"},
                files={"file": ("aura.wav", wav, "audio/wav")},
                data={"model": self.GROQ_MODEL, "language": self.language},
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
        if not isinstance(text, str) or not text.strip():
            raise STTError("No se entendió el audio. Prueba otra vez.")
        return text.strip()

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
        self._thread = threading.Thread(
            target=self._continuous_loop, name="aura-stt", daemon=True)
        self._thread.start()

    def stop_continuous(self) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=3)
            self._thread = None

    def _continuous_loop(self) -> None:
        import speech_recognition as sr
        while not self._stop_event.is_set():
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
