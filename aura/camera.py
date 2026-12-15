"""Ojos de Aura: cámara local, detección de rostros y señales de gesto.

Tony Stark tiene JARVIS mirando la habitación; Aura te mira SOLO si le
das permiso (`vision_enabled` en ajustes, desactivado por defecto) y
todo queda EN TU EQUIPO:

  - Captura: MediaFrameReader de Windows (winsdk, ya es dependencia),
    solo video, sin audio. Ningún frame se guarda ni sale a la red:
    vive en memoria el tiempo de calcular señales y muere.
  - Rostros: FaceDetector de Windows (local, sin nube). Solo cuenta y
    posición; no identifica a nadie ni calcula mirada.
  - Movimiento: numpy sobre frames reducidos (diferencia de grises).
  - Los gestos los interpreta aura.gestures (puro y testeado).

Señales que emite al app (callback on_event(kind, payload)):
  - "gesture":  swipe_left / swipe_right / wave.
  - "presence": True (llegaste) / False (te fuiste >20 s).
  - "error":    fallo honesto de la cámara; la sesión se apaga sola.
"""

from __future__ import annotations

import asyncio
import threading
from dataclasses import dataclass

import numpy as np

from aura.gestures import GestureEngine

PRESENCE_ABSENT_SECONDS = 20.0
MOTION_THRESHOLD = 18
MIN_MOTION_PIXELS = 40
FRAME_INTERVAL = 0.12
FACE_INTERVAL = 1.0

GESTURE_TO_COMMAND = {
    "swipe_right": "focus_next",
    "swipe_left": "focus_prev",
    "wave": "dismiss_panels",
}


@dataclass
class Motion:
    energy: float
    cx: float | None
    cy: float | None


def gray_from_bgra(data: bytes, width: int, height: int,
                   step: int = 2) -> np.ndarray:
    """BGRA crudo -> grises reducido (numpy puro)."""
    frame = np.frombuffer(bytes(data), dtype=np.uint8)
    expected = width * height * 4
    if frame.size < expected:
        raise ValueError("frame incompleto")
    frame = frame[:expected].reshape(height, width, 4)
    rows = height // step * step
    cols = width // step * step
    return frame[:rows:step, :cols:step, 1].astype(np.uint8)


def motion_of(gray_now, gray_prev, *, threshold: int = MOTION_THRESHOLD,
              min_pixels: int = MIN_MOTION_PIXELS) -> Motion:
    """Diferencia de frames -> (energía, centroide_x, centroide_y).

    Coordenadas normalizadas 0..1; sin movimiento real devuelve
    energía 0 y centroide None (honesto, no inventa posición).
    """
    if (gray_now is None or gray_prev is None
            or gray_now.shape != gray_prev.shape or gray_now.size == 0):
        return Motion(0.0, None, None)
    diff = (np.abs(gray_now.astype(np.int16)
                   - gray_prev.astype(np.int16)) > threshold)
    count = int(diff.sum())
    if count < min_pixels:
        return Motion(0.0, None, None)
    ys, xs = np.nonzero(diff)
    height, width = diff.shape
    return Motion(
        energy=count / diff.size,
        cx=float(xs.mean()) / max(1, width - 1),
        cy=float(ys.mean()) / max(1, height - 1),
    )


def face_side(face_cx: float) -> str:
    """Posición horizontal del rostro -> etiqueta humana."""
    if face_cx < 0.4:
        return "a la izquierda"
    if face_cx > 0.6:
        return "a la derecha"
    return "al centro"


def _bgra_bytes(bitmap) -> bytes:
    """SoftwareBitmap WinRT -> BGRA crudo (solo memoria, nunca disco)."""
    from winsdk.windows.graphics.imaging import BitmapPixelFormat
    from winsdk.windows.storage.streams import Buffer, DataReader
    if bitmap.bitmap_pixel_format != BitmapPixelFormat.BGRA8:
        from winsdk.windows.graphics.imaging import SoftwareBitmap
        bitmap = SoftwareBitmap.convert(bitmap, BitmapPixelFormat.BGRA8)
    size = bitmap.pixel_width * bitmap.pixel_height * 4
    buffer = Buffer(size)
    bitmap.copy_to_buffer(buffer)
    reader = DataReader.from_buffer(buffer)
    return bytes(reader.read_bytes(size))


async def _detect_faces(bitmap) -> list[tuple[float, float]]:
    """FaceDetector local -> centros normalizados (cx, cy); [] si falla."""
    from winsdk.windows.graphics.imaging import (BitmapPixelFormat,
                                                 SoftwareBitmap)
    from winsdk.windows.media.faceanalysis import FaceDetector
    try:
        detector = FaceDetector()
        formats = FaceDetector.get_supported_bitmap_pixel_formats()
        target = bitmap
        if bitmap.bitmap_pixel_format not in formats:
            fmt = formats[0] if len(formats) else BitmapPixelFormat.GRAY8
            target = SoftwareBitmap.convert(bitmap, fmt)
        faces = await detector.detect_faces_async(target)
        width = max(1, bitmap.pixel_width)
        height = max(1, bitmap.pixel_height)
        return [((face.face_box.x + face.face_box.width / 2.0) / width,
                 (face.face_box.y + face.face_box.height / 2.0) / height)
                for face in faces]
    except Exception:
        return []


def _capture_settings():
    from winsdk.windows.media.capture import (MediaCaptureInitializationSettings,
                                              MediaCategory,
                                              StreamingCaptureMode)
    settings = MediaCaptureInitializationSettings()
    settings.streaming_capture_mode = StreamingCaptureMode.VIDEO
    settings.media_category = MediaCategory.VIDEO
    return settings


class VisionSession:
    """Cámara en un hilo con su propio bucle asyncio (patrón mediasess).

    start(on_event) devuelve la sesión o None si winsdk no está; todo
    fallo llega como evento "error" y la sesión se apaga sola.
    """

    def __init__(self, on_event) -> None:
        self._on_event = on_event
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @classmethod
    def start(cls, on_event) -> "VisionSession | None":
        try:
            import winsdk.windows.media.capture  # noqa: F401
        except Exception:
            return None
        session = cls(on_event)
        session._thread = threading.Thread(
            target=session._run, daemon=True, name="aura-vision")
        session._thread.start()
        return session

    def stop(self) -> None:
        self._stop.set()

    def _emit(self, kind: str, payload) -> None:
        try:
            self._on_event(kind, payload)
        except Exception:
            pass

    def _run(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._loop())
        except Exception as exc:
            self._emit("error", f"cámara detenida: {exc}")
        finally:
            loop.close()

    async def _loop(self) -> None:
        from winsdk.windows.media.capture import MediaCapture
        from winsdk.windows.media.capture.frames import MediaFrameReader

        capture = MediaCapture()
        await capture.initialize_async(_capture_settings())
        reader = await capture.create_frame_reader_async()
        queue: asyncio.Queue = asyncio.Queue(maxsize=2)
        loop = asyncio.get_running_loop()

        def enqueue(item) -> None:
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            queue.put_nowait(item)

        def on_frame(_sender, args) -> None:
            if self._stop.is_set():
                return
            try:
                frame = args.frame_reference.acquire_latest_frame()
                bitmap = frame.software_bitmap
                if bitmap is None:
                    return
                now = loop.time()
                if now - state["last_frame"] < FRAME_INTERVAL:
                    return
                state["last_frame"] = now
                loop.call_soon_threadsafe(enqueue, (
                    now, _bgra_bytes(bitmap), bitmap.pixel_width,
                    bitmap.pixel_height, bitmap))
            except Exception:
                pass

        state: dict = {"last_frame": 0.0, "gray": None, "faces": [],
                       "last_face": 0.0, "last_seen": 0.0,
                       "present_emitted": False}
        engine = GestureEngine()
        reader.frame_arrived += on_frame
        await reader.start_async()
        try:
            while not self._stop.is_set():
                try:
                    item = await asyncio.wait_for(queue.get(), 0.5)
                except asyncio.TimeoutError:
                    continue
                now, data, width, height, bitmap = item
                gray = gray_from_bgra(data, width, height)
                motion = motion_of(gray, state["gray"])
                state["gray"] = gray
                if now - state["last_face"] >= FACE_INTERVAL:
                    state["last_face"] = now
                    state["faces"] = await _detect_faces(bitmap)
                face_count = len(state["faces"])
                if face_count > 0:
                    state["last_seen"] = now
                    if not state["present_emitted"]:
                        state["present_emitted"] = True
                        self._emit("presence", True)
                elif (state["present_emitted"]
                        and now - state["last_seen"]
                        > PRESENCE_ABSENT_SECONDS):
                    state["present_emitted"] = False
                    self._emit("presence", False)
                gesture = engine.update(now, face_count, motion.cx,
                                        motion.energy)
                if gesture is not None:
                    self._emit("gesture", gesture)
        finally:
            try:
                await reader.stop_async()
            except Exception:
                pass
            capture.close()


async def snapshot(max_seconds: float = 2.5) -> dict:
    """Una mirada única a la cámara: rostros y movimiento, luego cierra.

    Para la skill camera_vision: abre, mira ~2 s y libera la cámara.
    Devuelve un dict honesto; lanza excepción si la cámara no abre.
    """
    from winsdk.windows.media.capture import MediaCapture
    from winsdk.windows.media.capture.frames import MediaFrameReader

    capture = MediaCapture()
    await capture.initialize_async(_capture_settings())
    reader = await capture.create_frame_reader_async()
    state: dict = {"last_frame": 0.0, "gray": None, "faces": [],
                   "last_face": 0.0, "energy": 0.0, "frames": 0}
    loop = asyncio.get_running_loop()
    deadline = loop.time() + max(0.5, max_seconds)
    queue: asyncio.Queue = asyncio.Queue(maxsize=2)

    def enqueue(item) -> None:
        if queue.full():
            try:
                queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
        queue.put_nowait(item)

    def on_frame(_sender, args) -> None:
        try:
            frame = args.frame_reference.acquire_latest_frame()
            bitmap = frame.software_bitmap
            if bitmap is None:
                return
            now = loop.time()
            if now - state["last_frame"] < FRAME_INTERVAL:
                return
            state["last_frame"] = now
            loop.call_soon_threadsafe(enqueue, (
                now, _bgra_bytes(bitmap), bitmap.pixel_width,
                bitmap.pixel_height, bitmap))
        except Exception:
            pass

    reader.frame_arrived += on_frame
    await reader.start_async()
    try:
        while loop.time() < deadline and state["frames"] < 12:
            try:
                item = await asyncio.wait_for(queue.get(), 0.5)
            except asyncio.TimeoutError:
                continue
            now, data, width, height, bitmap = item
            gray = gray_from_bgra(data, width, height)
            motion = motion_of(gray, state["gray"])
            state["gray"] = gray
            state["energy"] = max(state["energy"], motion.energy)
            state["frames"] += 1
            if now - state["last_face"] >= FACE_INTERVAL:
                state["last_face"] = now
                state["faces"] = await _detect_faces(bitmap)
    finally:
        try:
            await reader.stop_async()
        except Exception:
            pass
        capture.close()
    faces = state["faces"]
    return {
        "face_count": len(faces),
        "side": face_side(faces[0][0]) if faces else "",
        "motion_energy": round(state["energy"], 4),
        "frames": state["frames"],
    }
