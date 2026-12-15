"""Motor de gestos por cámara: lógica PURA sobre señales ya calculadas.

La cámara (aura.camera) entrega por frame tres señales baratas:
  - face_count: cuántos rostros ve el detector de Windows (0 = no estás).
  - motion_x:   centroide horizontal del movimiento, normalizado 0..1.
  - motion_energy: fracción de píxeles que se movieron (0..1).

Este motor convierte esas señales en GESTOS con significado:

  - swipe_right / swipe_left: un barrido lateral rápido de la mano.
    Significa "mueve el foco" entre paneles del HUD (siguiente/anterior).
  - wave: mano agitada sostenida (vaivén con varios cambios de sentido).
    Significa "oculta los paneles": la despedida de Tony Stark.

Reglas honestas:
  - Sin presencia (0 rostros) no hay gestos: nadie mueve nada caminando
    de fondo.
  - Cooldown entre gestos: un gesto, una acción; nada de ráfagas.
  - El cambio de presencia resetea el rastro: al volver, empieza limpio.
"""

from __future__ import annotations

from collections import deque

SWIPE_LEFT = "swipe_left"
SWIPE_RIGHT = "swipe_right"
WAVE = "wave"

GESTURES = (SWIPE_LEFT, SWIPE_RIGHT, WAVE)

MOTION_FLOOR = 0.002


class GestureEngine:
    """Estados -> gesto, con cooldown y sin ruido (puro, determinista)."""

    def __init__(self, *, swipe_distance: float = 0.18,
                 swipe_window: float = 0.8, cooldown: float = 1.5,
                 wave_duration: float = 1.1, wave_energy: float = 0.04,
                 wave_flips: int = 3) -> None:
        self._swipe_distance = float(swipe_distance)
        self._swipe_window = float(swipe_window)
        self._cooldown = float(cooldown)
        self._wave_duration = float(wave_duration)
        self._wave_energy = float(wave_energy)
        self._wave_flips = int(wave_flips)
        self.present = False
        self._trail: deque[tuple[float, float]] = deque()
        self._wave_since: float | None = None
        self._flips = 0
        self._last_dir = 0
        self._last_emit = -1e9

    def _reset_motion(self) -> None:
        self._trail.clear()
        self._wave_since = None
        self._flips = 0
        self._last_dir = 0

    def _cooling(self, now: float) -> bool:
        return now - self._last_emit < self._cooldown

    def _track_direction(self, now: float, x: float) -> None:
        if self._trail:
            last_x = self._trail[-1][1]
            step = x - last_x
            if abs(step) > 0.02:
                direction = 1 if step > 0 else -1
                if self._last_dir and direction != self._last_dir:
                    self._flips += 1
                self._last_dir = direction
        self._trail.append((now, x))
        while self._trail and now - self._trail[0][0] > self._swipe_window:
            self._trail.popleft()

    def _detect_swipe(self) -> str | None:
        if len(self._trail) < 2:
            return None
        dx = self._trail[-1][1] - self._trail[0][1]
        span = self._trail[-1][0] - self._trail[0][0]
        if abs(dx) >= self._swipe_distance and 0.0 < span <= self._swipe_window:
            return SWIPE_RIGHT if dx > 0 else SWIPE_LEFT
        return None

    def _detect_wave(self, now: float, energy: float) -> str | None:
        if energy < self._wave_energy:
            if (self._wave_since is not None
                    and now - self._wave_since > self._wave_duration * 2):
                self._wave_since = None
                self._flips = 0
            return None
        if self._wave_since is None:
            self._wave_since = now
            self._flips = 0
            self._last_dir = 0
        if (now - self._wave_since >= self._wave_duration
                and self._flips >= self._wave_flips):
            return WAVE
        return None

    def update(self, now: float, face_count: int,
               motion_x: float | None, motion_energy: float | None,
               ) -> str | None:
        """Un tick de señales -> gesto o None (nunca lanza)."""
        was_present = self.present
        self.present = face_count > 0
        if self.present != was_present:
            self._reset_motion()
        if (not self.present or motion_x is None or motion_energy is None
                or motion_energy < MOTION_FLOOR):
            if motion_energy is not None and motion_energy < MOTION_FLOOR:
                self._trail.clear()
            return None
        if self._cooling(now):
            self._trail.clear()
            return None
        self._track_direction(now, float(motion_x))
        gesture = self._detect_swipe()
        if gesture is None:
            gesture = self._detect_wave(now, float(motion_energy))
        if gesture is not None:
            self._last_emit = now
            self._reset_motion()
        return gesture
