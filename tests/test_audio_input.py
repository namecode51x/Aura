"""Elección honesta del micrófono (aura/audio_input.py).

Escenarios que rompian Aura:
- Windows default = ALTAVOCES (endpoint de salida) -> silencio total.
- Default valido pero subsitulista raro (WO Mic duplicado).
- Usuario fija mic_device en settings y este existe o no.
"""

from array import array

from aura.audio_input import (
    DeviceView,
    choose_input_index,
    is_real_input,
    peak_pcm16,
    resample_pcm16,
)
from aura import audio_input


def _dev(i, name, inp):
    return DeviceView(index=i, name=name, max_input_channels=inp)


SPEAKERS_DEFAULT = [
    _dev(0, "Microsoft Sound Mapper - Input", 2),
    _dev(1, "Micrfono (WO Mic Device)", 1),
    _dev(3, "Altavoces (2- High Definition Audio)", 0),
    _dev(5, "Controlador primario de captura de sonido", 2),
]


def test_default_speakers_falls_to_a_real_mic():
    # el default de Windows (3) es un endpoint de SALIDA: se salta
    idx, why = choose_input_index(SPEAKERS_DEFAULT, default_input=3)
    assert idx is not None
    by_idx = {d.index: d for d in SPEAKERS_DEFAULT}
    assert by_idx[idx].max_input_channels > 0
    assert "Mapper" not in used_name(SPEAKERS_DEFAULT, idx)


def used_name(devices, idx):
    return next(d.name for d in devices if d.index == idx)


def test_mic_named_devices_win_over_other_inputs():
    # Hz case: el primer input real es el alias de mapper (no real) y
    # Siguiente otro input generico; "WO Mic" tiene 'micro' en el nombre
    devices = [
        _dev(5, "Controlador primario de captura de sonido", 2),
        _dev(12, "Micrfono (WO Mic Device)", 1),
    ]
    idx, why = choose_input_index(devices, default_input=99)
    assert idx == 12
    assert "WO Mic" in used_name(devices, idx)


def test_windows_default_real_input_is_kept():
    devices = [
        _dev(5, "Microphone Array (Intel)", 2),
        _dev(12, "Micrfono (WO Mic Device)", 1),
    ]
    idx, why = choose_input_index(devices, default_input=5)
    assert idx == 5
    assert "defecto" in why


def test_wanted_name_from_settings_wins():
    devices = [
        _dev(9, "Headset (Aura Phone)", 1),
        _dev(12, "Micrfono (WO Mic Device)", 1),
    ]
    idx, why = choose_input_index(devices, default_input=9, wanted="Headset")
    assert idx == 9
    assert "Headset" in why


def test_selected_device_index_disambiguates_duplicate_names():
    devices = [
        _dev(2, "Microphone (USB)", 1),
        _dev(8, "Microphone (USB)", 1),
    ]
    idx, why = choose_input_index(devices, default_input=2, wanted="@index:8")
    assert idx == 8
    assert "índice" in why


def test_stale_selected_device_index_falls_back_to_real_input():
    idx, why = choose_input_index(SPEAKERS_DEFAULT, default_input=3,
                                  wanted="@index:99")
    assert idx is not None
    assert idx != 99


def test_wanted_missing_name_does_not_break_the_choice():
    idx, why = choose_input_index(SPEAKERS_DEFAULT, default_input=3,
                                  wanted="microfono inexistente")
    assert idx is not None
    assert used_name(SPEAKERS_DEFAULT, idx) != "microfono inexistente"


def test_no_real_input_is_honest():
    only_speakers = [_dev(3, "Altavoces", 0)]
    idx, why = choose_input_index(only_speakers, default_input=3)
    assert idx is None
    assert "microfono" in why


def test_sound_mapper_alias_is_not_treated_as_a_real_device():
    assert not is_real_input("Microsoft Sound Mapper - Input")
    assert is_real_input("Micrfono (WO Mic Device)")


def test_all_declared_rates():
    assert audio_input.try_rates()[0] == 16000


def test_stream_resampler_preserves_audio_and_duration_across_blocks():
    source = array("h", [1200] * 4410)
    state = {"position": 0.0, "previous_sample": None}
    first = resample_pcm16(source.tobytes(), 44100, 16000, state)
    second = resample_pcm16(source.tobytes(), 44100, 16000, state)

    decoded = array("h")
    decoded.frombytes(first + second)
    assert 3199 <= len(decoded) <= 3201
    assert all(sample == 1200 for sample in decoded)


def test_stream_resampler_rejects_invalid_sample_rates():
    try:
        resample_pcm16(b"\0\0", 0, 16000, {})
    except ValueError as error:
        assert "positivas" in str(error)
    else:
        raise AssertionError("invalid input rate was accepted")


def test_peak_meter_works_without_audioop():
    assert peak_pcm16(array("h", [0, -900, 1200, 100]).tobytes()) == 1200
    assert peak_pcm16(b"\0") == 0
