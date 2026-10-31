import json
import tempfile
import unittest
from pathlib import Path

from aura import config, launcher_defaults


class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        config.set_data_dir_for_tests(Path(self.tmp.name))

    def tearDown(self):
        config.set_data_dir_for_tests(None)
        self.tmp.cleanup()

    def test_settings_roundtrip(self):
        settings = config.Settings()
        settings.ensure_first_run_defaults()
        settings.set("hotkey", "Ctrl+Alt+K")
        reloaded = config.Settings()
        self.assertEqual(reloaded.get("hotkey"), "Ctrl+Alt+K")

    def test_first_run_discovers_apps(self):
        settings = config.Settings()
        settings.ensure_first_run_defaults()
        ids = [entry["id"] for entry in settings.get("apps")]
        self.assertIn("explorer", ids)
        self.assertTrue(all("id" in entry for entry in settings.get("apps")))

    def test_corrupt_settings_ignored(self):
        settings_path = config.settings_path()
        settings_path.parent.mkdir(parents=True, exist_ok=True)
        settings_path.write_text("{corrupt", encoding="utf-8")
        settings = config.Settings()
        self.assertEqual(settings.get("ui_language"), "es")

    def test_config_has_no_secrets(self):
        """Keys belong in Credential Manager; settings.json must not leak."""
        settings = config.Settings()
        settings.set("llm", {"provider": "groq"})
        raw = config.settings_path().read_text(encoding="utf-8")
        data = json.loads(raw)
        # Se miran NOMBRES de clave, no el texto entero: un ajuste legítimo
        # como `agent_max_tokens` contiene "token" y no es una credencial.
        forbidden = {"api_key", "token", "secret", "password"}
        suffixes = ("_api_key", "_token", "_secret", "_password")

        def names(value):
            if isinstance(value, dict):
                for key, item in value.items():
                    yield str(key).lower()
                    yield from names(item)
            elif isinstance(value, list):
                for item in value:
                    yield from names(item)

        for name in names(data):
            self.assertNotIn(name, forbidden, name)
            self.assertFalse(name.endswith(suffixes),
                             f"credencial en settings.json: {name}")


class DiscoveryTests(unittest.TestCase):
    def test_discovery(self):
        apps = launcher_defaults.discover()
        self.assertIsInstance(apps, list)
        for entry in apps:
            self.assertIn("id", entry)
            self.assertIn("aliases", entry)
            self.assertIn("type", entry)
            if entry["available"]:
                self.assertTrue(entry["target"])


if __name__ == "__main__":
    unittest.main()
