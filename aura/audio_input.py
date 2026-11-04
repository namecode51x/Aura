"""Dispositivo de ENTRADA para escuchar (aura/audio_input.py).

Elección honesta del micrófono. El "dispositivo por defecto" de Windows
puede apuntar a un endpoint que NO graba (altavoces expuestos como
entrada, o un multi-dispositivo muerto): abrir ahí produce silencio o
PortAudioError y AURA se queda sorda sin enterarse. Aquí resolvemos:

1) `mic_device` en settings.json si el usuario lo fijó (substring,
   case-insensitive).
2) El endpoint DEFAULT de Windows SI es un input real (canales >= 1).
3) Si no: el primer endpoint de entrada real (preferimos los que se
   llaman micrófono/Mic).

Parte pura (`choose_input_index`) corre con duck-objects para poder
probarla sin sounddevice; `resolve()` es la que habla con portaudio.
"""

from __future__ import annotations

import logging
import re
import sys
from array import array
from dataclasses import dataclass
from typing import Any

log = logging.getLogger("aura.audio_input")

#: prefijos/words de nombre que indican "esto ES un microfono"
_MIC_HINTS = ("microfono", "micr", "mic ", "micro", "wo mic", "microphone")


@dataclass(frozen=True)
class DeviceView:
    """Vista mínima de un dispositivo portaudio (testeable sin sd)."""

    index: int
    name: str
    max_input_channels: int


def is_real_input(name: str) -> bool:
    """FALSO para alias/portaudio fakes que solo redireccionan."""
    view = (name or "").casefold()
    return not view.startswith("microsoft sound mapper")


def choose_input_index(devices: list[DeviceView], default_input: int,
                       wanted: str = "") -> tuple[int | None, str]:
    """(índice, motivo). None cuando no hay micrófono real alguno.

    Orden: hint del usuario -> default real de Windows -> "mic..."
    con canales -> primer input real. El "Sound Mapper" se salta: es
    apenas el alias del default (ya evaluado arriba) y esconde cuando
    el default es un altavoz.
    """
    inputs = [d for d in devices if d.max_input_channels > 0
              and is_real_input(d.name)]
    if not inputs:
        return None, "no hay ningun microfono real (solo salidas o mapeadores)"
    want = (wanted or "").strip().casefold()
    if want:
        index_match = re.fullmatch(r"@index:(\d+)", want)
        if index_match:
            requested_index = int(index_match.group(1))
            for device in inputs:
                if device.index == requested_index:
                    return device.index, f"índice de micrófono seleccionado={requested_index}"
            log.warning("el índice de micrófono guardado ya no existe: %s",
                        requested_index)
        for d in inputs:
            if want in d.name.casefold():
                return d.index, f"settings mic_device='{wanted}'"
        # el nombre pedido no existe: se cai a la eleccion normal (aviso)
        log.warning(
            "mic_device=%r no coincide con ningun microfono; uso el "
            "mejor disponible", wanted)
    by_idx = {d.index for d in inputs}
    if default_input in by_idx:
        d = next(d for d in inputs if d.index == default_input)
        return d.index, "dispositivo por defecto de Windows"
    mics = [d for d in inputs
            if any(h in d.name.casefold() for h in _MIC_HINTS)]
    if mics:
        # el MAS nuevo con nombre de microfono (WO Mic duplica endpoints; el
        # primero del mapper suele ser el correcto)
        d = mics[0]
        return d.index, f"primer microfono real disponible='{d.name}'"
    d = inputs[0]
    return d.index, f"primer dispositivo de entrada real='{d.name}'"


def try_rates() -> tuple[int, ...]:
    """Tasas de muestreo a PROBAR para Vosk/STT (16k primero).

    Algunos микрофоны virtuales (WO Mic) rechazan 16 kHz con
    "Invalid sample rate": en ese caso se capta a 44.1/48 k y se
    re-muestrea a 16 k para el reconocedor.
    """
    return (16000, 44100, 48000)


def peak_pcm16(chunk: bytes) -> int:
    """Return the absolute peak of a little-endian mono PCM16 block."""
    usable = chunk[:len(chunk) - (len(chunk) % 2)]
    if not usable:
        return 0
    samples = array("h")
    samples.frombytes(usable)
    if sys.byteorder != "little":
        samples.byteswap()
    return max(abs(sample) for sample in samples)


def resample_pcm16(
        chunk: bytes, input_rate: int, output_rate: int,
        state: dict[str, float | int | None]) -> bytes:
    """Stream-resample mono PCM16 without audioop (removed in Python 3.13)."""
    if input_rate <= 0 or output_rate <= 0:
        raise ValueError("Las tasas de muestreo deben ser positivas.")
    if input_rate == output_rate:
        return chunk
    samples = array("h")
    samples.frombytes(chunk[:len(chunk) - (len(chunk) % samples.itemsize)])
    if sys.byteorder != "little":
        samples.byteswap()
    if not samples:
        return b""

    previous = state.get("previous_sample")
    if previous is None:
        source = samples
        position = float(state.get("position") or 0.0)
    else:
        source = array("h", [int(previous)])
        source.extend(samples)
        position = float(state.get("position") or 0.0)

    step = input_rate / output_rate
    output = array("h")
    last_index = len(source) - 1
    while position <= last_index:
        left = int(position)
        fraction = position - left
        if left == last_index and fraction:
            break
        right = min(left + 1, last_index)
        value = round(source[left] + (source[right] - source[left]) * fraction)
        output.append(max(-32768, min(32767, value)))
        position += step

    state["previous_sample"] = samples[-1]
    state["position"] = position - last_index
    if sys.byteorder != "little":
        output.byteswap()
    return output.tobytes()


def resolve(settings_getter=None) -> tuple[int | None, str, str]:
    """Dispositivo de entrada REAL hoy: (idx, nombre, motivo).

    settings_getter vamos a pasarla del settings_loop para mic_device;
    devuelve (None, "", motivo) cuando no hay ningún micrófono en absoluto:
    honesto y sin fingir.
    """
    try:
        import sounddevice as sd
    except Exception as exc:                       # pragma: no cover - env
        log.warning("sounddevice no disponible: %s", exc)
        return None, "", f"sounddevice no disponible ({exc})"
    try:
        devices = [
            DeviceView(index=i, name=str(d["name"]),
                       max_input_channels=int(d["max_input_channels"]))
            for i, d in enumerate(sd.query_devices())
        ]
        default_input = int(sd.default.device[1])
    except Exception as exc:
        log.warning("no pude enumerar dispositivos de audio: %s", exc)
        return None, "", f"no pude enumerar dispositivos ({exc})"
    wanted = ""
    if settings_getter is not None:
        try:
            wanted = str(settings_getter("mic_device") or "")
        except Exception:
            wanted = ""
    idx, why = choose_input_index(devices, default_input, wanted=wanted)
    if idx is None:
        return None, "", why
    name = next((d.name for d in devices if d.index == idx), "?")
    log.info("dispositivo de entrada elegido: idx=%s %s (%s)", idx, name, why)
    return idx, name, why


def list_inputs() -> list[dict[str, Any]]:
    """List usable input endpoints for the desktop's microphone selector."""
    import sounddevice as sd

    devices = sd.query_devices()
    try:
        default_input = int(sd.default.device[1])
    except (TypeError, ValueError, IndexError):
        default_input = -1
    return [
        {
            "name": str(device["name"]),
            "index": index,
            "default": index == default_input,
        }
        for index, device in enumerate(devices)
        if int(device["max_input_channels"]) > 0
        and is_real_input(str(device["name"]))
    ]
