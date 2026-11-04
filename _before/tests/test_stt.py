import threading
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
    def __init__(self):
        self.convert = None

    def get_wav_data(self, **kwargs):
        self.convert = kwargs
        return b"wav-bytes-kept-in-memory"


def groq_listener(http, key="key"):
    listener = STTListener.__new__(STTListener)
    listener._secrets = FakeSecrets(key)
    listener._http = http
    listener.language = "es"
    listener.model = "whisper-large-v3-turbo"
    listener.context_prompt = "Aura, Vyncs, Notion"
    return listener


class GroqTranscriptionTests(unittest.TestCase):
    def test_sends_in_memory_wav_using_the_users_key(self):
        calls = []

        def http(url, **kwargs):
            calls.append((url, kwargs))
            return FakeResponse()

        listener = groq_listener(http, key="user-key-not-for-logs")
        audio = FakeAudio()
        text = listener._recognize_groq(audio)
        self.assertEqual(text, "texto reconocido")
        url, kwargs = calls[0]
        self.assertEqual(url, STTListener.GROQ_TRANSCRIPTION_URL)
        self.assertEqual(
            kwargs["headers"]["Authorization"],
            "Bearer user-key-not-for-logs")
        self.assertEqual(kwargs["files"]["file"][1], b"wav-bytes-kept-in-memory")
        self.assertEqual(kwargs["data"]["model"], "whisper-large-v3-turbo")
        self.assertEqual(kwargs["data"]["language"], "es")
        # lo que hace que acierte nombres propios y no "creative"
        self.assertEqual(kwargs["data"]["prompt"], "Aura, Vyncs, Notion")
        self.assertEqual(kwargs["data"]["temperature"], 0)
        self.assertEqual(audio.convert,
                         {"convert_rate": 16000, "convert_width": 2})

    def test_missing_key_fails_before_http_request(self):
        calls = []
        listener = groq_listener(lambda *args, **kwargs: calls.append(args),
                                 key=None)
        with self.assertRaisesRegex(STTError, "propia clave Groq"):
            listener._recognize_groq(FakeAudio())
        self.assertEqual(calls, [])

    def test_rate_limit_is_an_explicit_error_without_response_body(self):
        listener = groq_listener(
            lambda *args, **kwargs: FakeResponse(
                status_code=429, text="private provider response"))
        with self.assertRaisesRegex(STTError, "límite"):
            listener._recognize_groq(FakeAudio())

    def test_empty_transcription_is_not_reported_as_success(self):
        listener = groq_listener(
            lambda *args, **kwargs: FakeResponse(text="  "))
        with self.assertRaisesRegex(STTError, "No se entendió"):
            listener._recognize_groq(FakeAudio())

    def test_silence_hallucinations_are_discarded(self):
        for invented in (
                "¡Gracias por ver el video!",
                "Subtítulos realizados por la comunidad de Amara.org",
                "Thanks for watching!"):
            with self.subTest(invented=invented):
                self.assertEqual(
                    STTListener._clean_transcript(invented), "")

    def test_a_real_sentence_mentioning_the_video_is_kept(self):
        text = "Gracias por ver el video, ahora dime qué hacemos hoy"
        self.assertEqual(STTListener._clean_transcript(text), text)

    def test_only_punctuation_is_not_text(self):
        self.assertEqual(STTListener._clean_transcript("  ... ¡!  "), "")


class FakeMic:
    def __enter__(self):
        return object()

    def __exit__(self, *args):
        return False


class FakeRecognizer:
    def __init__(self):
        self.adjust_calls = 0

    def adjust_for_ambient_noise(self, source, duration=0.4):
        self.adjust_calls += 1

    def listen(self, source, timeout=None, phrase_time_limit=None):
        return object()

    def recognize_google(self, audio, language="es"):
        return "hola"


class PauseGateTests(unittest.TestCase):
    def test_pause_and_resume_toggle_the_listening_gate(self):
        listener = STTListener.__new__(STTListener)
        listener._paused = threading.Event()
        self.assertFalse(listener.is_paused())
        listener.pause()
        self.assertTrue(listener.is_paused())
        listener.resume()
        self.assertFalse(listener.is_paused())


class CalibrationTests(unittest.TestCase):
    def test_ambient_noise_is_calibrated_once_per_session(self):
        listener = STTListener.__new__(STTListener)
        listener.backend = "google"
        listener.language = "es"
        listener._http = None
        listener._init_error = None
        listener._calibrated = False
        listener._microphone = FakeMic()
        listener._recognizer = FakeRecognizer()
        self.assertEqual(listener.listen_once(), "hola")
        self.assertEqual(listener.listen_once(), "hola")
        self.assertEqual(listener._recognizer.adjust_calls, 1)


if __name__ == "__main__":
    unittest.main()
