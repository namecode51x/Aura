import unittest
from types import SimpleNamespace

from aura.stt import STTError, STTListener


class FakeSecrets:
    def __init__(self, key):
        self.key = key

    def get_key(self, provider):
        assert provider == "groq"
        return self.key


class FakeResponse:
    def __init__(self, status_code=200, text="texto reconocido"):
        self.status_code = status_code
        self._text = text

    def json(self):
        return {"text": self._text}


class FakeAudio:
    def get_wav_data(self):
        return b"wav-bytes-kept-in-memory"


class GroqTranscriptionTests(unittest.TestCase):
    def test_sends_in_memory_wav_using_the_users_key(self):
        calls = []

        def http(url, **kwargs):
            calls.append((url, kwargs))
            return FakeResponse()

        listener = STTListener.__new__(STTListener)
        listener._secrets = FakeSecrets("user-key-not-for-logs")
        listener._http = http
        listener.language = "es"
        text = listener._recognize_groq(FakeAudio())
        self.assertEqual(text, "texto reconocido")
        url, kwargs = calls[0]
        self.assertEqual(url, STTListener.GROQ_TRANSCRIPTION_URL)
        self.assertEqual(
            kwargs["headers"]["Authorization"],
            "Bearer user-key-not-for-logs")
        self.assertEqual(kwargs["files"]["file"][1], b"wav-bytes-kept-in-memory")
        self.assertEqual(kwargs["data"]["model"], "whisper-large-v3-turbo")
        self.assertEqual(kwargs["data"]["language"], "es")

    def test_missing_key_fails_before_http_request(self):
        calls = []
        listener = STTListener.__new__(STTListener)
        listener._secrets = FakeSecrets(None)
        listener._http = lambda *args, **kwargs: calls.append(args)
        listener.language = "es"
        with self.assertRaisesRegex(STTError, "propia clave Groq"):
            listener._recognize_groq(FakeAudio())
        self.assertEqual(calls, [])

    def test_rate_limit_is_an_explicit_error_without_response_body(self):
        listener = STTListener.__new__(STTListener)
        listener._secrets = FakeSecrets("key")
        listener._http = lambda *args, **kwargs: FakeResponse(
            status_code=429, text="private provider response")
        listener.language = "es"
        with self.assertRaisesRegex(STTError, "límite"):
            listener._recognize_groq(FakeAudio())

    def test_empty_transcription_is_not_reported_as_success(self):
        listener = STTListener.__new__(STTListener)
        listener._secrets = FakeSecrets("key")
        listener._http = lambda *args, **kwargs: FakeResponse(text="  ")
        listener.language = "es"
        with self.assertRaisesRegex(STTError, "No se entendió"):
            listener._recognize_groq(FakeAudio())


if __name__ == "__main__":
    unittest.main()
