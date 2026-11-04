import subprocess
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from aura.app import AuraApp


class FakeSettings:
    def __init__(self, enabled=True):
        self.enabled = enabled

    def get(self, key, default=None):
        if key == "power_commands_enabled":
            return self.enabled
        return default


def make_app(action="shutdown", enabled=True):
    app = AuraApp.__new__(AuraApp)
    app.settings = FakeSettings(enabled)
    app._pending_power = (time.monotonic(), action)
    app._power_scheduled = False
    app._power_countdown_timers = []
    app._chat_message = Mock()
    app._audit = Mock()
    app.log = Mock()
    return app


class PowerSafetyTests(unittest.TestCase):
    def test_confirmation_runs_only_fixed_30_second_shutdown(self):
        app = make_app()
        with patch("aura.app.subprocess.run",
                   return_value=SimpleNamespace(returncode=0, stderr="",
                                                stdout="")) as run:
            with patch.object(app, "_schedule_power_countdown") as countdown:
                app._power_confirm()
        run.assert_called_once_with(
            ["shutdown", "/s", "/t", "30", "/c",
             "Aura: apagado pedido por ti"],
            capture_output=True, text=True, timeout=15)
        countdown.assert_called_once_with("shutdown")
        self.assertTrue(app._power_scheduled)
        app._chat_message.assert_called_once()

    def test_restart_uses_fixed_restart_switch(self):
        app = make_app("restart")
        with patch("aura.app.subprocess.run",
                   return_value=SimpleNamespace(returncode=0, stderr="",
                                                stdout="")) as run:
            with patch.object(app, "_schedule_power_countdown"):
                app._power_confirm()
        self.assertEqual(run.call_args.args[0][:4],
                         ["shutdown", "/r", "/t", "30"])

    def test_shutdown_confirmation_phrase_cannot_confirm_restart(self):
        app = make_app("restart")
        with patch("aura.app.subprocess.run") as run:
            app._power_confirm(expected_action="shutdown")
        run.assert_not_called()
        self.assertEqual(app._pending_power[1], "restart")

    def test_sleep_uses_fixed_windows_call_after_confirmation(self):
        app = make_app("sleep")
        with patch("aura.app.subprocess.run",
                   return_value=SimpleNamespace(returncode=0)) as run:
            app._power_confirm()
        run.assert_called_once_with(
            ["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"],
            capture_output=True, text=True, timeout=15)
        app._audit.assert_called_once_with("power", "sleep confirmado y ejecutado")

    def test_disabled_power_commands_never_call_windows(self):
        app = make_app(enabled=False)
        with patch("aura.app.subprocess.run") as run:
            app._power_confirm()
        run.assert_not_called()
        self.assertIsNone(app._pending_power)

    def test_cancel_before_confirmation_never_calls_windows(self):
        app = make_app()
        with patch("aura.app.subprocess.run") as run:
            app._power_cancel()
        run.assert_not_called()
        self.assertIsNone(app._pending_power)

    def test_cancel_during_countdown_uses_only_shutdown_abort(self):
        app = make_app()
        app._pending_power = None
        app._power_scheduled = True
        timer = Mock()
        app._power_countdown_timers = [timer]
        with patch("aura.app.subprocess.run",
                   return_value=SimpleNamespace(returncode=0)) as run:
            app._power_cancel()
        run.assert_called_once_with(
            ["shutdown", "/a"], capture_output=True, text=True, timeout=15)
        timer.cancel.assert_called_once()
        self.assertFalse(app._power_scheduled)

    def test_expired_confirmation_never_calls_windows(self):
        app = make_app()
        app._pending_power = (
            time.monotonic() - app.POWER_CONFIRM_WINDOW_S - 1, "shutdown")
        with patch("aura.app.subprocess.run") as run:
            app._power_confirm()
        run.assert_not_called()
        self.assertIsNone(app._pending_power)

    def test_delayed_shutdown_keeps_requested_delay_and_is_cancelable(self):
        app = make_app()
        app._pending_power = (time.monotonic(), "shutdown", 1800)
        with patch("aura.app.subprocess.run",
                   return_value=SimpleNamespace(returncode=0, stderr="",
                                                stdout="")) as run:
            with patch.object(app, "_schedule_power_countdown") as countdown:
                message = app._power_confirm(announce=False)
        self.assertEqual(run.call_args.args[0][0:4],
                         ["shutdown", "/s", "/t", "1800"])
        countdown.assert_called_once_with("shutdown", 1800)
        self.assertIn("1800 segundos", message)


if __name__ == "__main__":
    unittest.main()
