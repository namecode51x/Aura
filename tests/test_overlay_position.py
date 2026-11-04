"""Mover la animacion de voz por VOZ («Aura, coloca tu voz a la izquierda»).

Ruta 100 % determinista: verbo + palabra de la animacion + lado conocido ->
Command('overlay_position'); sin lado claro NO se adivina (sigue al cerebro).
"""

from unittest.mock import Mock

import pytest

from aura import router
from aura.app import AuraApp


# -- clasificador de lados -----------------------------------------------------
def test_side_words_map_to_positions():
    assert router.overlay_position_from_text(" a la izquierda ") == "left"
    assert router.overlay_position_from_text("a la derecha") == "right"
    assert router.overlay_position_from_text(" en el centro ") == "center"
    assert router.overlay_position_from_text("a la barra") == "taskbar"


def test_corner_words_map_to_corners():
    assert router.overlay_position_from_text(
        "esquina superior izquierda") == "top-left"
    assert router.overlay_position_from_text(
        "a la esquina de arriba derecha") == "top-right"
    assert router.overlay_position_from_text(
        "abajo a la derecha") == "bottom-right"
    assert router.overlay_position_from_text(
        "esquina izquierda de abajo") == "bottom-left"


def test_bare_corner_means_bottom_right():
    assert router.overlay_position_from_text("en una esquina") == "bottom-right"


def test_no_side_is_not_a_guess():
    assert router.overlay_position_from_text("") is None
    assert router.overlay_position_from_text(" a la voz de edge ") is None


# -- router: frases completas ---------------------------------------------------
def test_voice_command_moves_the_animation_left():
    command = router.route("coloca tu voz a la izquierda")
    assert command.intent == "overlay_position"
    assert command.arg == "left"


def test_voice_command_variants():
    cases = {
        "pon tu voz a la derecha": "right",
        "ponme tu voz en la esquina izquierda": "left",
        "mueve tu animacion a la barra": "taskbar",
        "colocala en el centro": "center",
        "pasa tu voz a la esquina de arriba derecha": "top-right",
    }
    for text, pos in cases.items():
        command = router.route(text)
        assert (command.intent, command.arg) == ("overlay_position", pos), text


def test_ambiguous_motion_falls_to_the_brain():
    # "cambia tu voz" sin lado: no se adivina, sigue al cerebro / chat
    assert router.route("cambia tu voz") is None or \
        router.route("cambia tu voz").intent != "overlay_position"


class _SettingsDouble:
    """Mimica el API real de settings (get/set) en vez de un dict plano."""

    def __init__(self, values):
        self._values = dict(values)

    def get(self, key, default=None):
        return self._values.get(key, default)

    def set(self, key, value):
        self._values[key] = value


# -- app: el ajuste se persiste y se confirma -----------------------------------
def test_set_overlay_position_persists_and_replies():
    app = AuraApp.__new__(AuraApp)
    app.settings = _SettingsDouble({"overlay_position": "center"})
    app.db = Mock()
    app._chat_message = Mock()
    AuraApp._set_overlay_position(app, "left")
    assert app.settings.get("overlay_position") == "left"
    app.db.audit.assert_called_once()
    app._chat_message.assert_called_once()
    assert "izquierdo" in app._chat_message.call_args[0][1]


def test_set_overlay_position_ignores_unknown_sides():
    app = AuraApp.__new__(AuraApp)
    app.settings = _SettingsDouble({"overlay_position": "center"})
    app.db = Mock()
    app._chat_message = Mock()
    AuraApp._set_overlay_position(app, "detrás-del-monitor")
    assert app.settings.get("overlay_position") == "center"
    app.db.audit.assert_not_called()
    app._chat_message.assert_not_called()


def test_every_position_name_is_translated_():
    from aura import overlay_visualizer as ov

    for pos, name in AuraApp._OVERLAY_POSITION_NAMES.items():
        assert pos in ov.POSITIONS
        assert name
