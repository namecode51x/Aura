"""Measure AURA voice latency and idle resource use on Windows.

Examples:
    python scripts\\measure_voice.py --mode ttf
    python scripts\\measure_voice.py --mode e2e
    python scripts\\measure_voice.py --mode process --pid 1234 --seconds 60

The end-to-end mode explicitly opens the microphone and sends the captured
phrase to Groq using the user's own Credential Manager key. Audio is not saved.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from typing import Any


RAM_BUDGET_MB = 80.0
CPU_BUDGET_PERCENT = 1.0


def _provider_and_settings(engine: str | None = None):
    from aura import config
    from aura.secrets import SecretStore
    from aura.tts_provider import make_provider

    settings = config.Settings()
    selected = (engine or settings.get("tts_engine") or "edge").strip().lower()
    if selected not in ("edge", "piper", "elevenlabs", "openai"):
        raise ValueError(
            "El medidor de audio PCM admite edge, piper, elevenlabs u openai.")
    provider = make_provider(selected, secrets=SecretStore(), settings=settings)
    return provider, settings


def _play_and_measure(clip: Any, started_at: float,
                      volume: float) -> float:
    import numpy as np
    import sounddevice as sd

    pcm = np.asarray(clip.pcm, dtype=np.int16)
    pcm = (pcm.astype(np.float32) * max(0.0, min(1.0, volume))).astype(
        np.int16)
    block = max(1, int(clip.sample_rate * 0.02))
    with sd.OutputStream(samplerate=clip.sample_rate, channels=1,
                         dtype="int16") as stream:
        stream.start()
        first = pcm[:block]
        stream.write(first)
        first_audio_ms = (time.perf_counter() - started_at) * 1000
        for offset in range(block, len(pcm), block):
            stream.write(pcm[offset:offset + block])
    return first_audio_ms


def measure_ttf(engine: str | None) -> dict:
    provider, settings = _provider_and_settings(engine)
    started = time.perf_counter()
    try:
        clip = provider.synthesize("Dale, ya estoy aquí.", _voice_options(settings))
        first_audio_ms = _play_and_measure(
            clip, started, float(settings.get("tts_volume", 1.0)))
        return {
            "mode": "tts_first_audio",
            "engine": provider.name,
            "time_to_first_audio_ms": round(first_audio_ms, 1),
            "clip_seconds": round(clip.seconds, 3),
            "measurement": "first PCM block accepted by the Windows output stream",
        }
    finally:
        provider.close()


def measure_e2e(engine: str | None) -> dict:
    from aura.secrets import SecretStore
    from aura.stt import STTListener

    provider, settings = _provider_and_settings(engine)
    listener = STTListener(backend="groq", secrets=SecretStore())
    try:
        input("Pulsa Enter y di una frase breve cuando el micrófono se active: ")
        started = time.perf_counter()
        transcript = listener.listen_once(timeout=30, phrase_timeout=8)
        transcript_ms = (time.perf_counter() - started) * 1000
        clip = provider.synthesize("Dale, te escuché.", _voice_options(settings))
        first_audio_ms = _play_and_measure(
            clip, started, float(settings.get("tts_volume", 1.0)))
        return {
            "mode": "voice_in_to_first_voice_out",
            "engine": provider.name,
            "stt_to_text_ms": round(transcript_ms, 1),
            "voice_in_to_first_audio_ms": round(first_audio_ms, 1),
            "transcription_characters": len(transcript),
            "audio_seconds": round(clip.seconds, 3),
        }
    finally:
        provider.close()


def _process_sample(pid: int) -> dict:
    command = (
        "$target = Get-Process -Id {0} -ErrorAction Stop; "
        "[ordered]@{{ working_set_bytes = $target.WorkingSet64; "
        "private_bytes = $target.PrivateMemorySize64; "
        "cpu_seconds = $target.TotalProcessorTime.TotalSeconds }} | "
        "ConvertTo-Json -Compress"
    ).format(pid)
    result = subprocess.run(
        ["powershell", "-NoProfile", "-Command", command],
        capture_output=True, text=True, timeout=15, check=True)
    return json.loads(result.stdout)


def measure_process(pid: int, seconds: int) -> dict:
    first = _process_sample(pid)
    time.sleep(seconds)
    last = _process_sample(pid)
    cpu_delta = max(0.0, float(last["cpu_seconds"])
                    - float(first["cpu_seconds"]))
    cpu_pct = 100.0 * cpu_delta / seconds
    working_set_mb = float(last["working_set_bytes"]) / (1024 * 1024)
    private_mb = float(last["private_bytes"]) / (1024 * 1024)
    report = {
        "mode": "process_idle",
        "pid": pid,
        "window_seconds": seconds,
        "working_set_mb": round(working_set_mb, 2),
        "private_mb": round(private_mb, 2),
        "cpu_seconds": round(cpu_delta, 3),
        "cpu_percent_one_core": round(cpu_pct, 2),
        "warnings": [],
    }
    if working_set_mb > RAM_BUDGET_MB:
        report["warnings"].append(
            f"RAM supera el presupuesto de {RAM_BUDGET_MB:.0f} MB.")
    if cpu_pct > CPU_BUDGET_PERCENT:
        report["warnings"].append(
            f"CPU supera el presupuesto de {CPU_BUDGET_PERCENT:.1f}% de un núcleo.")
    return report


def _voice_options(settings):
    from aura.tts_provider import VoiceOptions

    return VoiceOptions(
        voice=str(settings.get("edge_voice") or ""),
        speed=float(settings.get("edge_speed", 1.0)),
        pitch=float(settings.get("edge_pitch", 0.0)),
        volume=float(settings.get("tts_volume", 1.0)))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("ttf", "e2e", "process"),
                        required=True)
    parser.add_argument("--engine", choices=("edge", "piper", "elevenlabs",
                                             "openai"))
    parser.add_argument("--pid", type=int)
    parser.add_argument("--seconds", type=int, default=60)
    args = parser.parse_args()
    try:
        if args.mode == "process":
            if not args.pid or args.seconds < 1:
                parser.error("process requiere --pid y --seconds >= 1")
            result = measure_process(args.pid, args.seconds)
        elif args.mode == "e2e":
            result = measure_e2e(args.engine)
        else:
            result = measure_ttf(args.engine)
    except Exception as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
