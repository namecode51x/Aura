"""Intercept de '/settings' y primos a nivel app (entra por la barra nativa)."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from aura.app import AuraApp
from aura.db import Database
from aura.profile import ProfileStore


class FakeBroadcast:
    def __init__(self):
        self.clients = False
        self.sent = []

    def has_clients(self):
        return self.clients

    def send(self, event, payload=None):
        self.sent.append((event, payload))


def make_app():
    app = AuraApp.__new__(AuraApp)
    app._audit = Mock()
    app.log = Mock()
    broadcast = FakeBroadcast()
    app.window = Mock()
    app.window.broadcast = broadcast
    return app


class SettingsCommandTests(unittest.TestCase):
    def test_settings_words_are_intercepted(self):
        for text in ("/settings", "/ajustes", "/config", "/opciones",
                     "/CONFIGURACION", "/preferencias", "/settings!"):
            with self.subTest(text=text):
                app = make_app()
                with patch.object(AuraApp, "_open_settings_panel") as panel:
                    app.handle_user_text(text)
                panel.assert_called_once()
                app._audit.assert_called_once_with(
                    "intent_decision",
                    "intent=settings_panel decision=fast_path")


class TrayUpdateTests(unittest.TestCase):
    def test_check_updates_uses_native_ui_instead_of_opening_chat(self):
        app = make_app()
        app.show_chat = Mock()
        with patch.object(AuraApp, "show_native") as show_native, \
                patch("aura.app.threading.Thread") as thread:
            AuraApp.tray_check_updates(app)

        show_native.assert_called_once_with()
        app.show_chat.assert_not_called()
        thread.assert_called_once()
        thread.return_value.start.assert_called_once_with()

    def test_update_result_is_visible_without_opening_a_browser(self):
        app = make_app()
        app.tray = Mock()
        app._chat_message = Mock()

        AuraApp._finish_update_step(
            app, SimpleNamespace(toast="", message="Estás al día."))

        app.tray.notify.assert_called_once_with("Estás al día.")
        app._chat_message.assert_called_once_with("system", "Estás al día.")

    def test_update_result_uses_specific_toast_when_available(self):
        app = make_app()
        app.tray = Mock()
        app._chat_message = Mock()

        AuraApp._finish_update_step(
            app, SimpleNamespace(toast="AURA: lista", message="Detalles."))

        app.tray.notify.assert_called_once_with("AURA: lista")


class ChatProfileCommandTests(unittest.TestCase):
    def test_profile_command_is_local_and_does_not_store_name_in_chat(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = Database(Path(tmp) / "aura.db")
            app = AuraApp.__new__(AuraApp)
            app._typing_until = 0.0
            app._audit = Mock()
            app.log = Mock()
            app.db = database
            app.profile = ProfileStore(database)
            app.window = Mock()
            app._chat_message = Mock()
            app.brain = Mock()
            app.brain.secret_command.return_value = SimpleNamespace(
                handled=False, thread_needed=False, message="")

            app.handle_user_text("me llamo Justin")

            self.assertEqual(app.profile.get()["name"], "Justin")
            self.assertEqual(
                app._chat_message.call_args_list[0].args,
                ("user", "Solicitud de cambio del nombre del perfil."))
            app.brain.stream_reply.assert_not_called()
            database.close()


class OpenSettingsPanelTests(unittest.TestCase):
    """El panel de ajustes es NATIVO: vive en la barra PySide6."""

    def test_uses_the_native_bar(self):
        app = make_app()
        app.bar = Mock()
        app.bar.ready = True
        app._open_settings_panel()
        app.bar.show_settings_panel.assert_called_once()

    def test_honest_message_without_bar(self):
        """Sin barra nativa: aviso claro, NUNCA una ventana WebView2."""
        app = make_app()
        app.bar = None
        app._chat_message = Mock()
        app._open_settings_panel()
        app._chat_message.assert_called_once()
        text = app._chat_message.call_args[0][1]
        self.assertIn("barra", text.lower())
        app.window.open_or_wake.assert_not_called()

    def test_settings_commands_mirror_qbar(self):
        """Una sola lista de comandos: app y qbar no se desincronizan."""
        from aura import qbar

        self.assertEqual(qbar.SETTINGS_COMMANDS, AuraApp.SETTINGS_COMMANDS)

    def test_native_integration_action_opens_the_connection_page(self):
        app = make_app()
        app._apply_native_setting("integrations:open", True)
        app.window.post.assert_called_once_with(
            app.window.open_integrations)

    def test_native_overlay_color_updates_live_overlay(self):
        app = make_app()
        app.settings = Mock()
        app.settings.get.return_value = "#FFB25B"
        app.tts = Mock()
        app._apply_native_setting("overlay_color", "#4D9DE0")
        app.settings.set.assert_called_once_with(
            "overlay_color", "#4D9DE0")
        app.tts.configure_overlay.assert_called_once_with(
            overlay_color="#4D9DE0")


class NativeEntryPointTests(unittest.TestCase):
    """La puerta por defecto es la barra; el navegador es el historial."""

    def test_show_native_opens_the_bar_when_ready(self):
        app = make_app()
        app.bar = Mock()
        app.bar.ready = True
        app.show_native()
        app.bar.show_bar.assert_called_once()
        app.window.open_or_wake.assert_not_called()

    def test_show_native_falls_back_honestly_without_bar(self):
        app = make_app()
        app.bar = None
        app.show_native()
        app.window.open_or_wake.assert_called_once()

    def test_show_chat_is_still_the_history_entry(self):
        app = make_app()
        app.show_chat()
        app.window.open_or_wake.assert_called_once()


class NativeSettingPersistenceTests(unittest.TestCase):
    """Cambios hechos DESDE el panel: persisten al instante y honestos."""

    def _app(self):
        app = make_app()
        app.settings = {}
        app.settings_set = None
        app.db = Mock()
        store = {}

        def get(key, default=None):
            return store.get(key, default) if default is not None \
                else store.get(key)

        def set_(key, value):
            store[key] = value

        app.settings = Mock()
        app.settings.get = Mock(side_effect=get)
        app.settings.set = Mock(side_effect=set_)
        app.store = store
        app.window.post = lambda action: action()
        app._chat_message = Mock()
        return app

    def test_persists_plain_setting(self):
        app = self._app()
        app._apply_native_setting("llm_streaming", False)
        self.assertFalse(app.store["llm_streaming"])
        app.db.audit.assert_called_once_with(
            "settings_panel", "llm_streaming=False")

    def test_persists_nested_grant(self):
        app = self._app()
        app._apply_native_setting("grants:open_apps_full", True)
        self.assertEqual(app.store["grants"], {"open_apps_full": True})
        app.db.audit.assert_called_once_with(
            "settings_panel", "grants.open_apps_full=True")

    def test_persists_structured_profile_setting(self):
        app = self._app()
        app.profile = Mock()
        app._apply_native_setting("profile:formality", 5)
        app.profile.update.assert_called_once_with("formality", 5)
        self.assertIn(
            ("profile", "updated=formality"),
            [call.args for call in app.db.audit.call_args_list])

    def test_restart_keys_announce_honestly(self):
        app = self._app()
        app._apply_native_setting("voice_hotkey", "Ctrl+Alt+M")
        app._chat_message.assert_called_once()
        text = app._chat_message.call_args[0][1]
        self.assertIn("reinicies", text)

    def test_untouched_value_is_a_no_op(self):
        app = self._app()
        app.store["tts_volume"] = 0.5
        app._apply_native_setting("tts_volume", 0.5)
        app.settings.set.assert_not_called()
        app.db.audit.assert_not_called()

    def test_autostart_registers_with_windows_immediately(self):
        app = self._app()
        with patch("aura.app.startup_mod.set_windows_startup") as register:
            app._apply_native_setting("autostart", True)
        register.assert_called_once_with(True)
        self.assertTrue(app.store["autostart"])


if __name__ == "__main__":
    unittest.main()
