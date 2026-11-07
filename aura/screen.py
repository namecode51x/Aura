"""Visión de la pantalla de AURA: captura + carpeta de cambios + vigía.

Reglas honestas:
    - Captura la pantalla principal con PIL ImageGrab (sin deps nuevas:
      Pillow ya esta en requirements).
    - La imagen viaja al proveedor de IA SOLO cuando el usuario pide
      descripla ('mira mi pantalla') o cuando el modo vigia detecta un
      cambio de verdad con el permiso dado.
    - El modo vigia NO gasta LLM en cada tic: primero compara el snapshot
      local y solo captura si cambia una señal relevante; despues compara
      la imagen a escala mini (96x60) antes de llamar al cerebro.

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
    - Después, solo captura ante cambios relevantes del snapshot; avisa via
      `on_change` si además cambió la imagen de forma significativa.
    - `stop()` corta el hilo; atexit/shutdown de la app lo llama.
    """

    def __init__(self, seconds: float,
                 on_start, on_change, on_error,
                 capture_guard=None, snapshot_fn=None,
                 context_guard=None) -> None:
        self.seconds = max(2.0, float(seconds or 8.0))
        self._on_start = on_start
        self._on_change = on_change
        self._on_error = on_error
        self._capture_guard = capture_guard
        self._snapshot_fn = snapshot_fn
        self._context_guard = context_guard
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last: bytes | None = None
        self._last_relevant_key = None
        self._has_captured = False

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
        return (not self._stop.is_set() and self._thread is not None
                and self._thread.is_alive())

    def _run(self) -> None:
        if self._snapshot_fn is not None:
            self._run_on_context_changes()
            return
        while not self._stop.is_set():
            if self._capture_allowed():
                if self._last is None:
                    if not self._capture_once(initial=True):
                        self._stop.set()
                        return
                else:
                    try:
                        now = capture()
                    except ScreenUnavailable as exc:
                        self._on_error(str(exc))
                        self._stop.set()
                        return                 # sin pantalla no hay vigilias
                    if diff_significant(self._last, now):
                        self._last = now
                        try:
                            self._on_change(now)
                        except Exception:      # pragma: no cover
                            log.warning("screen on_change fallo",
                                        exc_info=True)
            else:
                self._last = None
            if self._stop.wait(self.seconds):
                return

    def _run_on_context_changes(self) -> None:
        while not self._stop.is_set():
            try:
                context = self._snapshot_fn()
            except Exception as exc:
                log.error("context snapshot failed during screen watch",
                          exc_info=True)
                self._on_error(
                    "No pude actualizar el contexto local para proteger "
                    f"la captura: {exc}")
                self._stop.set()
                return
            relevant_key = getattr(context, "relevant_key", None)
            if not self._capture_allowed(context):
                self._last = None
                self._last_relevant_key = relevant_key
            elif self._last is None:
                if not self._capture_once(
                        initial=not self._has_captured, context=context):
                    self._stop.set()
                    return
                self._has_captured = True
                self._last_relevant_key = relevant_key
            elif relevant_key != self._last_relevant_key:
                try:
                    now = capture()
                except ScreenUnavailable as exc:
                    self._on_error(str(exc))
                    self._stop.set()
                    return
                self._last_relevant_key = relevant_key
                if diff_significant(self._last, now):
                    self._last = now
                    try:
                        self._on_change(now)
                    except Exception:      # pragma: no cover
                        log.warning("screen on_change fallo",
                                    exc_info=True)
            if self._stop.wait(self.seconds):
                return

    def _capture_allowed(self, context=None) -> bool:
        try:
            if self._capture_guard is not None \
                    and not self._capture_guard():
                return False
            if self._context_guard is not None:
                return bool(self._context_guard(context))
            return True
        except Exception as exc:
            log.error("screen capture guard failed", exc_info=True)
            self._on_error(
                f"No pude comprobar la privacidad de la pantalla: {exc}")
            self._stop.set()
            return False

    def _capture_once(self, *, initial: bool, context=None) -> bool:
        if not self._capture_allowed(context):
            return False
        try:
            shot = capture()
        except ScreenUnavailable as exc:
            self._on_error(str(exc))
            return False
        self._last = shot
        callback = self._on_start if initial else self._on_change
        try:
            callback(shot)
        except Exception:                  # pragma: no cover
            log.warning("screen callback failed", exc_info=True)
        return True
