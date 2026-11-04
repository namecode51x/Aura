"""Modo de prueba de escucha: muestra EN PANTALLA lo que Aura oye (2026).

Todo lo que este script imprime es exactamente lo que la escucha local de
Aura (Vosk) recibiría: el dispositivo elegido, el nivel del micrófono en
vivo, y el texto reconocido en tiempo real (parciales y frases finales).

Uso (desde la carpeta del proyecto o la instalación):
    python scripts\\escucha_probe.py                # escucha indefinida
    python scripts\\escucha_probe.py --device "WO Mic"
    python scripts\\escucha_probe.py --segundos 30  # se corta solo

No es un diagnóstico a ciegas: si el micrófono está mudo o Windows apunta
a los altavoces, lo dice en la misma consola.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from aura import audio_input                           # noqa: E402
from aura import config                                # noqa: E402

SAMPLE_RATE = 16000
FALLBACK_RATES = (44100, 48000)
BLOCK_MS = 100
_WAKE_HINT = re.compile(r"\b(?:aura|aurora|laura)\b", re.IGNORECASE)


def _open_stream(sd, device_idx: int):
    """Abre el stream a 16k; si el micro no acepta, prueba 44.1/48k."""
    for rate in (SAMPLE_RATE,) + FALLBACK_RATES:
        blocksize = int(rate * BLOCK_MS / 1000)
        try:
            stream = sd.RawInputStream(
                samplerate=rate, blocksize=blocksize, dtype="int16",
                channels=1, device=device_idx)
            stream.start()
            print(f"[stream] capturando a {rate} Hz "
                  f"(bloques de {BLOCK_MS} ms)")
            return stream, rate
        except Exception as exc:
            print(f"[stream] {rate} Hz no abre en este micro: {exc}")
    raise SystemExit("Ninguna tasa de captura funcionó con ese micrófono.")


def _rms_int16(chunk: bytes) -> int:
    """Nivel del bloque int16 (pico) — '0' aquí significa micro mudo."""
    return audio_input.peak_pcm16(chunk)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Prueba en tiempo real de lo que Aura escucha.")
    parser.add_argument("--device", default="",
                        help="nombre (parcial) del micrófono a usar")
    parser.add_argument("--segundos", type=float, default=0.0,
                        help="duracion maxima; 0 = hasta Ctrl+C")
    args = parser.parse_args()

    print("== Prueba de escucha de Aura (tiempo real) ==")
    device_idx, device_name, why = audio_input.resolve(
        (lambda _k: args.device) if args.device else None)
    if device_idx is None:
        raise SystemExit(f"No hay micrófono real: {why}")
    print(f"[micro] idx={device_idx} «{device_name}» — {why}")

    try:
        from vosk import KaldiRecognizer, Model, SetLogLevel
        import sounddevice as sd
    except ImportError as exc:
        raise SystemExit(
            f"Falta una librería ({exc}). Instala con:\n"
            "  pip install vosk sounddevice\n"
            "y baja el modelo con:\n"
            "  python scripts\\setup_wake_word.py")

    model_path = config.data_dir() / "models" / "vosk-model-small-es-0.42"
    if not model_path.is_dir():
        raise SystemExit(
            f"No está el modelo de voz en {model_path}.\n"
            "Descárgalo con: python scripts\\setup_wake_word.py")

    stream, capture_rate = _open_stream(sd, device_idx)
    model = Model(str(model_path))
    recognizer = KaldiRecognizer(model, SAMPLE_RATE)
    SetLogLevel(-1)
    resample_state = {"position": 0.0, "previous_sample": None}
    last_level = 0.0
    started = time.monotonic()
    print("[listo] Habla; Ctrl+C para terminar. «Aura …» se marca en VERDE.\n")

    try:
        while True:
            if args.segundos > 0 and \
                    time.monotonic() - started > args.segundos:
                print("\n[tiempo agotado]")
                break
            frames = stream.blocksize
            chunk = bytes(stream.read(frames)[0])
            if capture_rate != SAMPLE_RATE:
                chunk = audio_input.resample_pcm16(
                    chunk, capture_rate, SAMPLE_RATE, resample_state)
            level = _rms_int16(chunk)
            if time.monotonic() - last_level >= 2.0:
                last_level = time.monotonic()
                bar = "#" * min(40, level // 200)
                print(f"[nivel] pico int16={level:<6d} {bar}"
                      + ("  (¿micro mudo?)" if level < 40 else ""))
            if recognizer.AcceptWaveform(chunk):
                text = json.loads(recognizer.Result()).get("text", "")
                if text.strip():
                    if _WAKE_HINT.match(text):
                        print(f"   >>> «Aura» detectado: {text!r}")
                    else:
                        print(f"   frase: {text!r}")
            else:
                partial = json.loads(recognizer.PartialResult()) \
                    .get("partial", "")
                if partial.strip():
                    print(f"   … {partial!r}", flush=True)
    except KeyboardInterrupt:
        print("\n[cerrado] prueba terminada.")
    finally:
        stream.stop()
        stream.close()


if __name__ == "__main__":
    main()
