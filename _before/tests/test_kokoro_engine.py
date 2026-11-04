"""Kokoro voice engine tests: fake synth/player, honest failure paths.

No real model download and no audio hardware: the engine's lazily-loaded
backend (`_kokoro`, `_g2p`) and the player are injected fakes. The real
LOAD path (missing deps/model messages) is covered too, since nothing is
imported eagerly by the engine module.
"""

import threading
import unittest
import sys
import types
from pathlib import Path
from typing import Any
from unittest import mock

from aura import kokoro_engine
from aura.kokoro_engine import KokoroEngine, KokoroUnavailable


class FakeSettings:
    def __init__(self, values=None):
        self.values = dict(values or {})

    def get(self, key, default=None):
        return self.values.get(key, default)


class FakeKokoro:
    def __init__(self, samples=(0.25, -0.5, 0.75), sample_rate=24000,
                 fail=False, voices=("ef_dora", "em_alex", "ef_dora")):
        self.samples = samples
        self.sample_rate = sample_rate
        self.fail = fail
        self.voices = list(voices)
        self.calls = []

    def create(self, phonemes, voice, is_phonemes=False, speed=1.0):
        self.calls.append({"phonemes": phonemes, "voice": voice,
                           "speed": speed, "is_phonemes": is_phonemes})
        if self.fail:
            raise ValueError("Voice notfound not found in available voices")
        return self.samples, self.sample_rate

    def get_voices(self):
        return self.voices


def fake_g2p(text):
    return "phonemes-of-" + text, None


class RecordingPlayer:
    def __init__(self):
        self.played = []

    def __call__(self, pcm, sample_rate, stop_flag):
        self.played.append((list(pcm), sample_rate))


class ModelAndHelpersTests(unittest.TestCase):
    def test_models_present_needs_both_files(self):
        root = Path(self._tmp())
        self.assertFalse(kokoro_engine.models_present(root))
        (root / kokoro_engine.MODEL_FILE).write_bytes(b"x")
        self.assertFalse(kokoro_engine.models_present(root))
        (root / kokoro_engine.VOICES_FILE).write_bytes(b"y")
        self.assertTrue(kokoro_engine.models_present(root))

    def _tmp(self):
        import tempfile

        import shutil

        path = Path(tempfile.mkdtemp(prefix="aura-kokoro-test-"))
        self.addCleanup(shutil.rmtree, path, ignore_errors=True)
        return path

    def test_setup_instructions_mentions_script_when_missing(self):
        with mock.patch.object(kokoro_engine, "deps_present",
                               lambda: False), \
             mock.patch.object(kokoro_engine, "models_present",
                               lambda root=None: False):
            text = kokoro_engine.setup_instructions()
        self.assertIn("setup_kokoro", text)
        self.assertIn("pip", text)
        self.assertIn("descarga", text)

    def test_setup_instructions_says_nada_when_ready(self):
        with mock.patch.object(kokoro_engine, "deps_present", lambda: True), \
             mock.patch.object(kokoro_engine, "models_present",
                               lambda root=None: True):
            self.assertEqual(kokoro_engine.setup_instructions(), "nada")


class EngineHappyPathTests(unittest.TestCase):
    def _engine(self, settings=None):
        player = RecordingPlayer()
        engine = KokoroEngine(FakeSettings(settings or {}),
                              player=player)
        engine._kokoro = FakeKokoro()      # loaded backend injected
        engine._g2p = fake_g2p
        return engine, player

    def test_say_run_and_wait_plays_samples(self):
        engine, player = self._engine()
        engine.say("hola bro")
        engine.runAndWait()
        pcm, rate = player.played[0]
        self.assertEqual(rate, kokoro_engine.SAMPLE_RATE)
        # 0.25 * 32767 = 8191, -0.5 -> -16384 (rounded/truncated), 0.75 -> 24575
        self.assertEqual(pcm[0], int(0.25 * 32767))
        self.assertEqual(min(pcm), -int(0.5 * 32767))

    def test_volume_scales_pcm(self):
        engine, player = self._engine({"tts_volume": 0.5})
        engine.say("hola")
        engine.runAndWait()
        pcm, _ = player.played[0]
        self.assertEqual(pcm[0], int(0.125 * 32767))

    def test_speed_clamped(self):
        engine, _ = self._engine({"kokoro_speed": 9.0})
        engine.say("hola")
        engine.runAndWait()
        self.assertEqual(engine._kokoro.calls[0]["speed"], 2.0)

        engine2, _ = self._engine({"kokoro_speed": 0.1})
        engine2.say("hola")
        engine2.runAndWait()
        self.assertEqual(engine2._kokoro.calls[0]["speed"], 0.5)

    def test_voice_name_reaches_synth(self):
        engine, _ = self._engine({"kokoro_voice": "em_alex"})
        engine.say("hola")
        engine.runAndWait()
        self.assertEqual(engine._kokoro.calls[0]["voice"], "em_alex")

    def test_release_drops_backend(self):
        engine, _ = self._engine()
        engine.release()
        self.assertIsNone(engine._kokoro)
        self.assertIsNone(engine._g2p)


class EngineHonestFailureTests(unittest.TestCase):
    def _empty_engine(self):
        """Engine with NO backend loaded -> forces the real load path."""
        player = RecordingPlayer()
        engine = KokoroEngine(FakeSettings(), model_root=Path("Z:/no-hay"),
                              player=player)
        return engine, player

    def test_missing_model_raises_with_instructions(self):
        engine, _ = self._empty_engine()
        engine.say("hola")
        with self.assertRaises(KokoroUnavailable) as ctx:
            engine.runAndWait()
        self.assertIn("setup_kokoro", str(ctx.exception))

    def test_unknown_voice_lists_es_voices(self):
        player = RecordingPlayer()
        engine = KokoroEngine(FakeSettings({"kokoro_voice": "zzz_bad"}),
                              player=player)
        engine._kokoro = FakeKokoro(fail=True)
        engine._g2p = fake_g2p
        engine.say("hola")
        with self.assertRaises(KokoroUnavailable) as ctx:
            engine.runAndWait()
        self.assertIn("ef_dora", str(ctx.exception))
        self.assertIn("zzz_bad", str(ctx.exception))

    def test_empty_phonemes_rejected(self):
        player = RecordingPlayer()
        engine = KokoroEngine(FakeSettings(), player=player)
        engine._kokoro = FakeKokoro()
        engine._g2p = lambda text: ("", None)   # noqa: E731
        engine.say("hola")
        with self.assertRaises(KokoroUnavailable) as ctx:
            engine.runAndWait()
        self.assertIn("fonemas", str(ctx.exception))

    def test_player_failure_is_unavailable(self):
        def broken_player(pcm, rate, stop_flag):
            raise RuntimeError("sounddevice exploded")

        engine = KokoroEngine(FakeSettings(), player=broken_player)
        engine._kokoro = FakeKokoro()
        engine._g2p = fake_g2p
        engine.say("hola")
        with self.assertRaises(KokoroUnavailable) as ctx:
            engine.runAndWait()
        self.assertIn("sounddevice", str(ctx.exception))

    def test_stop_flag_reaches_player(self):
        player = RecordingPlayer()
        engine = KokoroEngine(FakeSettings(), player=player)
        engine._kokoro = FakeKokoro()
        engine._g2p = fake_g2p
        engine.say("hola")
        engine.stop()
        # the player-created path is cut by the shared flag before playing
        self.assertTrue(engine._stop.is_set())
        engine.runAndWait()     # runAndWait clears the flag first
        self.assertFalse(engine._stop.is_set())
        self.assertEqual(len(player.played), 1)


class SpeechWorkerSelectionTests(unittest.TestCase):
    def _worker(self, values):
        from aura import tts as tts_mod

        return tts_mod.SpeechWorker(FakeSettings(values))

    def test_default_engine_selects_kokoro_when_configured(self):
        worker = self._worker({"tts_engine": "kokoro"})
        engine = worker._default_engine()
        self.assertIsInstance(engine, KokoroEngine)

    def test_default_engine_sapi_when_unset(self):
        worker = self._worker({})
        created = []

        fake_pyttsx3 = types.ModuleType("pyttsx3")
        fake_pyttsx3.init = lambda: (created.append(True),
                                     fake_pyttsx3)[1]
        # El default del proyecto ya no es SAPI sino edge (voz neuronal del
        # pipeline: aura/edge_engine.py). Este test pide EXPLICITAMENTE sapi:
        # es el camino "usa la voz de windows".
        worker.settings.values["tts_engine"] = "sapi"
        with mock.patch.dict(sys.modules, {"pyttsx3": fake_pyttsx3}):
            engine = worker._default_engine()
        self.assertEqual(created, [True])
        self.assertNotIsInstance(engine, KokoroEngine)

    def test_default_engine_edge_when_unset(self):
        """Sin tts_engine configurado, el motor nuevo es edge (y no SAPI)."""
        worker = self._worker({})
        engine = worker._default_engine()
        from aura.edge_engine import EdgeEngine

        self.assertIsInstance(engine, EdgeEngine)

    def test_unavailable_kokoro_falls_back_to_sapi_once(self):
        from aura import tts as tts_mod

        notes, sapi_spoken, kokoro_tries = [], [], []

        class FailingKokoro:
            def say(self, text):
                self._text = text

            def stop(self):
                pass

            def runAndWait(self):
                kokoro_tries.append(self._text)
                raise KokoroUnavailable("el modelo no esta")

        worker = tts_mod.SpeechWorker(
            FakeSettings({"tts_engine": "kokoro"}),
            engine_factory=lambda: FailingKokoro(),
            on_fallback=notes.append)
        worker._speak_sapi_once = lambda text: sapi_spoken.append(text)

        worker.say("dime algo")
        worker._queue.join()

        self.assertEqual(kokoro_tries, ["dime algo"])
        self.assertEqual(sapi_spoken, ["dime algo"])
        self.assertEqual(len(notes), 1)
        self.assertIn("modelo", notes[0])

    def test_reset_engine_stops_and_drops(self):
        stopped = []

        class FakeEngine:
            def stop(self):
                stopped.append(True)

        worker = self._worker({})
        worker._engine = FakeEngine()
        worker.reset_engine()
        self.assertIsNone(worker._engine)
        self.assertEqual(stopped, [True])


if __name__ == "__main__":
    unittest.main()