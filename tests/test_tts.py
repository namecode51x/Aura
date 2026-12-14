import unittest
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from aura import config
from aura.app import AuraApp
from aura.presence import PresenceMode
import aura.tts as tts
from aura.tts import SpeechWorker, Voice, find_spanish


class FakeVoice:
    def __init__(self, voice_id, name, languages):
        self.id = voice_id
        self.name = name
        self.languages = languages


class FakeEngine:
    """Deterministic SAPI stand-in; `pre_say_delay` exposes drain windows.

    With `gate`, runAndWait blocks until the gate is set: deterministic
    in-flight cancellation tests.
    """

    def __init__(self, pre_say_delay: float = 0.0, gate: bool = False):
        self.voices = [
            FakeVoice("token/en/david", "Microsoft David Desktop", ["en-US"]),
            FakeVoice("token/es/helena", "Microsoft Helena Desktop", ["es-ES"]),
        ]
        self.props = {"rate": 0, "volume": 0.0}
        self.spoken = []
        self.stops = 0
        self.releases = 0
        self.chosen = None
        self.pre_say_delay = pre_say_delay
        self.gate = threading.Event() if gate else None

    def getProperty(self, prop):
        if prop == "voice":
            return self.chosen
        return self.voices if prop == "voices" else self.props[prop]

    def setProperty(self, prop, value):
        if prop == "voice":
            self.chosen = value
        else:
            self.props[prop] = value

    def say(self, text):
        if self.pre_say_delay:
            time.sleep(self.pre_say_delay)
        self.spoken.append(text)

    def runAndWait(self):
        if self.gate is not None:
            self.gate.wait(timeout=2.0)
        else:
            time.sleep(0.001)

    def stop(self):
        self.stops += 1

    def release(self):
        self.releases += 1


class LoadedModelEngine(FakeEngine):
    def __init__(self):
        super().__init__()
        self.heavy_model = bytearray(4 * 1024 * 1024)

    def release(self):
        self.heavy_model = None
        super().release()


def _wait_until(predicate, timeout: float = 3.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


class SpanishDiscoveryTests(unittest.TestCase):
    def test_picks_es_voice_by_language_tag(self):
        engine = FakeEngine()
        chosen = find_spanish(engine.voices)
        self.assertIsNotNone(chosen)
        self.assertIn("es-ES", chosen.languages)

    def test_picks_es_voice_by_registry_id(self):
        voices = [FakeVoice("token/ES-ES_HELENA", "Helena", [])]
        self.assertIs(find_spanish(voices), voices[0])

    def test_none_when_no_spanish(self):
        voices = [FakeVoice("token/en/david", "David", ["en-US"])]
        self.assertIsNone(find_spanish(voices))

    def test_plain_struct_reused_by_module(self):
        voice = Voice("id", "Helena", ["es-ES"])
        self.assertEqual(find_spanish([voice]), voice)


class SpeechWorkerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        config.set_data_dir_for_tests(Path(self.tmp.name))
        self.settings = config.Settings()

    def tearDown(self):
        config.set_data_dir_for_tests(None)
        self.tmp.cleanup()

    def _worker(self, engine: FakeEngine, statuses: list) -> SpeechWorker:
        return SpeechWorker(self.settings, engine_factory=lambda: engine,
                            on_status=statuses.append)

    def make_engine(self) -> FakeEngine:
        return FakeEngine()

    def test_configure_overlay_publishes_visual_settings(self):
        worker = self._worker(self.make_engine(), [])
        publisher = mock.Mock()
        with mock.patch("aura.audio_analyzer.LevelPublisher",
                        return_value=publisher):
            worker.configure_overlay(overlay_color="#4D9DE0")
        publisher.config.assert_called_once_with(overlay_color="#4D9DE0")

    def test_presence_state_is_published_to_the_existing_overlay_feed(self):
        worker = self._worker(self.make_engine(), [])
        publisher = mock.Mock()
        with mock.patch("aura.audio_analyzer.LevelPublisher",
                        return_value=publisher):
            worker.set_overlay_presence("resting")
            worker.set_overlay_presence("working")
        publisher.presence.assert_has_calls([
            mock.call("resting"), mock.call("working")])

    def test_speaks_and_configures_spanish_voice(self):
        engine = self.make_engine()
        statuses: list = []
        worker = self._worker(engine, statuses)
        worker.say("Hola mundo")
        if not _wait_until(lambda: engine.spoken == ["Hola mundo"]):
            self.fail("worker never spoke: " + repr(engine.spoken))
        self.assertEqual(engine.chosen.name, "Microsoft Helena Desktop")
        self.assertEqual(engine.props["rate"], tts.DEFAULT_RATE)
        self.assertIn(True, statuses)

    def test_playback_status_starts_after_engine_accepts_text(self):
        events = []

        class TracedEngine(FakeEngine):
            def say(self, text):
                events.append("accepted")
                super().say(text)

            def runAndWait(self):
                events.append("playing")

        worker = SpeechWorker(
            self.settings,
            engine_factory=TracedEngine,
            on_playback=lambda active: events.append(
                "playback-on" if active else "playback-off"),
        )
        worker._speak_one("Hola")

        self.assertEqual(events, [
            "accepted", "playback-on", "playing", "playback-off",
        ])

    def test_unexpected_engine_failure_is_reported_and_uses_windows_fallback(self):
        engine = self.make_engine()
        engine.say = mock.Mock(side_effect=RuntimeError("audio device unavailable"))
        notices = []
        worker = SpeechWorker(
            self.settings,
            engine_factory=lambda: engine,
            on_fallback=notices.append,
        )
        with mock.patch.object(worker, "_overlay_speaking"), \
                mock.patch.object(worker, "_speak_sapi_once") as sapi_fallback:
            worker._engine = engine
            worker._speak_one("Hola jefe")

        sapi_fallback.assert_called_once_with("Hola jefe")
        self.assertEqual(len(notices), 1)
        self.assertIn("voz seleccionada falló", notices[0])

    def test_muted_says_nothing(self):
        engine = self.make_engine()
        worker = self._worker(engine, [])
        worker.set_muted(True)
        worker.say("no deberia salir")
        self.assertEqual(engine.spoken, [])
        self.assertTrue(self.settings.get("voice_muted_user"))

    def test_mute_drops_pending(self):
        engine = FakeEngine(pre_say_delay=0.2)   # 200 ms window before facing
        worker = self._worker(engine, [])
        worker.say("uno")
        worker.say("dos")
        self.assertTrue(_wait_until(lambda: not worker._queue.empty()))
        worker.set_muted(True)                   # drains both before any say
        self.assertTrue(_wait_until(lambda: worker._queue.empty(),
                                    timeout=2.0),
                        "drain never completed")
        self.assertEqual(engine.spoken, [])
        self.assertTrue(self.settings.get("voice_muted_user"))

    def test_release_when_idle_disposes_the_engine_on_its_worker_thread(self):
        engine = self.make_engine()
        worker = self._worker(engine, [])
        worker.say("una frase")
        self.assertTrue(_wait_until(lambda: engine.spoken == ["una frase"]))
        worker.release_when_idle()
        self.assertTrue(_wait_until(lambda: engine.releases == 1))
        self.assertIsNone(worker._engine)

    def test_stop_when_idle_does_not_call_engine_stop_from_caller_thread(self):
        engine = self.make_engine()
        worker = self._worker(engine, [])
        worker.say("una frase")
        self.assertTrue(_wait_until(lambda: engine.spoken == ["una frase"]))
        self.assertTrue(_wait_until(lambda: worker._current_priority is None))

        worker.stop()

        self.assertEqual(engine.stops, 0)
        worker.release_when_idle()
        self.assertTrue(_wait_until(lambda: engine.releases == 1))
        self.assertEqual(engine.stops, 1)

    def test_entering_rest_releases_a_loaded_tts_engine_and_model(self):
        engine = LoadedModelEngine()
        worker = self._worker(engine, [])
        worker.say("Prueba de carga de voz")
        self.assertTrue(_wait_until(
            lambda: engine.spoken == ["Prueba de carga de voz"]))
        self.assertEqual(len(engine.heavy_model), 4 * 1024 * 1024)

        app = AuraApp.__new__(AuraApp)
        app.proactive = mock.Mock()
        app._screen_stop = mock.Mock()
        app.tts = worker
        app.presence_controller = mock.Mock()
        app.set_status = mock.Mock()
        AuraApp._apply_presence_state(
            app, SimpleNamespace(mode=PresenceMode.RESTING),
            reason="command_shush")

        self.assertTrue(_wait_until(lambda: engine.releases == 1))
        self.assertIsNone(worker._engine)
        self.assertIsNone(engine.heavy_model)

    def test_stop_cancels_current_and_drains_pending(self):
        engine = FakeEngine(gate=True)
        worker = self._worker(engine, [])
        worker.say("uno")                          # in flight, blocked on gate
        self.assertTrue(_wait_until(
            lambda: engine.spoken == ["uno"] and worker._engine is engine),
            "worker never started speaking")
        worker.say("dos")                          # still queued
        worker.stop()                              # cancel + drain
        engine.gate.set()                          # let runAndWait return
        worker._queue.join()                       # accounting stays balanced
        self.assertEqual(engine.spoken, ["uno"])
        self.assertGreaterEqual(engine.stops, 1)

    def test_barge_in_drops_only_low_priority_items(self):
        engine = self.make_engine()
        worker = self._worker(engine, [])
        worker._queue.put(("narracion vieja", None, "low"))
        worker._queue.put(("respuesta importante", None, "normal"))
        dropped = worker.drop_low_priority()
        self.assertEqual(dropped, 1)
        text, _volume, priority = tts._unpack(worker._queue.get_nowait())
        self.assertEqual(text, "respuesta importante")
        self.assertEqual(priority, "normal")
        worker._queue.task_done()

    def test_a_mixed_group_is_not_marked_disposable(self):
        engine = self.make_engine()
        worker = self._worker(engine, [])
        worker._last_feed = time.monotonic()
        worker._queue.put(("respuesta", None, "normal"))
        group = worker._collect(("narracion", None, "low"))
        self.assertEqual(group, ["narracion", "respuesta"])
        self.assertEqual(worker._pending_priority, "normal")

    def test_enqueued_items_all_spoken(self):
        """Con streaming activo las frases se AGRUPAN en una emision; el
        contenido completo se dice tal cual, ahora separadas por linea
        (pausa de frase: la voz corrida 'uno dos tres' se ajetra)."""
        engine = self.make_engine()
        worker = self._worker(engine, [])
        for text in ("uno", "dos", "tres"):
            worker.say(text)
        if not _wait_until(lambda: "\n".join(engine.spoken)
                           == "uno\ndos\ntres"):
            self.fail("unexpected speech order: " + repr(engine.spoken))
        worker._queue.join()

    def test_idle_release_rebuilds_engine(self):
        builds = []

        def factory():
            engine = FakeEngine()
            builds.append(engine)
            return engine

        worker = SpeechWorker(self.settings, engine_factory=factory,
                              idle_release_seconds=0.25)
        worker.say("frase uno")
        if not _wait_until(lambda: builds and builds[0].spoken == ["frase uno"]):
            self.fail("first phrase never spoken")
        if not _wait_until(lambda: worker._engine is None, timeout=2.5):
            self.fail("engine was not released after idle")
        worker.say("frase dos")
        if not _wait_until(lambda: any("frase dos" in e.spoken for e in builds),
                           timeout=2.5):
            self.fail("rebuilt engine never spoke")
        self.assertGreaterEqual(len(builds), 2)
        self.assertIsNot(builds[0], builds[-1])


if __name__ == "__main__":
    unittest.main()
