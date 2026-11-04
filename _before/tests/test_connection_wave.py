"""Startup-wave gates, provider check, and temporary Qt window cleanup."""

import os
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from aura import connection_wave


class ConnectionWaveDecisionTests(unittest.TestCase):
    def setUp(self):
        self.settings = {
            "connection_wave_enabled": True,
            "connection_wave_play_on": "every_start",
            "connection_wave_last_played_at": 0,
        }
        self.context = {
            "connection_ok": True,
            "previous_connection_ok": None,
            "windows_sign_in": False,
            "now": 1000,
            "fullscreen": False,
        }

    def decide(self, **overrides):
        context = {**self.context, **overrides}
        return connection_wave.decide_play(self.settings, **context)

    def test_success_plays_once_after_core_connection_succeeds(self):
        self.assertEqual(self.decide(), (True, "play"))
        self.assertEqual(self.decide(connection_ok=False),
                         (False, "connection_failed"))

    def test_settings_and_environment_skip_reasons(self):
        self.settings["connection_wave_enabled"] = False
        self.assertEqual(self.decide(), (False, "disabled"))
        self.settings["connection_wave_enabled"] = True
        self.assertEqual(self.decide(fullscreen=True), (False, "fullscreen"))
        self.settings["connection_wave_play_on"] = "never"
        self.assertEqual(self.decide(), (False, "never"))

    def test_the_wave_owes_nothing_to_system_reduced_animations(self):
        """El veto por 'reducir animaciones' de Windows FUE RETIRADO: es un
        efecto que el usuario activa en AURA (su toggle propio); el gate
        sistematico bloqueaba la onda SIEMPRE en equipos con animaciones
        off (bug reportado 2026-10-22). Fullscreen sigue vetando."""
        self.assertEqual(
            connection_wave.decide_play(
                self.settings, connection_ok=True,
                previous_connection_ok=None, windows_sign_in=False,
                now=1000, fullscreen=False),
            (True, "play"))

    def test_cooldown_and_trigger_modes(self):
        self.settings["connection_wave_last_played_at"] = 950
        self.assertEqual(self.decide(), (False, "cooldown"))
        self.settings["connection_wave_last_played_at"] = 0
        self.settings["connection_wave_play_on"] = "windows_sign_in"
        self.assertEqual(self.decide(), (False, "not_windows_sign_in"))
        self.assertEqual(self.decide(windows_sign_in=True), (True, "play"))
        self.settings["connection_wave_play_on"] = "reconnection"
        self.assertEqual(self.decide(), (False, "not_reconnection"))
        self.assertEqual(self.decide(previous_connection_ok=False),
                         (True, "play"))


class StartupConnectionGateTests(unittest.TestCase):
    class Settings:
        def __init__(self):
            self.values = {
                "connection_wave_enabled": True,
                "connection_wave_play_on": "every_start",
                "connection_wave_last_played_at": 0,
                "connection_wave_last_connection_ok": None,
            }

        def get(self, key, default=None):
            return self.values.get(key, default)

        def set(self, key, value):
            self.values[key] = value

        def all_values(self):
            return dict(self.values)

    def make_app(self, provider_ok):
        from aura.app import AuraApp

        app = AuraApp.__new__(AuraApp)
        app.settings = self.Settings()
        app.hotkey_worker = Mock(registered_ok=True)
        app.brain = SimpleNamespace(
            llm=SimpleNamespace(check_connection=Mock(
                return_value=provider_ok)))
        app.args = SimpleNamespace(windows_sign_in=False)
        app._shutdown_event = threading.Event()
        app.log = Mock()
        app.bar = Mock(ready=True)
        return app

    def test_failed_provider_check_never_requests_success_wave(self):
        app = self.make_app(False)
        with patch.object(connection_wave, "foreground_is_fullscreen",
                          return_value=False):
            app._check_connection_and_play_wave()
        app.brain.llm.check_connection.assert_called_once_with(timeout=3.0)
        app.bar.play_connection_wave.assert_not_called()
        self.assertFalse(app.settings.get("connection_wave_last_connection_ok"))

    def test_registered_hotkey_and_live_provider_request_wave(self):
        app = self.make_app(True)
        with patch.object(connection_wave, "foreground_is_fullscreen",
                          return_value=False):
            app._check_connection_and_play_wave()
        app.bar.play_connection_wave.assert_called_once()
        self.assertTrue(app.settings.get("connection_wave_last_connection_ok"))


class ProviderCheckTests(unittest.TestCase):
    def test_authenticated_models_check_does_not_generate_completion(self):
        from aura.llm import LLMClient

        secrets = Mock()
        secrets.get_key.return_value = "test-key-not-real"
        response = Mock(status_code=200)
        client = LLMClient(secrets)
        with patch("requests.get", return_value=response) as get:
            self.assertTrue(client.check_connection(timeout=1.5))
        self.assertTrue(get.call_args.args[0].endswith("/models"))
        self.assertEqual(get.call_args.kwargs["timeout"], 1.5)

    def test_unreachable_or_unauthorized_provider_is_not_success(self):
        from aura.llm import LLMClient

        secrets = Mock()
        secrets.get_key.return_value = "test-key-not-real"
        with patch("requests.get", return_value=Mock(status_code=401)):
            self.assertFalse(LLMClient(secrets).check_connection())


class ClickThroughStyleTests(unittest.TestCase):
    def test_required_extended_window_styles_are_set(self):
        class FakeUser32:
            def __init__(self):
                self.style = 0x00000001
                self.position_flags = 0

            def GetWindowLongPtrW(self, _hwnd, _index):
                return self.style

            def GetWindowLongW(self, hwnd, index):
                return self.GetWindowLongPtrW(hwnd, index)

            def SetWindowLongPtrW(self, _hwnd, _index, style):
                old_style = self.style
                self.style = style
                return old_style

            def SetWindowLongW(self, hwnd, index, style):
                return self.SetWindowLongPtrW(hwnd, index, style)

            def SetWindowPos(self, _hwnd, _after, _x, _y, _cx, _cy, flags):
                self.position_flags = flags
                return True

        user32 = FakeUser32()
        with patch.object(connection_wave.os, "name", "nt"):
            self.assertTrue(connection_wave.apply_click_through_styles(
                123, user32))
        required = (connection_wave._WIN_EX_LAYERED
                    | connection_wave._WIN_EX_TRANSPARENT
                    | connection_wave._WIN_EX_NOACTIVATE
                    | connection_wave._WIN_EX_TOOLWINDOW)
        self.assertEqual(user32.style & required, required)
        self.assertTrue(user32.position_flags & 0x0010)  # SWP_NOACTIVATE


class ConnectionWaveQtTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def test_progress_and_overlay_cleanup_after_animation(self):
        from PySide6.QtCore import QEvent

        manager = connection_wave.ConnectionWaveManager(connection_wave.WAVE_ACCENT)
        with (patch.object(connection_wave, "foreground_is_fullscreen",
                           return_value=False),
              patch.object(connection_wave._WaveWindow,
                           "_get_last_input_tick", return_value=None)):
            manager._start_wave({
                "connection_wave_duration": "short",
                "connection_wave_monitors": "cursor",
            })
        animation = manager._animation
        self.assertIsNotNone(animation)
        self.assertEqual(animation.duration(), 1800)
        self.assertEqual(manager.active_window_count(), 1)
        animation.setCurrentTime(900)
        self.app.processEvents()
        self.assertAlmostEqual(manager._windows[0]._progress, 0.5, places=2)
        animation.setCurrentTime(1800)
        self.app.processEvents()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.assertIsNone(manager._animation)
        self.assertEqual(manager.active_window_count(), 0)
        self.assertFalse(any(type(widget).__name__ == "_WaveWindow"
                             for widget in self.app.topLevelWidgets()))
        manager.deleteLater()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_paint_event_renders_all_hud_layers_without_exceptions(self):
        """Gate anti-regresion: paintEvent se ejecuta DE VERDAD (render en
        4 fases). Un QColor(tuple) muere silencioso en offscreen y deja la
        onda invisible (bug real 2026-10-22 en pantalla real)."""
        from PySide6.QtGui import QPixmap

        manager = connection_wave.ConnectionWaveManager(connection_wave.WAVE_ACCENT)
        with (patch.object(connection_wave, "foreground_is_fullscreen",
                           return_value=False),
              patch.object(connection_wave._WaveWindow,
                           "_get_last_input_tick", return_value=None)):
            manager._start_wave({
                "connection_wave_duration": "normal",
                "connection_wave_monitors": "cursor",
            })
            window = manager._windows[0]
            pixmap = QPixmap(window.size())
            for phase in (0.05, 0.3, 0.55, 0.8):
                window._set_progress(phase)
                window.render(pixmap)   # lanza si paintEvent explota
            for phase in (0.5, 0.85):   # echo + readout + status text paths
                window._set_progress(phase)
                window.render(pixmap)
            manager.stop()
            self.app.processEvents()

    def test_recent_user_input_cancels_without_intercepting_it(self):
        from PySide6.QtCore import QEvent

        manager = connection_wave.ConnectionWaveManager(connection_wave.WAVE_ACCENT)
        with (patch.object(connection_wave, "foreground_is_fullscreen",
                           return_value=False),
              patch.object(connection_wave._WaveWindow,
                           "_get_last_input_tick", side_effect=[10, 11])):
            manager._start_wave({
                "connection_wave_duration": "short",
                "connection_wave_monitors": "cursor",
            })
            animation = manager._animation
            self.assertIsNotNone(animation)
            animation.setCurrentTime(100)
        self.app.processEvents()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.assertIsNone(manager._animation)
        self.assertEqual(manager.active_window_count(), 0)
        manager.deleteLater()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_bar_open_slot_runs_while_wave_animation_is_active(self):
        from PySide6.QtCore import (QAbstractAnimation, QEvent, QMetaObject,
                                    Qt)
        from aura import qbar

        manager = connection_wave.ConnectionWaveManager(connection_wave.WAVE_ACCENT)
        with (patch.object(connection_wave, "foreground_is_fullscreen",
                           return_value=False),
              patch.object(connection_wave._WaveWindow,
                           "_get_last_input_tick", return_value=None)):
            manager._start_wave({
                "connection_wave_duration": "normal",
                "connection_wave_monitors": "cursor",
            })
            animation = manager._animation
            window_class = qbar.build_bar_window(
                anim_ms=0, forced_effect="painted")
            bar = window_class(on_submit=None)
            self.assertTrue(QMetaObject.invokeMethod(
                bar, "open_bar", Qt.ConnectionType.QueuedConnection))
            self.app.processEvents()
            self.assertTrue(bar.isVisible())
            self.assertEqual(animation.state(),
                             QAbstractAnimation.State.Running)
            bar.close_without_send()
            manager.stop()
        self.app.processEvents()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        bar.deleteLater()
        manager.deleteLater()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)


if __name__ == "__main__":
    unittest.main()
