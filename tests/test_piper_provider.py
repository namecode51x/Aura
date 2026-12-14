"""Pruebas del proveedor Piper local (sin modelo pesado cargado)."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

from aura import tts_provider
from aura.tts_provider import (PiperProvider,
                               ProviderUnavailable,
                               sanitize_piper_config,
                               VoiceOptions)


class FakeSettings:
    def __init__(self, values=None):
        self.values = values or {}

    def get(self, key, default=None):
        return self.values.get(key, default)


class ModelFilesTests(unittest.TestCase):
    def test_missing_model_dir_is_honest(self):
        provider = PiperProvider(settings=FakeSettings(),
                                 model_root=Path(tempfile.gettempdir())
                                 / "aura-tests-no-existe-nya")
        with self.assertRaises(ProviderUnavailable) as ctx:
            provider.check_ready()      # el modelo falta: aviso claro
        self.assertIn("setup_piper", str(ctx.exception))


class SanitizeConfigTests(unittest.TestCase):
    def test_old_enum_string_gets_fixed_with_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "es_MX-ald-medium.onnx.json"
            original = {'phoneme_type': 'PhonemeType.ESPEAK',
                        'audio': {'sample_rate': 22050}}
            path.write_text(json.dumps(original), encoding="utf-8")
            piper_module = ModuleType("piper")
            piper_module.PhonemeType = SimpleNamespace(
                ESPEAK=SimpleNamespace(value="espeak"))
            with patch.dict(sys.modules, {"piper": piper_module}):
                sanitize_piper_config(str(path))
            fixed = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(fixed["phoneme_type"], "espeak")
            backup = path.with_suffix(path.suffix + ".orig")
            self.assertTrue(backup.exists())
            self.assertEqual(json.loads(backup.read_text(encoding="utf-8")),
                             original)

    def test_modern_config_untouched(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "v.json"
            modern = {'phoneme_type': 'espeak', 'audio': {}}
            path.write_text(json.dumps(modern), encoding="utf-8")
            sanitize_piper_config(str(path))
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")),
                             modern)
            self.assertFalse(path.with_suffix(
                path.suffix + ".orig").exists())


class RegistryTests(unittest.TestCase):
    def test_providers_in_registry(self):
        for name in ("edge", "elevenlabs", "openai", "piper"):
            self.assertIn(name, tts_provider.PROVIDERS)


if __name__ == "__main__":
    unittest.main()
