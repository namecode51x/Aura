"""Analisis en tiempo real del audio que Aura esta reproduciendo.

AudioAnalyzer toma el bloque de PCM que suena AHORA y calcula, con FFT real,
un nivel global (RMS) y N bandas de frecuencia de la voz (80 Hz - 6 kHz),
con suavizado de ataque rapido y caida lenta para que el movimiento sea fluido.

LevelPublisher manda esos niveles por UDP local (127.0.0.1) al proceso del
overlay. UDP es sin conexion: si el overlay no esta abierto, no pasa nada y
no cuesta CPU.

numpy se importa de forma perezosa.
"""

from __future__ import annotations

import json
import logging
import socket
from typing import Any, List

log = logging.getLogger('aura.audio_analyzer')

OVERLAY_HOST = '127.0.0.1'
OVERLAY_PORT = 8738
VOICE_LOW_HZ = 80.0
VOICE_HIGH_HZ = 6000.0
FFT_SIZE = 1024              # ~43 ms a 24 kHz: buena resolucion a 60 fps


class AudioAnalyzer:
    '''PCM int16 mono -> niveles 0..1 (global + bandas), con suavizado.'''

    def __init__(self, bands: int = 7, attack: float = 0.55,
                 release: float = 0.12) -> None:
        self.bands = max(1, int(bands))
        self.attack = attack        # subida rapida
        self.release = release      # bajada lenta
        self._levels: List[float] = [0.0] * self.bands
        self._rms = 0.0
        self._window: Any = None
        self._edges_key: Any = None
        self._edges: Any = None
        self._peak = 0.05           # normalizacion adaptativa

    def reset(self) -> None:
        self._levels = [0.0] * self.bands
        self._rms = 0.0

    def _band_edges(self, rate: int, n: int) -> Any:
        import numpy as np

        key = (rate, n, self.bands)
        if self._edges_key != key:
            freqs = np.geomspace(VOICE_LOW_HZ, min(VOICE_HIGH_HZ, rate / 2.0 - 1),
                                 self.bands + 1)
            self._edges = np.clip((freqs / (rate / float(n))).astype(int), 1, n // 2)
            self._edges_key = key
        return self._edges

    def analyze(self, pcm: Any, sample_rate: int) -> dict:
        '''Devuelve {'rms': x, 'bands': [..]} con valores 0..1 suavizados.'''
        import numpy as np

        block = np.asarray(pcm, dtype=np.float32)
        if block.size == 0:
            return self._decay()
        block = block / 32768.0
        if block.size < FFT_SIZE:
            block = np.pad(block, (0, FFT_SIZE - block.size))
        else:
            block = block[-FFT_SIZE:]
        if self._window is None:
            self._window = np.hanning(FFT_SIZE).astype(np.float32)
        spectrum = np.abs(np.fft.rfft(block * self._window)) / (FFT_SIZE / 4.0)
        edges = self._band_edges(sample_rate, FFT_SIZE)
        raw = []
        for i in range(self.bands):
            lo, hi = int(edges[i]), max(int(edges[i + 1]), int(edges[i]) + 1)
            raw.append(float(np.sqrt(np.mean(spectrum[lo:hi] ** 2))))
        rms = float(np.sqrt(np.mean(block ** 2)))
        # normalizacion adaptativa: la voz siempre llena el rango visible
        self._peak = max(self._peak * 0.995, max(raw + [rms * 2]), 0.05)
        target = [min(1.0, (v / self._peak) ** 0.7) for v in raw]
        for i, t in enumerate(target):
            k = self.attack if t > self._levels[i] else self.release
            self._levels[i] += (t - self._levels[i]) * k
        k = self.attack if rms > self._rms else self.release
        self._rms += (min(1.0, rms * 4.0) - self._rms) * k
        return {'rms': round(self._rms, 4),
                'bands': [round(v, 4) for v in self._levels]}

    def _decay(self) -> dict:
        self._levels = [v * (1 - self.release) for v in self._levels]
        self._rms *= (1 - self.release)
        return {'rms': round(self._rms, 4),
                'bands': [round(v, 4) for v in self._levels]}


class LevelPublisher:
    '''Envia niveles y eventos (start/stop) al overlay por UDP local.'''

    def __init__(self, host: str = OVERLAY_HOST, port: int = OVERLAY_PORT) -> None:
        self._addr = (host, port)
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._sock.setblocking(False)

    def _send(self, payload: dict) -> None:
        try:
            self._sock.sendto(json.dumps(payload).encode('utf-8'), self._addr)
        except OSError:
            pass                    # overlay cerrado o buffer lleno: se ignora

    def levels(self, data: dict) -> None:
        self._send({'t': 'levels', **data})

    def speaking(self, on: bool) -> None:
        self._send({'t': 'speaking', 'on': bool(on)})

    def presence(self, mode: str | None) -> None:
        self._send({'t': 'presence', 'mode': mode})

    def config(self, **kw: Any) -> None:
        '''Estilo, posicion, color... (ver overlay_visualizer).'''
        self._send({'t': 'config', **kw})

    def close(self) -> None:
        try:
            self._sock.close()
        except OSError:
            pass
