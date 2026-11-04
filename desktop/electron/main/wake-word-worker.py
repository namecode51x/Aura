"""Bridge the existing offline Vosk listener to the Electron main process."""

from __future__ import annotations

import json
import math
import signal
import struct
import sys
import threading
import time
from pathlib import Path

if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
    repository = Path(sys._MEIPASS)
else:
    repository = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(repository))

from aura.wake_word import WakeWordListener  # noqa: E402

if sys.stdout is not None:
    sys.stdout.reconfigure(encoding="utf-8")


def send(message: dict[str, object]) -> None:
    with output_lock:
        sys.stdout.write(json.dumps(message, ensure_ascii=False) + "\n")
        sys.stdout.flush()


output_lock = threading.Lock()


class ElectronWakeWordListener(WakeWordListener):
    def __init__(self, *args, on_audio_level, **kwargs):
        super().__init__(*args, **kwargs)
        self._electron_audio_level = on_audio_level
        self._electron_last_level_at = 0.0

    def _audio_callback(self, indata, frames, time_info, status) -> None:
        now = time.monotonic()
        if now - self._electron_last_level_at >= 0.08:
            self._electron_last_level_at = now
            audio = bytes(indata)
            sample_count = len(audio) // 2
            if sample_count:
                samples = struct.unpack(f"<{sample_count}h", audio[:sample_count * 2])
                rms = math.sqrt(sum(sample * sample for sample in samples) / sample_count)
                try:
                    self._electron_audio_level(min(1.0, rms / 12000.0))
                except Exception:
                    sys.stderr.write("Audio meter callback failed.\n")
        super()._audio_callback(indata, frames, time_info, status)


def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] == "--list-devices":
        try:
            from aura import audio_input
            send({"type": "devices", "devices": audio_input.list_inputs()})
            return 0
        except Exception as exc:
            send({"type": "error", "message": f"No pude consultar los micrófonos: {exc}"})
            return 1
    if len(sys.argv) < 2:
        send({"type": "error", "message": "No se indicó la ruta del modelo de voz."})
        return 2

    stopped = threading.Event()
    def report_error(message: str) -> None:
        send({"type": "error", "message": message})
        stopped.set()

    wake_word = sys.argv[3] if len(sys.argv) > 3 else "Aura"
    listener = ElectronWakeWordListener(
        Path(sys.argv[1]),
        on_command=lambda text: send({"type": "command", "text": text}),
        on_error=report_error,
        on_ready=lambda: send({"type": "ready", "message": f"Escuchando «{wake_word}» localmente."}),
        on_audio_level=lambda level: send({"type": "audio-level", "level": level}),
        on_partial=lambda text: send({"type": "partial", "text": text}),
        device_hint=sys.argv[2] if len(sys.argv) > 2 else "",
        wake_word=wake_word,
        speaker_model_path=Path(sys.argv[4]) if len(sys.argv) > 4 and sys.argv[4] else None,
        on_utterance=lambda text, embedding, frames: send({
            "type": "command", "text": text, "embedding": embedding, "frames": frames,
        }),
        on_voice_sample=lambda embedding, frames: send({
            "type": "voice-sample", "embedding": embedding, "frames": frames,
        }),
        on_voice_verification=lambda text, embedding, frames: send({
            "type": "voice-verification", "text": text,
            "embedding": embedding, "frames": frames,
        }),
        on_speaker_model=lambda available, message: send({
            "type": "speaker-model", "available": available, "message": message,
        }),
    )

    def request_stop(*_args: object) -> None:
        stopped.set()

    signal.signal(signal.SIGINT, request_stop)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, request_stop)

    def read_parent_commands() -> None:
        for line in sys.stdin:
            command = line.strip()
            if command == "stop":
                stopped.set()
                return
            if command == "pause":
                listener.pause()
            elif command == "resume":
                listener.resume()
            elif command == "voice-enroll":
                listener.begin_voice_enrollment()
            elif command == "voice-verify":
                listener.begin_voice_verification()
            elif command == "voice-cancel":
                listener.cancel_voice_operation()

    threading.Thread(target=read_parent_commands, name="electron-parent", daemon=True).start()
    listener.start()
    try:
        while not stopped.wait(0.2):
            pass
    finally:
        listener.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
