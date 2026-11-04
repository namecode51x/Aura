"""Proveedores de voz cloud con HTTP falso: sin claves ni red reales."""

import tempfile
import unittest

from aura.tts_provider import (ElevenLabsProvider,
                               OpenAIProvider,
                               ProviderUnavailable,
                               VoiceOptions)


class FakeSecrets:
    def __init__(self, keys=None):
        self.keys = keys or {}

    def get_key(self, provider):
        return self.keys.get(provider)


class FakeSettings:
    def __init__(self, values=None):
        self.values = values or {}

    def get(self, key, default=None):
        return self.values.get(key, default)


class FakeResponse:
    def __init__(self, status_code=200, content=b""):
        self.status_code = status_code
        self.content = content


class FakeHttp:
    """requests.post falsificado, scriptado y registrado."""

    def __init__(self, script):
        self.script = list(script)
        self.calls = []

    def __call__(self, url, headers=None, json=None, timeout=None, **kw):
        self.calls.append((url, headers, json))
        item = self.script.pop(0) if self.script else None
        if isinstance(item, Exception):
            raise item
        return item


class ApiKeyTests(unittest.TestCase):
    def test_missing_key_is_honest(self):
        provider = ElevenLabsProvider(secrets=FakeSecrets())
        with self.assertRaises(ProviderUnavailable) as ctx:
            provider._key()
        self.assertIn("clave de elevenlabs", str(ctx.exception))

    def test_env_fallback(self):
        import os

        old = os.environ.get("AURA_ELEVENLABS_API_KEY")
        os.environ["AURA_ELEVENLABS_API_KEY"] = "  el_test_key_12  "
        try:
            self.assertEqual(
                ElevenLabsProvider(secrets=FakeSecrets())._key(),
                "el_test_key_12")
        finally:
            if old is None:
                os.environ.pop("AURA_ELEVENLABS_API_KEY", None)
            else:
                os.environ["AURA_ELEVENLABS_API_KEY"] = old


class ElevenLabsTests(unittest.TestCase):
    def test_synthesize_pcm_24k(self):
        pcm = bytes([0, 0, 255, 127]) * 4
        http = FakeHttp([FakeResponse(200, pcm)])
        provider = ElevenLabsProvider(
            secrets=FakeSecrets({"elevenlabs": "el_key_0000"}),
            http=http,
            settings=FakeSettings())
        clip = provider.synthesize("hola", VoiceOptions())
        # PCM crudo: sin decodificar, mismo tamano de bytes
        self.assertEqual(len(clip.pcm), len(pcm) // 2)
        self.assertEqual(clip.sample_rate, 24000)
        url, headers, body = http.calls[0]
        self.assertIn("output_format=pcm_24000", url)
        self.assertEqual(headers.get("xi-api-key"), "el_key_0000")
        self.assertEqual(body["text"], "hola")

    def test_auth_error_is_spoken_honestly(self):
        provider = ElevenLabsProvider(
            secrets=FakeSecrets({"elevenlabs": "bad_key_000"}),
            http=FakeHttp([FakeResponse(401)]))
        with self.assertRaises(ProviderUnavailable) as ctx:
            provider.synthesize("hola", VoiceOptions())
        self.assertIn("401", str(ctx.exception))


class OpenAITests(unittest.TestCase):
    def test_synthesize_decodes_wav(self):
        # WAV minimo mono 16-bit 24k, 2 muestras silencio + una tonal
        import math
        import struct
        import wave
        import io

        buf = io.BytesIO()
        with wave.open(buf, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(24000)
            frames = b"".join(struct.pack("<h", int(8000 * math.sin(2 * math.pi * 440 * i / 24000)))
                              for i in range(2400))   # 0.1 s a 440 Hz
            wav.writeframes(frames)
        http = FakeHttp([FakeResponse(200, buf.getvalue())])
        provider = OpenAIProvider(
            secrets=FakeSecrets({"openai": "oa_key_00000"}),
            http=http,
            settings=FakeSettings())
        clip = provider.synthesize("hola", VoiceOptions(speed=1.2))
        self.assertEqual(clip.sample_rate, 24000)
        self.assertGreater(len(clip.pcm), 100)
        url, headers, body = http.calls[0]
        self.assertTrue(url.endswith("/audio/speech"))
        self.assertEqual(headers.get("Authorization"), "Bearer oa_key_00000")
        self.assertEqual(body["voice"], "nova")
        self.assertEqual(body["speed"], 1.2)

    def test_rate_limit_is_spoken_honestly(self):
        provider = OpenAIProvider(
            secrets=FakeSecrets({"openai": "oa_key_00000"}),
            http=FakeHttp([FakeResponse(429)]))
        with self.assertRaises(ProviderUnavailable) as ctx:
            provider.synthesize("hola", VoiceOptions())
        self.assertIn("rate limit", str(ctx.exception))


class SecretsRegistryTests(unittest.TestCase):
    def test_provider_ids_include_voice_clouds(self):
        from aura.secrets import PROVIDER_IDS

        self.assertIn("elevenlabs", PROVIDER_IDS)
        self.assertIn("openai", PROVIDER_IDS)


if __name__ == "__main__":
    unittest.main()
