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

    def test_timezone_defaults_to_santiago_and_migrates_old_default(self):
        settings = config.Settings()
        self.assertEqual(settings.get("timezone"), "America/Santiago")

        path = config.settings_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({
            "timezone": "America/Santo_Domingo",
        }), encoding="utf-8")
        migrated = config.Settings()
        self.assertEqual(migrated.get("timezone"), "America/Santiago")
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["timezone"],
                         "America/Santiago")

    def test_first_run_enables_hands_free_voice_input(self):
        settings = config.Settings()
        self.assertEqual(settings.get("voice_input_mode"), "wake_word")
        self.assertTrue(settings.get("wake_word_enabled"))

    def test_updates_are_configured_by_default(self):
        settings = config.Settings()
        update = settings.get("update")
        self.assertTrue(update["enabled"])
        self.assertEqual(update["url"], config.DEFAULT_UPDATE_MANIFEST_URL)

    def test_long_term_conversation_recall_has_a_bounded_default_budget(self):
        memory = config.Settings().get("memory")
        self.assertTrue(memory["enabled"])
        self.assertTrue(memory["embeddings_enabled"])
        self.assertEqual(memory["recall_items"], 8)
        self.assertEqual(memory["recall_chars"], 4000)
        self.assertEqual(memory["history_turns"], 20)
        self.assertEqual(memory["history_chars"], 14000)

    def test_legacy_recall_defaults_are_migrated_but_custom_values_stay(self):
        path = config.settings_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({
            "memory": {"recall_items": 4, "recall_chars": 1200},
        }), encoding="utf-8")
        settings = config.Settings()
        self.assertEqual(settings.get("memory")["recall_items"], 8)
        self.assertEqual(settings.get("memory")["recall_chars"], 4000)
        self.assertTrue(settings.get("memory")["embeddings_enabled"])
        saved = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(saved["memory"]["recall_items"], 8)
        self.assertEqual(saved["memory"]["recall_chars"], 4000)

        settings.set("memory", {"recall_items": 2, "recall_chars": 500,
                                "embeddings_enabled": False})
        self.assertEqual(config.Settings().get("memory")["recall_items"], 2)
        self.assertEqual(config.Settings().get("memory")["recall_chars"], 500)
        self.assertFalse(config.Settings().get("memory")["embeddings_enabled"])

    def test_legacy_empty_update_url_gets_default_but_explicit_disable_stays(self):
        path = config.settings_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({
            "update": {"url": "", "auto_download": True},
        }), encoding="utf-8")
        settings = config.Settings()
        update = settings.get("update")
        self.assertTrue(update["enabled"])
        self.assertEqual(update["url"], config.DEFAULT_UPDATE_MANIFEST_URL)

        settings.set("update", {"url": "", "enabled": False})
        reloaded = config.Settings()
        self.assertFalse(reloaded.get("update")["enabled"])
        self.assertEqual(reloaded.get("update")["url"], "")

    def test_default_persona_is_integrated_and_addresses_the_user(self):
        settings = config.Settings()
        self.assertIsNone(settings.get("jarvis_mode"))
        self.assertEqual(settings.get("persona_humor"), "off")
        self.assertIn("mujer", settings.get("persona_prompt"))
        self.assertIn("señor", settings.get("persona_prompt"))
        self.assertTrue(all(
            "señor" in item.lower()
            for item in settings.get("acknowledgements")))

    def test_legacy_persona_settings_are_migrated(self):
        path = config.settings_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        from aura.persona import LEGACY_DEFAULT_PERSONA_PROMPT

        path.write_text(json.dumps({
            "jarvis_mode": False,
            "persona_prompt": LEGACY_DEFAULT_PERSONA_PROMPT,
        }), encoding="utf-8")
        settings = config.Settings()
        self.assertIsNone(settings.get("jarvis_mode"))
        settings.save()
        stored = json.loads(path.read_text(encoding="utf-8"))
        self.assertNotIn("jarvis_mode", stored)
        self.assertEqual(stored["persona_prompt"],
                         config.DEFAULT_SETTINGS["persona_prompt"])
        self.assertIn("señor", settings.get("persona_prompt"))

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
