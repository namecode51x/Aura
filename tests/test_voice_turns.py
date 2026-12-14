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
        app.tray = Mock()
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

    def test_canned_replies_address_user_in_chat_and_speech(self):
        from aura.app import AuraApp

        app = AuraApp.__new__(AuraApp)
        app.db = Mock()
        app.window = Mock()
        app.window.post.side_effect = lambda action: action()
        app.tts = Mock()
        app._spoken = lambda text, max_sentences=None: text
        AuraApp._chat_message(app, "aura", "Listo.", speak=True)
        app.window.append.assert_called_once_with("aura", "Señor, listo.")
        app.tts.say.assert_called_once_with("Señor, listo.")

    def test_speech_mirrors_the_full_visible_reply_not_short_override(self):
        app = AuraApp.__new__(AuraApp)
        app.db = Mock()
        app.window = Mock()
        app.window.post.side_effect = lambda action: action()
        app.tts = Mock()
        app._spoken = lambda text, max_sentences=None: text
        message = (
            "Primera frase. Segunda frase. Tercera frase. Cuarta frase.")

        AuraApp._chat_message(
            app, "aura", message, say_text="Solo la primera frase.")

        spoken = app.tts.say.call_args.args[0]
        self.assertIn(
            "primera frase. Segunda frase. Tercera frase. Cuarta frase.",
            spoken)
        self.assertNotIn("Solo la primera frase",
                         spoken)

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

    def test_wake_word_command_is_handled_as_a_voice_turn(self):
        app = self._app()
        app.tts = Mock()
        app.handle_user_text = Mock()
        AuraApp._on_wake_word_command(app, "abre spotify")
        app.handle_user_text.assert_called_once_with("abre spotify", voice=True)
        app.tts.say.assert_not_called()

    def test_bare_wake_word_prompts_for_a_command(self):
        app = self._app()
        app.tts = Mock()
        AuraApp._on_wake_word_command(app, "")
        app.tts.say.assert_called_once_with(
            "Dígame, señor. ¿En qué puedo servirle?")

    def test_resume_keeps_hands_free_conversation_active(self):
        app = self._app()
        app.settings = {"voice_input_mode": "wake_word"}
        listener = Mock()
        app.wake_word_listener = listener
        app._wake_conversation = True
        app._resume_wake_word()
        listener.resume.assert_called_once()
        listener.set_followup.assert_called_once_with(True)

    def test_resume_does_not_enable_conversation_without_prior_command(self):
        app = self._app()
        app.settings = {"voice_input_mode": "wake_word"}
        listener = Mock()
        app.wake_word_listener = listener
        app._wake_conversation = False
        app._resume_wake_word()
        listener.resume.assert_called_once()
        listener.set_followup.assert_not_called()

    def test_resume_skips_conversation_enable_in_push_to_talk_mode(self):
        app = self._app()
        app.settings = {"voice_input_mode": "push_to_talk"}
        listener = Mock()
        app.wake_word_listener = listener
        app._wake_conversation = True
        app._resume_wake_word()
        listener.set_followup.assert_not_called()

    def test_wake_command_keeps_conversation_active(self):
        app = self._app()
        app.settings = {}
        app.tts = Mock()
        app.handle_user_text = Mock()
        listener = Mock()
        app.wake_word_listener = listener
        AuraApp._on_wake_word_command(app, "que hora es")
        self.assertTrue(app._wake_conversation)
        listener.set_followup.assert_called_once_with(True)

    def test_speech_start_pauses_without_closing_conversation(self):
        app = self._app()
        listener = Mock()
        app.wake_word_listener = listener
        app._wake_conversation = True
        app._on_speaking_status(True)
        listener.pause.assert_called_once()
        listener.close_followup.assert_not_called()
        self.assertTrue(app._wake_conversation)

    def test_explicit_close_returns_to_wake_word_standby(self):
        app = self._app()
        listener = Mock()
        app.wake_word_listener = listener
        app._wake_conversation = True
        AuraApp._close_wake_conversation(app)
        self.assertFalse(app._wake_conversation)
        listener.set_followup.assert_called_once_with(False)

    def test_voice_command_can_return_to_standby(self):
        app = self._app()
        listener = Mock()
        app.wake_word_listener = listener
        app.tts = Mock()
        AuraApp._on_wake_word_command(app, "espera la palabra Aura")
        self.assertFalse(app._wake_conversation)
        app.handle_user_text.assert_not_called()
        listener.set_followup.assert_called_once_with(False)
        app.tts.say.assert_called_once_with(
            "Como ordene, señor. Esperaré a que vuelva a llamarme.")

    def test_voice_call_commands_control_the_session(self):
        from aura.voice_call import CallState, VoiceCallSession

        app = self._app()
        app.voice_call = VoiceCallSession(on_state=lambda _state: None)
        listener = Mock()
        app.wake_word_listener = listener
        app.tts = Mock()
        app._voice_call_uses_stt = False

        self.assertTrue(AuraApp.start_voice_call(app))
        listener.set_followup.assert_called_once_with(True)
        listener.resume.assert_called_once()
        app.tts.warm.assert_called_once()
        self.assertEqual(app.voice_call.state, CallState.LISTENING)

        self.assertTrue(AuraApp.pause_voice_call(app))
        listener.set_followup.assert_called_with(False)
        listener.pause.assert_called_once()
        app.tts.stop.assert_called()
        self.assertEqual(app.voice_call.state, CallState.PAUSED)

        self.assertTrue(AuraApp.resume_voice_call(app))
        listener.set_followup.assert_called_with(True)
        listener.resume.assert_called_with()
        self.assertEqual(app.voice_call.state, CallState.LISTENING)

        self.assertTrue(AuraApp.end_voice_call(app))
        listener.set_followup.assert_called_with(False)
        self.assertEqual(app.voice_call.state, CallState.INACTIVE)


if __name__ == "__main__":
    unittest.main()
