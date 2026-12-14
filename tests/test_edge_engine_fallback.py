import unittest
from queue import Queue
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from aura.edge_engine import EdgeEngine, _DONE
from aura.tts_provider import (AudioClip, EdgeTTSProvider,
                               ProviderUnavailable,
                               SpeechContinuationError)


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

    def test_midstream_synthesis_failure_reports_unsaid_sentences(self):
        np = pytest.importorskip("numpy")

        class FakeStream:
            def __init__(self, **_kwargs):
                self.writes = []

            def start(self):
                pass

            def write(self, data):
                self.writes.append(data)

            def stop(self):
                pass

            def close(self):
                pass

        class FakeAnalyzer:
            def analyze(self, _data, _sample_rate):
                return {"rms": 0.0, "bands": [0.0] * 7}

            def reset(self):
                pass

        class FakePublisher:
            def levels(self, _levels):
                pass

        settings = FakeSettings()
        engine = EdgeEngine(settings)
        engine._analyzer = FakeAnalyzer()
        engine._sentences = ["Primera frase.", "Segunda frase."]
        out = Queue()
        out.put(AudioClip(np.ones(240, dtype=np.int16), 24000))
        out.put(ProviderUnavailable("sin internet"))
        out.put(_DONE)
        fake_sounddevice = SimpleNamespace(OutputStream=FakeStream)

        with patch.dict("sys.modules", {"sounddevice": fake_sounddevice}):
            with self.assertRaises(SpeechContinuationError) as ctx:
                engine._play_clips(out, FakePublisher(), Event())

        self.assertEqual(ctx.exception.remaining_text, "Segunda frase.")

    def test_midstream_failure_uses_system_voice_for_remaining_text(self):
        from aura.tts import SpeechWorker

        class ContinuationEngine:
            def say(self, _text):
                pass

            def runAndWait(self):
                raise SpeechContinuationError(
                    "synthesis interrupted", "Segunda frase.")

        class Settings:
            def get(self, key, default=None):
                return {"tts_engine": "edge"}.get(key, default)

        worker = SpeechWorker(Settings(), engine_factory=ContinuationEngine)
        with patch.object(worker, "_note_fallback"), \
                patch.object(worker, "_speak_sapi_once") as fallback:
            worker._speak_one("Primera frase. Segunda frase.")

        fallback.assert_called_once_with("Segunda frase.")


if __name__ == "__main__":
    unittest.main()
