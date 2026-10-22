import unittest
from unittest.mock import patch

from aura.edge_engine import EdgeEngine
from aura.tts_provider import (AudioClip, EdgeTTSProvider,
                               ProviderUnavailable)


class FakeSettings:
    def get(self, key, default=None):
        return default


class FakeEdgeTTS:
    @staticmethod
    async def list_voices():
        return [
            {"Locale": "es-ES", "ShortName": "voice-from-runtime-es"},
            {"Locale": "es-DO", "ShortName": "voice-from-runtime-do"},
        ]


class DynamicVoiceTests(unittest.TestCase):
    def setUp(self):
        self.original = EdgeTTSProvider._voice_cache
        EdgeTTSProvider._voice_cache = ()

    def tearDown(self):
        EdgeTTSProvider._voice_cache = self.original

    def test_prefers_dominican_spanish_voice_discovered_dynamically(self):
        self.assertEqual(
            EdgeTTSProvider._discover_voice(FakeEdgeTTS),
            "voice-from-runtime-do")


class OfflineFallbackTests(unittest.TestCase):
    def test_edge_failure_uses_piper_before_system_fallback(self):
        class BrokenEdge(EdgeTTSProvider):
            def synthesize(self, text, options):
                raise ProviderUnavailable("edge provider unavailable")

        expected = AudioClip(pcm=b"audio", sample_rate=24000)

        class FakePiper:
            def __init__(self, settings):
                self.settings = settings

            def synthesize(self, text, options):
                return expected

        engine = EdgeEngine(FakeSettings(), provider=BrokenEdge())
        with patch("aura.edge_engine.PiperProvider", FakePiper):
            clip = engine._synthesize(engine._provider, "hola")
        self.assertIs(clip, expected)


if __name__ == "__main__":
    unittest.main()
