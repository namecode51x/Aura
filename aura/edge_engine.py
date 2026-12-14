"""Motor de voz neuronal en streaming por frases para SpeechWorker.

Mismo contrato que KokoroEngine (say / runAndWait / stop / release), asi que
se enchufa en tts.SpeechWorker sin tocar el resto de la app.

Flujo de runAndWait():
    texto -> frases (tts_provider.split_sentences)
          -> hilo productor: sintetiza la frase N+1 mientras suena la N
          -> reproduccion continua en un solo OutputStream (sin cortes)
          -> cada bloque de ~16 ms pasa por AudioAnalyzer (FFT) y sus niveles
             viajan por UDP al overlay: la animacion sigue el audio REAL.

La primera frase empieza a sonar en cuanto esta sintetizada, sin esperar al
resto de la respuesta.

Ajustes (settings.json): tts_engine='edge', edge_voice, edge_speed (0.5-2.0),
edge_pitch (Hz, -50..50) y tts_volume (0-1). Se leen en cada frase, asi que
los cambios se aplican sin reiniciar.
"""

from __future__ import annotations

import logging
import queue
import threading
from typing import Any, Callable, Optional

from aura.audio_analyzer import AudioAnalyzer, LevelPublisher, FFT_SIZE
from aura.kokoro_engine import KokoroUnavailable
from aura.tts_provider import (AudioClip, EdgeTTSProvider, PiperProvider,
                               ProviderUnavailable, SpeechContinuationError,
                               TTSProvider,
                               VoiceOptions, make_provider, split_sentences,
                               DEFAULT_VOICE)

log = logging.getLogger('aura.edge_engine')

BLOCK_S = 1.0 / 60.0          # un bloque por fotograma del overlay
SENTENCE_GAP_S = 0.12         # pausa corta natural entre frases
PREFETCH = 2                  # frases sintetizadas por adelantado
RETRY_DELAYS_S = (0.5, 1.2)   # reintentos por frase cuando la red titubea
_RETRIABLE = ('sin internet', 'no respondio')   # fallo de red transitorio

_DONE = object()


class EdgeEngine:
    '''Una instancia por sesion de voz; SpeechWorker la descarta en reposo.'''

    def __init__(self, settings: Any,
                 provider: Optional[TTSProvider] = None,
                 publisher: Optional[LevelPublisher] = None,
                 player: Optional[Callable[..., None]] = None) -> None:
        self.settings = settings
        self._provider = provider
        self._fallback_provider: Optional[TTSProvider] = None
        self._publisher = publisher
        self._player = player or self._play_clips
        self._text = ''
        self._stop = threading.Event()
        self._stream: Any = None
        self._analyzer = AudioAnalyzer(bands=7)
        self._sentences: list[str] = []
        self._completed_sentences = 0
        # Per-utterance volume (proactive lines). None = use settings; the
        # SpeechWorker clears it right after runAndWait().
        self.volume_override: float | None = None

    # -- contrato duck-type usado por SpeechWorker -----------------------------
    def say(self, text: str) -> None:
        self._text = (text or '').strip()

    def runAndWait(self) -> None:
        text, self._text = self._text, ''
        sentences = split_sentences(text)
        if not sentences:
            return
        self._sentences = sentences
        self._completed_sentences = 0
        self._stop.clear()
        provider = self._ensure_provider()
        out: 'queue.Queue[Any]' = queue.Queue(maxsize=PREFETCH)
        producer = threading.Thread(
            target=self._produce, args=(provider, sentences, out),
            name='aura-tts-synth', daemon=True)
        producer.start()
        publisher = self._ensure_publisher()
        publisher.speaking(True)
        try:
            self._player(out, publisher, self._stop)
        finally:
            publisher.speaking(False)
            self._stop.set()           # libera al productor si aun sintetiza
            self._drain(out)
            producer.join(timeout=2.0)

    def stop(self) -> None:
        self._stop.set()
        stream = self._stream
        if stream is not None:
            try:
                stream.abort()
            except Exception:           # pragma: no cover
                log.debug('stream abort ignored', exc_info=True)

    def release(self) -> None:
        for provider in (self._provider, self._fallback_provider):
            if provider is None:
                continue
            try:
                provider.close()
            except Exception:           # pragma: no cover
                log.debug('provider close ignored', exc_info=True)
        self._provider = None
        self._fallback_provider = None
        if self._publisher is not None:
            self._publisher.close()
        self._publisher = None

    # -- internals -----------------------------------------------------------------
    def _engine_name(self) -> str:
        """Motor de esta instancia: el de settings salvo kokoro/sapi."""
        name = str(self.settings.get('tts_engine') or 'edge').strip().lower()
        return name if name not in ('kokoro', 'sapi') else 'edge'

    def _ensure_provider(self) -> TTSProvider:
        if self._provider is None:
            try:
                from aura.secrets import SecretStore

                # claves de cloud (elevenlabs/openai) al vuelo, sin keyring
                # hasta este momento; edge/piper las ignoran.
                self._provider = make_provider(
                    self._engine_name(),
                    secrets=SecretStore(),
                    settings=self.settings)     # lee ajustes vivos
                self._settings = self.settings
            except (ProviderUnavailable, ImportError) as exc:
                raise KokoroUnavailable(str(exc)) from exc
        return self._provider

    def _ensure_publisher(self) -> LevelPublisher:
        if self._publisher is None:
            self._publisher = LevelPublisher()
        return self._publisher

    def _options(self) -> VoiceOptions:
        def num(key: str, default: float, lo: float, hi: float) -> float:
            try:
                value = float(self.settings.get(key))
            except (TypeError, ValueError):
                return default
            return max(lo, min(hi, value))

        voice = str(self.settings.get('edge_voice') or DEFAULT_VOICE).strip()
        volume = num('tts_volume', 1.0, 0.0, 1.0)
        if self.volume_override is not None:
            volume = max(0.0, min(1.0, float(self.volume_override)))
        speed = num('edge_speed', 1.0, 0.5, 2.0)
        if bool(self.settings.get('tts_slow_for_clarity')):
            # Preset "habla clara": 8% mas lento a proposito (inteligibilidad
            # sobre velocidad); nunca baja del minimo del motor.
            speed = max(0.5, round(speed * 0.92, 3))
        return VoiceOptions(
            voice=voice,
            speed=speed,
            pitch=num('edge_pitch', 0.0, -50.0, 50.0),
            volume=volume)

    def _produce(self, provider: TTSProvider, sentences: list,
                 out: 'queue.Queue[Any]') -> None:
        '''Hilo productor: sintetiza en orden y entrega clips (o el error).

        Cada frase lleva reintentos con espera: los titubeos de red de
        edge-tts (TCP/TLS que se corta a ratos) se recuperan aqui y la voz
        NO cambia a la de Windows por un tropiezo de un segundo.
        '''
        try:
            for sentence in sentences:
                if self._stop.is_set():
                    return
                clip = self._synthesize(provider, sentence)
                if not self._put(out, clip):
                    return
        except Exception as exc:       # el reproductor lo relanza con su tipo
            self._put(out, exc)
        finally:
            self._put(out, _DONE)

    def _synthesize(self, provider: TTSProvider, sentence: str) -> AudioClip:
        '''Sintetiza una frase, reintentando hasta 2 veces si la red falla.'''
        delays: tuple = (0.0,) + RETRY_DELAYS_S
        last: Optional[Exception] = None
        for attempt, delay in enumerate(delays):
            if attempt and self._stop.wait(delay):
                raise ProviderUnavailable('voz detenida: no se reintenta')
            try:
                return provider.synthesize(sentence, self._options())
            except ProviderUnavailable as exc:
                last = exc
                message = str(exc).lower()
                retriable = any(token in message for token in _RETRIABLE)
                if not retriable or attempt == len(delays) - 1:
                    if isinstance(provider, EdgeTTSProvider):
                        return self._synthesize_with_piper(sentence, exc)
                    raise
                log.warning('edge: la frase fallo (%s); reintento %d de %d',
                            str(exc).strip()[:110], attempt,
                            len(RETRY_DELAYS_S))
        raise last if last else ProviderUnavailable('sintesis sin resultado')

    def _synthesize_with_piper(self, sentence: str,
                               edge_error: ProviderUnavailable) -> AudioClip:
        if self._fallback_provider is None:
            self._fallback_provider = PiperProvider(settings=self.settings)
        try:
            log.warning('edge-tts fallo; probando Piper sin conexion: %s',
                        str(edge_error)[:120])
            return self._fallback_provider.synthesize(sentence, self._options())
        except ProviderUnavailable as piper_error:
            raise ProviderUnavailable(
                'edge-tts y Piper no estan disponibles: %s; %s'
                % (edge_error, piper_error)) from edge_error

    def _put(self, out: 'queue.Queue[Any]', item: Any) -> bool:
        while not self._stop.is_set():
            try:
                out.put(item, timeout=0.1)
                return True
            except queue.Full:
                continue
        return False

    @staticmethod
    def _drain(out: 'queue.Queue[Any]') -> None:
        while True:
            try:
                out.get_nowait()
            except queue.Empty:
                return

    def _play_clips(self, out: 'queue.Queue[Any]', publisher: LevelPublisher,
                    stop: threading.Event) -> None:
        '''Reproduce los clips en un unico stream y publica el FFT en vivo.'''
        import numpy as np
        import sounddevice as sd

        volume = self._options().volume
        stream: Any = None
        window = np.zeros(FFT_SIZE, dtype=np.int16)
        try:
            while not stop.is_set():
                try:
                    item = out.get(timeout=0.1)
                except queue.Empty:
                    if stream is not None:      # esperando la siguiente frase
                        publisher.levels(self._analyzer.analyze(window[:0], 24000))
                    continue
                if item is _DONE:
                    break
                if isinstance(item, Exception):
                    if stream is None:          # nada sono todavia: fallback
                        if isinstance(item, ProviderUnavailable):
                            raise KokoroUnavailable(str(item)) from item
                        raise item
                    remaining = ' '.join(
                        self._sentences[self._completed_sentences:])
                    if remaining:
                        raise SpeechContinuationError(
                            'la sintesis fallo durante la respuesta: %s' % item,
                            remaining) from item
                    log.warning('sintesis fallo tras terminar la respuesta: %s',
                                item)
                    break
                clip: AudioClip = item
                if stream is None:
                    stream = self._stream = sd.OutputStream(
                        samplerate=clip.sample_rate, channels=1, dtype='int16')
                    stream.start()
                block = max(1, int(clip.sample_rate * BLOCK_S))
                pcm = (clip.pcm.astype(np.float32) * volume).astype(np.int16)
                for lo in range(0, len(pcm), block):
                    if stop.is_set():
                        return
                    chunk = pcm[lo:lo + block]
                    stream.write(chunk)
                    window = np.concatenate((window, chunk))[-FFT_SIZE:]
                    publisher.levels(self._analyzer.analyze(window, clip.sample_rate))
                gap = np.zeros(int(clip.sample_rate * SENTENCE_GAP_S), dtype=np.int16)
                for lo in range(0, len(gap), block):
                    stream.write(gap[lo:lo + block])
                    publisher.levels(self._analyzer.analyze(gap[:0], clip.sample_rate))
                self._completed_sentences += 1
        finally:
            self._stream = None
            if stream is not None:
                try:
                    stream.stop()
                    stream.close()
                except Exception:               # pragma: no cover
                    pass
            self._analyzer.reset()
