"""Visión de la pantalla de AURA: captura + carpeta de cambios + vigía.

Reglas honestas:
    - Captura la pantalla principal con PIL ImageGrab (sin deps nuevas:
      Pillow ya esta en requirements).
    - La imagen viaja al proveedor de IA SOLO cuando el usuario pide
      descripla ('mira mi pantalla') o cuando el modo vigia detecta un
      cambio de verdad con el permiso dado.
    - El modo vigia NO gasta LLM en cada tic: compara la pantalla a escala
      mini (96x60 en grises) y solo llama al cerebro cuando cambio algo
      real (umbral de diferencia media).

Todo en hilos daemon: nunca bloquea el UI ni la voz.
"""

from __future__ import annotations

import base64
import logging
import threading

log = logging.getLogger("aura.screen")

MAX_WIDTH = 1280            # px ancho de la captura enviada (dato razonable)
JPEG_QUALITY = 70
DIFF_SIZE = (96, 60)        # mini pantalla para el diff
DIFF_THRESHOLD = 10.0       # media abs de diferencia 0-255


class ScreenUnavailable(RuntimeError):
    """La captura fallo: mensaje honesto para el usuario."""


def capture(max_width: int = MAX_WIDTH, jpeg_quality: int = JPEG_QUALITY
            ) -> bytes:
    """Captura la pantalla principal -> JPEG bytes.

    Levanta ScreenUnavailable con copia honesta si Windows no deja (
    sesion bloqueada, RDP, etc.). El proceso llama DPI-aware: los px que
    devuelve PIL son fisicos y ahi va la pantalla entera.
    """
    try:
        from PIL import ImageGrab

        shot = ImageGrab.grab()
    except Exception as exc:
        raise ScreenUnavailable(
            f"Windows no dejo capturar la pantalla ahora: {exc}") from exc
    if shot.width > max_width:
        scale = max_width / float(shot.width)
        shot = shot.resize((max_width, round(shot.height * scale)))
    try:
        import io

        buf = io.BytesIO()
        shot.convert("RGB").save(buf, format="JPEG", quality=jpeg_quality)
        return buf.getvalue()
    except Exception as exc:
        raise ScreenUnavailable(
            f"no pude codificar la captura: {exc}") from exc


def to_data_url(jpeg_bytes: bytes) -> str:
    """JPEG bytes -> data URL para el formato image_url de OpenAI."""
    return "data:image/jpeg;base64," + base64.b64encode(jpeg_bytes).decode()


def _gray(jpeg_bytes: bytes):
    from PIL import Image
    import io

    shot = Image.open(io.BytesIO(jpeg_bytes)).convert("L")
    return shot.resize(DIFF_SIZE)


def diff_significant(prev_jpeg: bytes, now_jpeg: bytes,
                     threshold: float = DIFF_THRESHOLD) -> bool:
    """True si la pantalla cambio de verdad (media abs en escala mini).

    Mover el mouse NO dispara el cerebro; abrir una ventana, video o
    cambiar de app SI (that's what reports explicar).
    """
    import numpy as np

    a = np.asarray(_gray(prev_jpeg), dtype=np.int16)
    b = np.asarray(_gray(now_jpeg), dtype=np.int16)
    return float(np.abs(a - b).mean()) >= threshold


class ScreenWatcher:
    """Modo vigia: hilo daemon que mira cada N segundos.

    - Al arrancar describe una vez lo que hay (para que sepas que ve).
    - Despues, solo si cambio significativo, avisa via `on_change`.
    - `stop()` corta el hilo; atexit/shutdown de la app lo llama.
    """

    def __init__(self, seconds: float,
                 on_start, on_change, on_error) -> None:
        self.seconds = max(2.0, float(seconds or 8.0))
        self._on_start = on_start
        self._on_change = on_change
        self._on_error = on_error
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last: bytes | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run,
                                        name="aura-screen-watch",
                                        daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None \
                and self._thread is not threading.current_thread():
            self._thread.join(timeout=self.seconds + 5)

    @property
    def running(self) -> bool:
        return not self._stop.is_set()

    def _run(self) -> None:
        try:
            first = capture()
        except ScreenUnavailable as exc:
            self._on_error(str(exc))
            return
        self._last = first
        try:
            self._on_start(first)          # describe inicial: que hay ahora
        except Exception:                  # pragma: no cover
            log.warning("screen on_start fallo", exc_info=True)
        while not self._stop.wait(self.seconds):
            try:
                now = capture()
            except ScreenUnavailable as exc:
                self._on_error(str(exc))
                return                     # sin pantalla no hay vigilias
            if not diff_significant(self._last, now):
                continue
            self._last = now
            try:
                self._on_change(now)
            except Exception:              # pragma: no cover
                log.warning("screen on_change fallo", exc_info=True)
