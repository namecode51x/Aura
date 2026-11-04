"""Stream Windows media-session metadata and execute scoped playback actions."""

from __future__ import annotations

import asyncio
import json
import logging
import sys
import threading
from pathlib import Path

if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
    repository = Path(sys._MEIPASS)
else:
    repository = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(repository))
sys.stdout = sys.stderr

from aura import mediasess  # noqa: E402

output = sys.__stdout__
output_lock = threading.Lock()


def emit(event: dict[str, object]) -> None:
    if output is None:
        return
    with output_lock:
        output.write(json.dumps(event, ensure_ascii=False) + "\n")
        output.flush()


async def main() -> int:
    if mediasess._Manager is None:
        emit({
            "type": "media-error",
            "message": "El servicio multimedia de Windows no está disponible.",
        })

    stopped = asyncio.Event()

    async def read_commands() -> None:
        while not stopped.is_set():
            line = await asyncio.to_thread(sys.stdin.readline)
            if not line:
                stopped.set()
                return
            try:
                request = json.loads(line)
            except json.JSONDecodeError:
                logging.warning("Invalid media-worker request.")
                continue
            if not isinstance(request, dict):
                continue
            if request.get("type") == "stop":
                stopped.set()
                return
            if request.get("type") != "control":
                continue
            request_id = request.get("id")
            action = request.get("action")
            if type(request_id) is not int or request_id < 1:
                continue
            success = (
                await mediasess.control_current_async(action)
                if isinstance(action, str)
                else False
            )
            emit({
                "type": "media-command-result",
                "id": request_id,
                "success": success,
            })

    async def publish_sessions() -> None:
        while not stopped.is_set():
            snapshot = await mediasess.snapshot_current_async(timeout=1.5)
            emit({"type": "media-state", "media": snapshot})
            try:
                await asyncio.wait_for(stopped.wait(), timeout=1.0)
            except asyncio.TimeoutError:
                pass

    await asyncio.gather(read_commands(), publish_sessions())
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(asyncio.run(main()))
    except KeyboardInterrupt:
        raise SystemExit(0)
