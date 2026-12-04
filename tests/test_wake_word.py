from aura.wake_word import (
    route_utterance,
    command_after_wake_word,
    WakeWordListener,
)
from aura.wake_word import _redact_sensitive_transcript
from pathlib import Path
from unittest.mock import patch
import time


def test_extracts_command_after_wake_word():
    assert command_after_wake_word("Aura, abre Spotify") == "abre Spotify"
    assert command_after_wake_word("oye aura agrega gym manana") == \
        "agrega gym manana"


def test_tavily_prefix_is_redacted_before_wake_word_logging():
    assert _redact_sensitive_transcript(
        "Aura guarda esto tvly-secret-value-123") == \
        "Aura guarda esto [REDACTED]"


def test_bare_wake_word_has_no_command():
    assert command_after_wake_word("Aura") == ""


def test_custom_wake_word_supports_multiword_phrases():
    assert command_after_wake_word("Oye Nova, abre el mapa", "Nova") == \
        "abre el mapa"
    assert command_after_wake_word("hola centro de mando muestra el clima",
                                   "Centro de mando") == "muestra el clima"
    assert command_after_wake_word("Nova", "Nova") == ""
    assert command_after_wake_word("abre el mapa, Nova", "Nova") is None


def test_listener_uses_custom_wake_word():
    listener = WakeWordListener(
        Path("no/existe"), on_command=lambda command: None,
        on_error=lambda message: None, wake_word="Nova")
    assert listener._route_utterance("Nova, abre el mapa") == "abre el mapa"
    assert listener._route_utterance("Aura, abre el mapa") is None


def test_requires_wake_word_at_start():
    assert command_after_wake_word("abre Spotify, Aura") is None


def test_fuzzy_variants_of_wake_word_are_accepted():
    # Errores típicos del Vosk small transcribiendo «Aura».
    assert command_after_wake_word("aurora abre spotify") == "abre spotify"
    assert command_after_wake_word("laura abre spotify") == "abre spotify"
    assert command_after_wake_word("aula que hora es") == "que hora es"
    assert command_after_wake_word("oye aurora abre vscode") == "abre vscode"


def test_weak_variants_need_a_command():
    # «ahora»/«hora»/«aula» solas no despiertan a Aura (evita falsos
    # positivos con muletillas del día a día).
    assert command_after_wake_word("ahora") is None
    assert command_after_wake_word("hora") is None
    assert command_after_wake_word("aula") is None
    assert command_after_wake_word("ahora dime la hora") == "dime la hora"


def test_route_accepts_fuzzy_wake_variants():
    assert route_utterance("aurora abre spotify", False) == "abre spotify"
    assert route_utterance("ahora que hora es", False) == "que hora es"
    # Sin contenido tras la variante débil: nada.
    assert route_utterance("hora", False) is None


def _listener():
    return WakeWordListener(
        Path("no/existe"), on_command=lambda command: None,
        on_error=lambda message: None)


def test_route_picks_wake_commands_inside_and_outside_followup():
    assert route_utterance("aura que hora es", False) == "que hora es"
    assert route_utterance("oye aura abre spotify", True) == "abre spotify"


def test_route_bare_wake_word_is_an_empty_command():
    assert route_utterance("aura", False) == ""
    assert route_utterance("aura?", False) == ""


def test_route_ignores_plain_phrases_outside_followup_window():
    assert route_utterance("que hora es", False) is None
    assert route_utterance("abre spotify, aura", False) is None


def test_route_accepts_plain_phrases_inside_followup_window():
    # Conversación de tu a tu: tras responder, la frase sin «Aura» manda.
    assert route_utterance("que hora es", True) == "que hora es"
    assert route_utterance("y eso?", True) == "y eso?"
    # Frase vacía (Vosk a veces devuelve texto en blanco): no manda nada.
    assert route_utterance("", True) is None


def test_followup_window_opens_and_expires():
    listener = _listener()
    assert listener.followup_open() is False
    listener.open_followup(0.05)
    assert listener.followup_open() is True
    time.sleep(0.08)
    assert listener.followup_open() is False


def test_followup_window_can_be_closed_early_and_is_tolerant():
    listener = _listener()
    listener.open_followup(10)
    listener.close_followup()
    assert listener.followup_open() is False
    # Entrada rara nunca levanta una ventana fantasma.
    listener.open_followup(None)
    assert listener.followup_open() is False
    listener.close_followup()


def test_hands_free_followup_stays_open_until_disabled():
    listener = _listener()
    listener.set_followup(True)
    assert listener.followup_open() is True
    listener.set_followup(False)
    assert listener.followup_open() is False


def test_split_ahora_wake_accepts_the_next_phrase():
    listener = _listener()
    with patch("aura.wake_word.time.monotonic", return_value=10.0):
        assert listener._route_utterance("ahora") is None
    with patch("aura.wake_word.time.monotonic", return_value=12.0):
        assert listener._route_utterance("abre spotify") == "abre spotify"


def test_split_ahora_wake_expires_without_routing_unrelated_speech():
    listener = _listener()
    with patch("aura.wake_word.time.monotonic", return_value=10.0):
        assert listener._route_utterance("ahora") is None
    with patch("aura.wake_word.time.monotonic", return_value=16.0):
        assert listener._route_utterance("abre spotify") is None


def test_common_weak_words_do_not_start_a_split_wake():
    listener = _listener()
    assert listener._route_utterance("hora") is None
    assert listener._route_utterance("aula") is None
    assert listener._route_utterance("abre spotify") is None


def test_partial_transcripts_publish_only_when_the_text_changes():
    partials = []
    listener = WakeWordListener(
        Path("no/existe"), on_command=lambda command: None,
        on_error=lambda message: None, on_partial=partials.append)

    listener._publish_partial("hola")
    listener._publish_partial(" hola  ")
    listener._publish_partial("hola aura")
    listener._publish_partial("")
    listener._publish_partial("")

    assert partials == ["hola", "hola aura", ""]
