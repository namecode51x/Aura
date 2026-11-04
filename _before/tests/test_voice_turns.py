"""Turnos de micrófono: una sola burbuja, marcados como voz y sin eco.

El STT real necesita hardware y red; aquí se prueba la capa de la app que
decide qué hacer con una transcripción, con dobles simples.
"""

import time
import unittest
from unittest.mock import Mock

from aura.app import (VOICE_ECHO_GUARD_S, VOICE_RESUME_DELAY_S, AuraApp)


class VoiceTurnTests(unittest.TestCase):
    def _app(self):
        app = AuraApp.__new__(AuraApp)
        app.log = Mock()
        app._speaking = False
        app._last_spoken_at = 0.0
        app._listening = True
        app.settings = {"hotkey": "Ctrl+Alt+J"}
        app._chat_message = Mock()
        app.handle_user_text = Mock()
        app._arm_followup_window = Mock()
        app._schedule_mic_resume = Mock()
        app._cancel_mic_resume = Mock()
        app._cancel_followup_timer = Mock()
        app._followup_timer = None
        app._mic_resume_timer = None
        app.stt = Mock()
        app.window = Mock()
        app.set_status = Mock()
        return app

    def test_transcript_is_shown_once_and_marked_as_voice(self):
        app = self._app()
        app._on_stt_text("abre vs code")
        app.handle_user_text.assert_called_once_with(
            "abre vs code", voice=True)
        # handle_user_text ya pinta el mensaje del usuario (y enmascara
        # secretos); antes se duplicaba con un append extra.
        app._chat_message.assert_not_called()
        app._arm_followup_window.assert_called_once()

    def test_aura_own_voice_is_ignored_while_she_speaks(self):
        app = self._app()
        app._speaking = True
        app._on_stt_text("esto lo dijo Aura por los altavoces")
        app.handle_user_text.assert_not_called()
        app._arm_followup_window.assert_not_called()

    def test_trailing_echo_window_is_ignored(self):
        app = self._app()
        app._last_spoken_at = time.monotonic()
        app._on_stt_text("eco de la ultima frase")
        app.handle_user_text.assert_not_called()

    def test_echo_window_is_short(self):
        self.assertLess(VOICE_ECHO_GUARD_S, 1.0)
        self.assertLess(VOICE_RESUME_DELAY_S, 2.0)

    def test_opening_the_mic_barges_in_on_current_speech(self):
        app = AuraApp.__new__(AuraApp)
        app.log = Mock()
        app._listening = False
        app._speaking = True
        app.settings = {"voice_input_mode": "push_to_talk"}
        app.stt = Mock()
        app.stt.available.return_value = True
        app.tts = Mock()
        app.narrator = Mock()
        app.window = Mock()
        app._chat_message = Mock()

        def stop_speech():
            app._speaking = False

        app.tts.stop.side_effect = stop_speech
        app.toggle_listening()

        app.tts.stop.assert_called_once()
        app.narrator.barge_in.assert_called_once()
        app.tts.drop_low_priority.assert_called_once()
        app.stt.start_continuous.assert_called_once()

    def test_speech_start_pauses_the_microphone(self):
        app = self._app()
        app._on_speaking_status(True)
        self.assertTrue(app._speaking)
        app.stt.pause.assert_called_once()
        app._cancel_mic_resume.assert_called_once()

    def test_speech_end_schedules_resume_instead_of_listening_immediately(self):
        app = self._app()
        app._last_spoken_at = 1.0
        app._on_speaking_status(False)
        self.assertFalse(app._speaking)
        self.assertGreater(app._last_spoken_at, 1.0)
        app._schedule_mic_resume.assert_called_once()
        app._arm_followup_window.assert_not_called()

    def test_speech_end_does_not_schedule_when_mic_is_off(self):
        app = self._app()
        app._listening = False
        app._on_speaking_status(False)
        app._schedule_mic_resume.assert_not_called()

    def test_resume_reopens_mic_and_arms_followup(self):
        app = self._app()
        app._mic_resume_timer = object()
        app._resume_mic_after_speech()
        self.assertIsNone(app._mic_resume_timer)
        app.stt.resume.assert_called_once()
        app._arm_followup_window.assert_called_once()

    def test_resume_is_skipped_if_mic_off_or_aura_still_speaking(self):
        app = self._app()
        app._listening = False
        app._resume_mic_after_speech()
        app.stt.resume.assert_not_called()
        app._listening = True
        app._speaking = True
        app._resume_mic_after_speech()
        app.stt.resume.assert_not_called()
        app._arm_followup_window.assert_not_called()


if __name__ == "__main__":
    unittest.main()
