"""Pruebas del troceo en frases y del analizador FFT (sin red ni audio real)."""

import pytest

from aura.tts_provider import (MAX_SENTENCE_CHARS, SentenceBuffer,
                               clean_for_speech, split_sentences)


def test_split_sentences_basic():
    out = split_sentences('Hola, soy Aura. ¿Cómo estás hoy? Todo listo para ayudarte.')
    assert out == ['Hola, soy Aura.', '¿Cómo estás hoy?', 'Todo listo para ayudarte.']


def test_long_text_is_wrapped():
    out = split_sentences('palabra ' * 80)
    assert len(out) > 1
    assert all(len(chunk) <= MAX_SENTENCE_CHARS for chunk in out)


def test_clean_for_speech_removes_markdown_and_emoji():
    assert clean_for_speech('**Hola** [link](http://x.com) 😀') == 'Hola link'


def test_clean_for_speech_symbols_to_words():
    # "$!^&" oral: simbolos que espeak fonemizaba como codigo raro
    assert clean_for_speech('Gaste $50 y ahorramos 30%') == \
        'Gaste 50 dolares y ahorramos 30%'
    assert clean_for_speech('Luz & Sombra') == 'Luz y Sombra'


def test_clean_for_speech_strips_noise_symbols():
    out = clean_for_speech('ok ~~~ @usuario #1 ^^^ listo')
    for bad in ('~', '@', '^', '#'):
        assert bad not in out, bad
    assert clean_for_speech('C:\\Users\\nvvv> fin') == 'C: Users nvvv fin'


def test_clean_for_speech_keeps_tone_and_accents():
    assert clean_for_speech('\u00a1Chevere! \u00bflisto? caf\u00e9, \u00f1am.') \
        == '\u00a1Chevere! \u00bflisto? caf\u00e9, \u00f1am.'
    assert clean_for_speech('Faena!') == 'Faena!'


def test_sentence_buffer_streams_by_sentence():
    buf = SentenceBuffer()
    assert buf.feed('Hola, soy Au') == []
    assert buf.feed('ra. Y ahora') == ['Hola, soy Aura.']
    assert buf.flush() == ['Y ahora']


def test_analyzer_reacts_to_real_signal_and_decays():
    np = pytest.importorskip('numpy')
    from aura.audio_analyzer import AudioAnalyzer

    rate = 24000
    t = np.arange(1024) / rate
    tone = (np.sin(2 * np.pi * 440 * t) * 20000).astype(np.int16)
    analyzer = AudioAnalyzer(bands=7)
    loud = analyzer.analyze(tone, rate)
    assert loud['rms'] > 0.1
    # 440 Hz cae en la banda 2 (bin 19 de 1024 a 24 kHz): hay reaccion real,
    # pero solo esa banda capta el tono; 0.4 de la banda equivocada fallaria
    # aunque el analisis este perfecto.
    assert max(loud['bands']) > 0.15
    for _ in range(40):
        quiet = analyzer.analyze(tone[:0], rate)
    assert quiet['rms'] < 0.01
    assert max(quiet['bands']) < 0.05
