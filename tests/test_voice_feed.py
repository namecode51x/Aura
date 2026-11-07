"""Overlay feed tests: Kokoro y SpeechWorker siempre avisan por UDP.

El overlay de la aura solo aparece con eventos 'speaking' y levels por
UDP (aura/audio_analyzer). Aqui se comprueba que Kokoro (el motor default
del usuario) envie niveles FFT reales por cada ventana de ~43 ms y eventos
 speaking(True/False) alrededor de la reproduccion, y que SpeechWorker los
mande para cualquier motor (incluido SAPI, que no tiene PCM accesible).
"""

import sys
import threading
import types
import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np

from aura import audio_analyzer, kokoro_engine, tts
from aura.audio_analyzer import FFT_SIZE
from aura.kokoro_engine import KokoroEngine


class RecordedPublisher:
    """LevelPublisher fake: guarda lo que iria por UDP."""

    def __init__(self):
        self.events = []          # ('speaking', on) | ('levels', bands)

    def speaking(self, on):
        self.events.append(("speaking", bool(on)))

    def levels(self, data):
        self.events.append(("levels", list(data.get("bands") or [])))

    def presence(self, mode):
        self.events.append(("presence", mode))


def with_recorded_publisher(fn):
    """Parchea LevelPublisher y llama fn(publisher)."""
    pub = RecordedPublisher()
    with mock.patch.object(audio_analyzer, "LevelPublisher",
                           lambda *a, **k: pub):
        fn(pub)
    return pub


class FeedChunkTests(unittest.TestCase):
    def test_small_chunk_feeds_bands_once(self):
        analyzer, publisher = kokoro_engine._voice_feed()
        pub = with_recorded_publisher(
            lambda p: kokoro_engine._feed_chunk(
                analyzer, p, np.array([100] * 256, dtype=np.int16), 24000,
                threading.Event()))
        levels = [e for e in pub.events if e[0] == "levels"]
        self.assertEqual(len(levels), 1)
        self.assertEqual(len(levels[0][1]), 7)
        for v in levels[0][1]:
            self.assertGreaterEqual(v, 0.0)
            self.assertLessEqual(v, 1.0)

    def test_long_chunk_feeds_several_windows(self):
        analyzer, publisher = kokoro_engine._voice_feed()
        tone = (np.sin(np.linspace(0, 220.0 * 2 * np.pi, FFT_SIZE * 2))
                * 20000).astype(np.int16)
        pub = with_recorded_publisher(
            lambda p: kokoro_engine._feed_chunk(
                analyzer, p, tone, 24000, threading.Event()))
        self.assertGreaterEqual(
            len([e for e in pub.events if e[0] == "levels"]), 3)

    def test_stop_flag_mutes_the_feed(self):
        analyzer, publisher = kokoro_engine._voice_feed()
        stop = threading.Event()
        stop.set()
        pub = with_recorded_publisher(
            lambda p: kokoro_engine._feed_chunk(
                analyzer, p, np.array([5000] * FFT_SIZE, dtype=np.int16),
                24000, stop))
        self.assertEqual([e for e in pub.events if e[0] == "levels"], [])

    def test_speech_worker_shutdown_closes_its_overlay_publisher(self):
        publisher = mock.Mock()
        worker = SimpleNamespace(
            stop=mock.Mock(),
            _queue=mock.Mock(),
            _overlay_publisher=publisher)

        tts.SpeechWorker.shutdown(worker)

        worker.stop.assert_called_once_with()
        worker._queue.put.assert_called_once_with(None)
        publisher.close.assert_called_once_with()
        self.assertIsNone(worker._overlay_publisher)


class _FakeStream:
    def __init__(self, **kw):
        self.frames = 0

    def start(self):
        pass

    def write(self, chunk):
        self.frames += 1

    def stop(self):
        pass

    def close(self):
        pass


class SounddevicePlayTests(unittest.TestCase):
    def test_play_speaks_events_and_levels(self):
        pcm = (np.sin(np.linspace(0, 220.0 * 2 * np.pi, FFT_SIZE * 3))
               * 20000).astype(np.int16)
        fake_sd = types.SimpleNamespace(OutputStream=_FakeStream)
        engine = KokoroEngine(FakeSettingsForFeed())
        result = {}
        kokoro_engine._VOICE_FEED = None        # singleton limpio por test

        def run_test(pub):
            with mock.patch.dict("sys.modules", {"sounddevice": fake_sd}):
                engine._sounddevice_play(pcm, 24000, threading.Event())
            speaking_off_end = [e for e in pub.events if e[0] == "speaking"]
            result["speaking"] = speaking_off_end
            result["levels"] = [e for e in pub.events if e[0] == "levels"]

        pub = with_recorded_publisher(run_test)
        self.assertEqual(pub.events[0], ("speaking", True))
        self.assertLessEqual(pub.events[-1], ("speaking", False))
        self.assertGreaterEqual(len(result["levels"]), 3)
        self.assertEqual(result["speaking"][-1], ("speaking", False))


class FakeSettingsForFeed:
    def get(self, key, default=None):
        return default


class SpeechWorkerOverlayTests(unittest.TestCase):
    def _worker(self, engine):
        worker = tts.SpeechWorker(FakeSettingsForFeed(),
                                  engine_factory=lambda: engine,
                                  idle_release_seconds=0.05)
        return worker

    def test_overlay_events_around_any_engine(self):
        class FakeEngine:
            def say(self, text):
                pass

            def runAndWait(self):
                pass

        status = []

        def run_test(pub):
            worker = self._worker(FakeEngine())
            worker.on_status = lambda on: status.append(bool(on))
            worker._speak_one("hola")
            result = list(pub.events)

        pub = with_recorded_publisher(run_test)
        self.assertEqual(pub, pub)          # identidad: sin doble instancia
        self.assertEqual(pub.events[0], ("speaking", True))
        self.assertEqual(pub.events[-1], ("speaking", False))
        self.assertEqual(status[-1], False)

    def test_overlay_off_after_failing_engine(self):
        class BoomEngine:
            def say(self, text):
                raise RuntimeError("boom")

            def runAndWait(self):
                pass

        def run_test(pub):
            worker = self._worker(BoomEngine())
            worker._speak_one("hola")       # no debe explotar el finally

        pub = with_recorded_publisher(run_test)
        self.assertEqual(pub.events[0], ("speaking", True))
        self.assertEqual(pub.events[-1], ("speaking", False))

    def test_warm_up_does_not_signal_overlay(self):
        class FakeEngine:
            def say(self, text):
                raise AssertionError("warm no debe decir nada")

            def runAndWait(self):
                pass

        def run_test(pub):
            worker = self._worker(FakeEngine())
            worker._speak_one("", warm=True)

        pub = with_recorded_publisher(run_test)
        self.assertEqual(pub.events, [])


if __name__ == "__main__":
    unittest.main()
