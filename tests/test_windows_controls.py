import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from aura.app import AuraApp
from aura.skills.power_control import execute as execute_power
from aura.skill_registry import SkillContext


class WindowsControlSimulationTests(unittest.TestCase):
    def test_close_app_uses_graceful_taskkill_after_skill_consent(self):
        app = AuraApp.__new__(AuraApp)
        app.apps = SimpleNamespace(resolve=lambda _name: None)
        app._running_processes_for = Mock(return_value=["Discord.exe"])
        app.db = SimpleNamespace(audit=Mock())
        app._chat_message = Mock()
        with patch("aura.app.subprocess.run",
                   return_value=SimpleNamespace(returncode=0)) as run:
            success, message = app._close_app("Discord", report=False)
        self.assertTrue(success)
        self.assertIn("cambios sin guardar", message)
        self.assertEqual(run.call_args.args[0],
                         ["taskkill", "/IM", "Discord.exe"])

    def test_protected_process_is_never_closed(self):
        app = AuraApp.__new__(AuraApp)
        app.apps = SimpleNamespace(
            resolve=lambda _name: SimpleNamespace(
                name="Windows", target="C:\\Windows\\System32\\winlogon.exe"))
        app.db = SimpleNamespace(audit=Mock())
        app._chat_message = Mock()
        with patch("aura.app.subprocess.run") as run:
            success, message = app._close_app("Windows", report=False)
        self.assertFalse(success)
        self.assertIn("protegido", message)
        run.assert_not_called()

    def test_power_skill_only_uses_the_existing_executor_contract(self):
        class FakeApp:
            def __init__(self):
                self._pending_power = None

            def _power_confirm(self, *, announce):
                self.assert_silent = not announce
                return "Windows confirmó el apagado: quedan 1800 segundos."

        fake = FakeApp()
        context = SkillContext(data={"app": fake})
        outcome = execute_power(
            {"action": "shutdown", "delay_seconds": 1800}, context)
        self.assertTrue(outcome.success)
        self.assertTrue(fake.assert_silent)
        self.assertEqual(fake._pending_power[1:], ("shutdown", 1800))


if __name__ == "__main__":
    unittest.main()
