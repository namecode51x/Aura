"""Kokoro voice engine (opt-in): local ONNX synthesis for AURA.

Duck-type compatible with the pyttsx3/SAPI engine used by SpeechWorker
(`say` / `runAndWait` / `stop`). All heavy imports (kokoro_onnx, misaki)
and the ONNX session load happen inside the TTS worker thread on the
first phrase; the whole engine object is discarded afterwards by
SpeechWorker's idle release, so idle RAM stays at the light footprint.

Honest contract:
    - missing pip deps or missing model files -> KokoroUnavailable with
      the exact fix instructions. SpeechWorker logs it, pings the app
      once (`on_fallback`) and speaks that phrase with the SAPI voice
      instead of going silent.
    - unknown voice name -> KokoroUnavailable listing the es voices that
      actually exist.
    - stop() cuts audio within ~0.2 s (chunked blocking writes), no
      cross-thread tricks beyond the stop flag.

Models (installed by scripts/setup_kokoro.py):
    <data>/models/kokoro/kokoro-v1.0.onnx   (~310 MB)
    <data>/models/kokoro/voices-v1.0.bin    (~27 MB)
Sample output: mono int16 at 24000 Hz.
"""

from __future__ import annotations

import logging
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional

from aura import config

log = logging.getLogger("aura.kokoro")

DEFAULT_VOICE = "ef_dora"        # Spanish female; also em_alex, em_santa
MODEL_FILE = "kokoro-v1.0.onnx"
VOICES_FILE = "voices-v1.0.bin"
SAMPLE_RATE = 24000
PLAY_CHUNK_FRAMES = SAMPLE_RATE // 5   # 0.2 s per blocking write


class KokoroUnavailable(RuntimeError):
    """Kokoro cannot speak right now; message is the honest user copy."""


def model_dir(override: Optional[Path] = None) -> Path:
    if override is not None:
        return Path(override)
    return config.data_dir() / "models" / "kokoro"


def models_present(root: Optional[Path] = None) -> bool:
    root = model_dir(root)
    return (root / MODEL_FILE).is_file() and (root / VOICES_FILE).is_file()


def deps_present() -> bool:
    for name in ("kokoro_onnx", "misaki", "phonemizer"):
        try:
            __import__(name)
        except Exception:
            return False
    return True


def spanish_voices(kokoro: Any) -> list[str]:
    try:
        names = kokoro.get_voices()
    except Exception:
        return []
    return [n for n in names if n.split("_")[0] in ("ef", "em")]


def setup_instructions() -> str:
    parts = []
    if not deps_present():
        parts.append("pip de Kokoro "
                     "(python scripts\\setup_kokoro.py --install-deps)")
    if not models_present():
        parts.append("descarga del modelo "
                     "(python scripts\\setup_kokoro.py)")
    return "; ".join(parts) or "nada"


class KokoroEngine:
    """One engine per utterance-session; loaded lazily, freed on idle."""

    def __init__(self, settings: Any,
                 model_root: Optional[Path] = None,
                 player: Optional[Callable[..., None]] = None) -> None:
        self.settings = settings
        self._root = model_dir(model_root)
        self._kokoro: Any = None
        self._g2p: Any = None
        self._text: str = ""
        self._stop = threading.Event()
        self._stream: Any = None
        self._player = player or self._sounddevice_play

    # -- duck API used by SpeechWorker ----------------------------------------
    def say(self, text: str) -> None:
        self._text = (text or "").strip()

    def runAndWait(self) -> None:
        text, self._text = self._text, ""
        if not text:
            return
        self._stop.clear()
        self._ensure_loaded()
        # settings are read per phrase so edits apply without a rebuild
        voice_name = (self.settings.get("kokoro_voice")
                      or DEFAULT_VOICE).strip()
        try:
            speed = float(self.settings.get("kokoro_speed") or 1.0)
        except (TypeError, ValueError):
            speed = 1.0
        speed = min(2.0, max(0.5, speed))
        if bool(self.settings.get("tts_slow_for_clarity")):
            # Preset "habla clara": un pelin mas lento (inteligibilidad).
            speed = max(0.5, min(2.0, round(speed * 0.92, 3)))
        try:
            volume = max(0.0, min(1.0,
                                  float(self.settings.get("tts_volume")
                                        or 1.0)))
        except (TypeError, ValueError):
            volume = 1.0
        phonemes, _ = self._g2p(text)
        if not (phonemes or "").strip():
            raise KokoroUnavailable(
                "la frase no produjo fonemas (espeak); no la diga en voz "
                "alta con ese texto")
        try:
            samples, sample_rate = self._kokoro.create(
                phonemes, voice_name, is_phonemes=True, speed=speed)
        except ValueError as exc:
            raise KokoroUnavailable(
                f"voz «{voice_name}» invalida o sintesis vacia: {exc}; "
                f"voces es: {', '.join(spanish_voices(self._kokoro)) or '?'}")
        pcm = _to_int16_pcm(samples, volume)
        log.info("kokoro synth ok: %.1f s audio, %d Hz, voz %s, speed %.2f",
                 len(pcm) / max(1, sample_rate), sample_rate, voice_name,
                 speed)
        try:
            self._player(pcm, sample_rate, self._stop)
        except KokoroUnavailable:
            raise
        except Exception as exc:
            raise KokoroUnavailable(
                f"no pude reproducir el audio: {exc}")

    def stop(self) -> None:
        self._stop.set()
        stream = self._stream
        if stream is not None:
            try:
                stream.stop()
            except Exception:                       # pragma: no cover
                log.debug("kokoro stream stop ignored", exc_info=True)

    def release(self) -> None:
        """Drop the ONNX session + G2P so RAM returns to baseline."""
        self._kokoro = None
        self._g2p = None
        import gc

        gc.collect()
        self._trim_working_set()
        log.info("kokoro engine released")

    @staticmethod
    def _trim_working_set() -> None:
        """Tell Windows we just freed ~400 MB of transient model memory.

        onnxruntime/numpy keep DLL pages and arena bits counted in the
        working set after being freed; this returns them to the OS so the
        idle RAM stays under the light budget. Private committed memory
        keeps a small residual (~tens of MB) until the process exits;
        documented in the README instead of pretending it is zero.
        """
        try:
            import win32api
            import win32process

            win32process.SetProcessWorkingSetSize(
                win32api.GetCurrentProcess(), -1, -1)
        except ImportError:                     # pragma: no cover
            try:
                import ctypes

                ctypes.windll.kernel32.SetProcessWorkingSetSize(
                    ctypes.c_void_p(-1), 4294967295, 4294967295)
            except Exception:
                log.debug("working set trim failed", exc_info=True)
        except Exception:                       # pragma: no cover
            log.debug("working set trim skipped", exc_info=True)
            log.debug("working set trim skipped (non-windows?)",
                      exc_info=True)

    # -- internals ---------------------------------------------------------------
    def _ensure_loaded(self) -> None:
        if self._kokoro is not None and self._g2p is not None:
            return
        if not models_present(self._root):
            raise KokoroUnavailable(
                "el modelo de Kokoro no esta descargado aun: corre "
                "scripts\\setup_kokoro.py y luego hablame de nuevo "
                "(mientras tanto hablo con la voz de Windows)")
        if not deps_present():
            raise KokoroUnavailable(
                "faltan los paquetes de Kokoro: corre "
                "scripts\\setup_kokoro.py --install-deps")
        try:
            from kokoro_onnx import Kokoro
            from misaki.espeak import EspeakG2P

            self._g2p = EspeakG2P(language="es")
            self._kokoro = Kokoro(str(self._root / MODEL_FILE),
                                  str(self._root / VOICES_FILE))
            log.info("kokoro loaded (es voices available: %s)",
                     ", ".join(spanish_voices(self._kokoro)))
        except Exception as exc:
            raise KokoroUnavailable(
                f"no pude cargar el motor de Kokoro: {exc}")

    def _sounddevice_play(self, pcm, sample_rate: int,
                          stop_flag: threading.Event) -> None:
        """Blocking chunked playback; stop_flag interrupts within ~0.2 s.

        Cada ventana de ~43 ms se pasa por el AudioAnalyzer (FFT real) y sus
        niveles viajan por UDP al overlay: la animacion de la aura reacciona
        a la voz de Kokoro igual que con la voz edge. Si el overlay no esta,
        los paquetes se descartan solos (UDP sin conexion) y no cuesta nada.
        """
        try:
            import sounddevice as sd

            stream = self._stream = sd.OutputStream(
                samplerate=sample_rate, channels=1, dtype="int16",
                blocksize=PLAY_CHUNK_FRAMES)
            analyzer, publisher = _voice_feed()
            stream.start()
            try:
                publisher.speaking(True)
                for lo in range(0, len(pcm), PLAY_CHUNK_FRAMES):
                    if stop_flag.is_set():
                        log.info("kokoro playback cut by stop")
                        return
                    chunk = pcm[lo:lo + PLAY_CHUNK_FRAMES]
                    _feed_chunk(analyzer, publisher, chunk, sample_rate,
                                stop_flag)
                    stream.write(chunk)
            finally:
                publisher.speaking(False)
                analyzer.reset()
                try:
                    stream.stop()
                    stream.close()
                except Exception:                   # pragma: no cover
                    pass
                self._stream = None
        except KokoroUnavailable:
            raise
        except Exception as exc:
            raise KokoroUnavailable(
                f"no pude reproducir el audio (sounddevice): {exc}")


# -- puente con el overlay (aura.audio_analyzer: FFT + UDP) -------------------
_VOICE_FEED: dict | None = None


def _voice_feed():
    """(analyzer, publisher) perezoso: JSON/UDP puros, sin deps pesadas.

    Singleton del proceso: SpeechWorker recrea el engine por reposo, pero
    el socket UDP y el suavizado del analyzer conviene que vivan encima.
    """
    global _VOICE_FEED
    if _VOICE_FEED is None:
        from aura.audio_analyzer import AudioAnalyzer, LevelPublisher

        _VOICE_FEED = {"analyzer": AudioAnalyzer(bands=7),
                       "publisher": LevelPublisher()}
    return _VOICE_FEED["analyzer"], _VOICE_FEED["publisher"]


def _feed_chunk(analyzer, publisher, chunk, sample_rate: int,
                stop_flag: threading.Event) -> None:
    """Ventanas de FFT_SIZE (~43 ms) -> niveles UDP; errores silenciosos
    (el overlay es cosmético: si falla, la voz sigue igual)."""
    try:
        from aura.audio_analyzer import FFT_SIZE

        step = FFT_SIZE // 2
        n = len(chunk)
        if n <= step:
            publisher.levels(analyzer.analyze(chunk, sample_rate))
            return
        pos = step
        while pos <= n and not stop_flag.is_set():
            window = chunk[max(0, pos - FFT_SIZE):pos]
            if len(window) >= FFT_SIZE // 2:
                publisher.levels(analyzer.analyze(window, sample_rate))
            pos += step
    except Exception:                           # pragma: no cover
        pass


def _to_int16_pcm(samples, volume: float) -> Any:
    """float [-1,1] -> numpy int16 (24 kHz mono). numpy is a kokoro-onnx
    dependency, so it is always present in kokoro mode."""
    try:
        import numpy as np
    except ImportError as exc:                      # pragma: no cover
        raise KokoroUnavailable(
            "numpy no esta disponible; reinstala los deps de Kokoro "
            "(scripts\\setup_kokoro.py --install-deps)") from exc
    data = np.array(list(samples), dtype=np.float32)
    np.clip(data, -1.0, 1.0, out=data)
    return (data * (volume * 32767.0)).astype(np.int16)
