"""Local Spanish wake-word detection and command transcription with Vosk."""

from __future__ import annotations

import json
import logging
import queue
import re
import threading
import time
from pathlib import Path
from typing import Callable

from aura.audio_input import peak_pcm16
from aura.speaker_identity import normalize_embedding

log = logging.getLogger("aura.wake_word")

# Word variants recognized by Vosk that are usually transcribed instead of
# "Aura" (weak mic or "WO Mic"): aurora, laura, aula, ahora, hora.
# STRONG variants (aura, aurora, laura) wake on their own (empty phrase ->
# "At your service?"). WEAK ones (aula, ahora, hora) only wake if a command
# follows, to avoid waking up all the time due to filler words.
_WAKE_RE = re.compile(
    r"^\s*(?:(?:oye|hey|hola)\s+)?"
    r"(?P<wake>aura|aurora|laura|aula|ahora|hora)\b[\s,;:!.?]*",
    re.IGNORECASE)
_WAKE_STRONG = frozenset({"aura", "aurora", "laura"})
_PENDING_WAKE_WINDOW_S = 5.0
_SENSITIVE_TRANSCRIPT = re.compile(r"(?i)\btvly-[A-Za-z0-9_-]*")


def _redact_sensitive_transcript(text: str) -> str:
    return _SENSITIVE_TRANSCRIPT.sub("[REDACTED]", text or "")


def command_after_wake_word(text: str, wake_word: str = "Aura") -> str | None:
    """Command when the phrase starts with the configured activation phrase.

    Returns the text without the wake word, "" if the phrase was only the
    wake word (Aura asks what is needed), None if there is no wake word.
    """
    clean = " ".join((text or "").split())
    configured = " ".join(str(wake_word or "Aura").split()).strip()
    if configured.casefold() == "aura":
        pattern = _WAKE_RE
    elif configured:
        phrase = r"\s+".join(re.escape(part) for part in configured.split())
        pattern = re.compile(
            r"^\s*(?:(?:oye|hey|hola)\s+)?"
            rf"(?P<wake>{phrase})\b[\s,;:!.?]*",
            re.IGNORECASE)
    else:
        pattern = _WAKE_RE
    match = pattern.match(clean)
    if match is None:
        return None
    wake = match.group("wake").casefold()
    rest = clean[match.end():]
    if configured.casefold() == "aura" and wake not in _WAKE_STRONG and not rest:
        # "ahora", "hora", "aula" alone are not a call to Aura.
        return None
    if wake != "aura":
        log.debug("wake-word alias aceptado: %r -> comando %r", wake, rest)
    return rest


def _chunk_peak(chunk: bytes) -> int:
    """Cheap peak meter used only to detect silent or muted input."""
    return peak_pcm16(chunk)


def route_utterance(
        text: str, followup_open: bool, wake_word: str = "Aura") -> str | None:
    """Decide qué hacer con una frase final reconocida por Vosk.

    «Aura …» SIEMPRE manda (el resultado vacío cuenta: Aura pregunta qué
    necesitas). Mientras la conversación de manos libres esté activa, una
    frase SIN «Aura» también manda, tal cual la dijo. ``None`` = frase
    ignorada.
    """
    command = command_after_wake_word(text, wake_word)
    if command is not None:
        return command
    if followup_open:
        followup = (text or "").strip()
        if followup:
            return followup
    return None


class WakeWordListener:
    """Detects "Aura" and transcribes the rest of the utterance offline."""

    SAMPLE_RATE = 16000
    BLOCK_SIZE = 1600
    #: tasas de captura alternas si el micro no acepta 16k (WO Mic etc);
    #: nosleeps, el reconocedor SIEMPRE recibe 16k (se re-muestrea).
    FALLBACK_RATES = (44100, 48000)
    #: silencio prolongado / stream mudo: aviso honesto una vez
    SILENCE_WATCHDOG_S = 45.0

    def __init__(self, model_path: Path, on_command: Callable[[str], None],
                 on_error: Callable[[str], None],
                 on_ready: Callable[[], None] | None = None,
                 device_hint: str = "", wake_word: str = "Aura",
                 on_partial: Callable[[str], None] | None = None,
                 speaker_model_path: Path | None = None,
                 on_utterance: Callable[[str, list[float] | None, int], None] | None = None,
                 on_voice_sample: Callable[[list[float] | None, int], None] | None = None,
                 on_voice_verification: Callable[[str, list[float] | None, int], None] | None = None,
                 on_speaker_model: Callable[[bool, str], None] | None = None):
        self._model_path = Path(model_path)
        self._on_command = on_command
        self._on_error = on_error
        self._on_ready = on_ready
        self._on_partial = on_partial
        self._speaker_model_path = Path(speaker_model_path) if speaker_model_path else None
        self._on_utterance = on_utterance
        self._on_voice_sample = on_voice_sample
        self._on_voice_verification = on_voice_verification
        self._on_speaker_model = on_speaker_model
        self._device_hint = str(device_hint or "")
        self._wake_word = " ".join(str(wake_word or "Aura").split()).strip() or "Aura"
        self._stop = threading.Event()
        self._paused = threading.Event()
        self._thread: threading.Thread | None = None
        self._audio_queue: queue.Queue[bytes] = queue.Queue(maxsize=24)
        self._followup_lock = threading.Lock()
        self._followup_until = 0.0
        self._pending_wake_until = 0.0
        self._last_partial = ""
        self._speaker_mode = "idle"
        self._speaker_mode_lock = threading.Lock()

    def begin_voice_enrollment(self) -> None:
        with self._speaker_mode_lock:
            self._speaker_mode = "enroll"

    def begin_voice_verification(self) -> None:
        with self._speaker_mode_lock:
            self._speaker_mode = "verify"

    def cancel_voice_operation(self) -> None:
        with self._speaker_mode_lock:
            self._speaker_mode = "idle"

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run, name="aura-wake-word", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=3)
            self._thread = None

    # -- ventana de seguimiento «de tu a tu» --------------------------------
    def open_followup(self, seconds: float) -> None:
        """Abre una ventana temporal donde frases sin «Aura» cuentan como turno.

        Conservada para compatibilidad con consumidores anteriores.
        """
        try:
            seconds = float(seconds)
        except (TypeError, ValueError):
            seconds = 0.0
        with self._followup_lock:
            self._followup_until = (
                0.0 if seconds <= 0 else time.monotonic() + seconds)

    def set_followup(self, enabled: bool) -> None:
        """Activa el modo conversacional hasta que el usuario lo cierre."""
        with self._followup_lock:
            self._followup_until = float("inf") if enabled else 0.0

    def close_followup(self) -> None:
        with self._followup_lock:
            self._followup_until = 0.0

    def followup_open(self) -> bool:
        with self._followup_lock:
            until = self._followup_until
        return until > time.monotonic()

    def _route_utterance(self, text: str) -> str | None:
        """Route one transcript, allowing a split «ahora» wake call."""
        clean = " ".join((text or "").split())
        command = command_after_wake_word(clean, self._wake_word)
        if command is not None:
            self._pending_wake_until = 0.0
            return command

        if self.followup_open():
            self._pending_wake_until = 0.0
            return clean or None

        now = time.monotonic()
        match = _WAKE_RE.match(clean) if self._wake_word.casefold() == "aura" else None
        if (match is not None
                and match.group("wake").casefold() == "ahora"
                and not clean[match.end():]):
            self._pending_wake_until = now + _PENDING_WAKE_WINDOW_S
            log.info("wake-word candidate 'ahora'; awaiting next phrase")
            return None

        if clean and now < self._pending_wake_until:
            self._pending_wake_until = 0.0
            log.info("wake-word split phrase accepted: %r", clean)
            return clean

        self._pending_wake_until = 0.0
        return None

    def _publish_partial(self, text: str) -> None:
        partial = " ".join((text or "").split())
        if partial == self._last_partial:
            return
        self._last_partial = partial
        if self._on_partial is None:
            return
        try:
            self._on_partial(partial)
        except Exception:
            log.exception("wake-word partial callback failed")

    def pause(self) -> None:
        self._paused.set()

    def resume(self) -> None:
        self._paused.clear()

    def is_paused(self) -> bool:
        return self._paused.is_set()

    def _audio_callback(self, indata, frames, time_info, status) -> None:
        if status:
            log.debug("wake-word audio status: %s", status)
        try:
            self._audio_queue.put_nowait(bytes(indata))
        except queue.Full:
            log.debug("wake-word audio queue full; dropping oldest block")
            try:
                self._audio_queue.get_nowait()
            except queue.Empty:
                pass
            try:
                self._audio_queue.put_nowait(bytes(indata))
            except queue.Full:
                pass

    def _run(self) -> None:
        try:
            import sounddevice as sd
            from vosk import KaldiRecognizer, Model, SetLogLevel, SpkModel
        except ImportError as exc:
            self._report_error(
                "Falta Vosk para activar la palabra «Aura». Ejecuta "
                "python scripts\\setup_wake_word.py --install-deps.")
            log.warning("wake-word dependency unavailable: %s", exc)
            return

        if not self._model_path.is_dir():
            self._report_error(
                "No encuentro el modelo local de voz. Ejecuta "
                "python scripts\\setup_wake_word.py.")
            log.warning("wake-word model missing: %s", self._model_path)
            return

        # Dispositivo de entrada REAL: el "por defecto" de Windows puede
        # ser un endpoint sin canales de entrada (altavoces expuestos
        # como entrada) y abrir ahí es sordera silenciosa. Se elige el
        # microfono de verdad (aura.audio_input); si el endpoint no
        # acepta 16 kHz (WO Mic, por ejemplo) se captura a 44.1/48 k y
        # se re-muestrea a 16 k para Vosk.
        from aura import audio_input

        device_idx, device_name, why = audio_input.resolve(
            (lambda _key: self._device_hint) if self._device_hint else None)
        if device_idx is None:
            self._report_error(
                "No veo ningún micrófono real en este PC: no puedo "
                "escucharte. Enchúfalo/activa el micrófono y abre "
                "Aura otra vez.")
            log.warning("wake-word sin microfono real: %s", why)
            return
        log.info("wake-word input device: idx=%s name=%r (%s)",
                 device_idx, device_name, why)

        try:
            SetLogLevel(-1)
            model = Model(str(self._model_path))
        except Exception as exc:
            log.exception("wake-word model load failed")
            self._report_error(f"No pude cargar el modelo de voz local: {exc}")
            return

        stream = None
        capture_rate = self.SAMPLE_RATE
        for rate in (self.SAMPLE_RATE,) + self.FALLBACK_RATES:
            try:
                stream = sd.RawInputStream(
                    samplerate=rate,
                    blocksize=self.BLOCK_SIZE * rate // self.SAMPLE_RATE,
                    dtype="int16", channels=1, device=device_idx,
                    callback=self._audio_callback)
                stream.start()
                capture_rate = rate
                break
            except Exception as exc:
                log.warning("wake-word: %s Hz no abre en %r: %s",
                            rate, device_name, exc)
                stream = None
        if stream is None:
            self._report_error(
                f"Windows no me deja abrir el micrófono «{device_name}». "
                "Revisa Configuración > Privacidad > Micrófono.")
            log.error("wake-word: ninguna tasa de captura disponible en %r",
                      device_name)
            return
        if capture_rate != self.SAMPLE_RATE:
            log.info("wake-word: capto a %d Hz y re-muestreo a 16k",
                     capture_rate)

        recognizer = KaldiRecognizer(model, self.SAMPLE_RATE)
        speaker_model = None
        if self._speaker_model_path is not None and self._speaker_model_path.is_dir():
            try:
                speaker_model = SpkModel(str(self._speaker_model_path))
                recognizer.SetSpkModel(speaker_model)
                if self._on_speaker_model is not None:
                    self._on_speaker_model(True, "")
            except Exception as exc:
                log.exception("speaker model load failed")
                if self._on_speaker_model is not None:
                    self._on_speaker_model(False, str(exc))
        elif self._on_speaker_model is not None:
            self._on_speaker_model(False, "No se encontró el modelo local de identidad de voz.")
        state = {"resample": None, "peak": 0,
                 "window": time.monotonic()}

        def to_16k(chunk: bytes) -> bytes:
            """Resample to Vosk's rate while preserving state between blocks."""
            if capture_rate == self.SAMPLE_RATE:
                return chunk
            return audio_input.resample_pcm16(
                chunk, capture_rate, self.SAMPLE_RATE, state["resample"])

        def check_window() -> None:
            """Vigilancia de silencio: si el micro no entrega NIVELES
            en el intervalo, queda en el log (antes quedaba sorda y
            nadie se enteraba de por qué)."""
            if time.monotonic() - state["window"] < self.SILENCE_WATCHDOG_S:
                return
            peak = state["peak"]
            state["window"] = time.monotonic()
            state["peak"] = 0
            if peak < 40:                      # int16: silencio absoluto
                log.warning(
                    "wake-word: el microfono «%s» no entrega audio "
                    "(%d s de nivel ~0, pico=%d) — esta apagado, muteado "
                    "o Windows manda la entrada a otro dispositivo",
                    device_name, int(self.SILENCE_WATCHDOG_S), peak)

        try:
            if self._on_ready is not None:
                self._on_ready()
            while not self._stop.is_set():
                if self._paused.is_set():
                    stream.stop()
                    self._wait_until_resumed()
                    if self._stop.is_set():
                        break
                    self._clear_audio_queue()
                    state["window"] = time.monotonic()
                    state["peak"] = 0
                    stream.start()
                    continue
                try:
                    chunk = self._audio_queue.get(timeout=0.1)
                except queue.Empty:
                    check_window()
                    continue
                state["peak"] = max(state["peak"], _chunk_peak(chunk))
                if recognizer.AcceptWaveform(to_16k(chunk)):
                    result = json.loads(recognizer.Result())
                    heard = result.get("text", "")
                    frames = result.get("spk_frames", 0)
                    if type(frames) is not int:
                        frames = 0
                    embedding = normalize_embedding(result.get("spk"), frames)
                    with self._speaker_mode_lock:
                        speaker_mode = self._speaker_mode
                        if speaker_mode == "verify":
                            self._speaker_mode = "idle"
                    self._publish_partial("")
                    # Transparencia: en el log queda SIEMPRE qué se oyó
                    # (filtro de "Aura no responde" sin adivinar).
                    safe_heard = _redact_sensitive_transcript(heard)
                    log.info("vosk texto reconocido: %r (followup=%s)",
                             safe_heard, self.followup_open())
                    if speaker_mode == "enroll":
                        if self._on_voice_sample is not None:
                            self._on_voice_sample(embedding, frames)
                        recognizer.Reset()
                        continue
                    if speaker_mode == "verify":
                        if self._on_voice_verification is not None:
                            self._on_voice_verification(heard, embedding, frames)
                        recognizer.Reset()
                        continue
                    command = self._route_utterance(heard)
                    if command is not None:
                        try:
                            if self._on_utterance is not None:
                                self._on_utterance(command, embedding, frames)
                            else:
                                self._on_command(command)
                        except Exception:
                            log.exception(
                                "wake-word command callback failed")
                    recognizer.Reset()
                else:
                    partial = json.loads(recognizer.PartialResult()).get("partial", "")
                    self._publish_partial(partial)
        except Exception as exc:
            log.exception("wake-word listener failed")
            self._report_error(
                f"No pude iniciar la escucha local de «Aura»: {exc}")
        finally:
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass

    def _wait_until_resumed(self) -> None:
        while self._paused.is_set() and not self._stop.wait(0.1):
            pass

    def _clear_audio_queue(self) -> None:
        while True:
            try:
                self._audio_queue.get_nowait()
            except queue.Empty:
                return

    def _report_error(self, message: str) -> None:
        try:
            self._on_error(message)
        except Exception:
            log.exception("wake-word error callback failed")
