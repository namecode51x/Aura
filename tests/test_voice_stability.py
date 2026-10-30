"""Estabilidad de la voz: una sola voz por sesion, sin vaiven.

Cubre dos piezas:
- edge_engine reintenta por frase los cortes transitorios de red antes de
  declarar la voz no disponible (asi la frase sale con Edge y no con SAPI).
- SpeechWorker limita el aviso de cambio a SAPI a una vez por corte
  (cooldown), para no oir la nota de aviso en cada frase fallen.

Todo con fakes: no hay red real ni hardware de audio.
"""

import time
import unittest
from unittest import mock

import aura.edge_engine as edge_mod
from aura.edge_engine import EdgeEngine, RETRY_DELAYS_S
from aura.tts_provider import AudioClip, ProviderUnavailable


class FakeSettings:
    def __init__(self, values=None):
        self.values = dict(values or {})

    def get(self, key, default=None):
        return self.values.get(key, default)


CLIP = AudioClip(pcm=[1, -1, 1], sample_rate=24000)
NET_FAIL = "edge-tts no respondio (¿sin internet?): Cannot connect"


def edge_engine() -> EdgeEngine:
    return EdgeEngine(settings=FakeSettings({"tts_engine": "edge"}))


def _drain(worker) -> bool:
    """Espera (max 5 s) a que el hilo de voz termine todas las frases."""
    limit = time.monotonic() + 5.0
    while time.monotonic() < limit:
        if worker._queue.unfinished_tasks == 0:
            return True
        time.sleep(0.01)
    return False


class FlakyProvider:
    """Falla N veces con error de red y luego entrega el clip."""

    def __init__(self, failures=1, message=NET_FAIL):
        self.failures = failures
        self.message = message
        self.calls = 0

    def synthesize(self, text, options):
        self.calls += 1
        if self.calls <= self.failures:
            raise ProviderUnavailable(self.message)
        return CLIP


class EdgeRetryTests(unittest.TestCase):
    def setUp(self):
        # reintentos instantaneos para no dormir el test
        patch = mock.patch.object(edge_mod, "RETRY_DELAYS_S", (0.0, 0.0))
        patch.start()
        self.addCleanup(patch.stop)

    def test_transient_network_fail_recovers(self):
        provider = FlakyProvider(failures=1)
        clip = edge_engine()._synthesize(provider, "hola")
        self.assertIs(clip, CLIP)
        self.assertEqual(provider.calls, 2)     # fallo 1, reintento ok

    def test_recovers_after_two_fails(self):
        provider = FlakyProvider(failures=2)    # 1 intento + 2 reintentos
        clip = edge_engine()._synthesize(provider, "hola")
        self.assertIs(clip, CLIP)
        self.assertEqual(provider.calls, 3)

    def test_persistent_outage_raises_after_retries(self):
        provider = FlakyProvider(failures=999)
        with self.assertRaises(ProviderUnavailable):
            edge_engine()._synthesize(provider, "hola")
        self.assertEqual(provider.calls, 3)     # no reintentos infinitos

    def test_non_retriable_fails_fast(self):
        provider = FlakyProvider(message="faltan paquetes para la voz")
        with self.assertRaises(ProviderUnavailable):
            edge_engine()._synthesize(provider, "hola")
        self.assertEqual(provider.calls, 1)     # sin reintentos inutiles

    def test_retry_delays_constant_sane(self):
        self.assertEqual(RETRY_DELAYS_S, (0.5, 1.2))

    def test_produce_delivers_retried_clip(self):
        provider = FlakyProvider(failures=1)
        out = edge_mod.queue.Queue()
        engine = edge_engine()
        engine._produce(provider, ["hola"], out)
        items = []
        while True:
            item = out.get_nowait()
            if item is edge_mod._DONE:
                break
            items.append(item)
        self.assertEqual(items, [CLIP])


class FallbackNoticeCooldownTests(unittest.TestCase):
    class OkEngine:
        ok = True

    def _worker(self, engine):
        from aura import tts as tts_mod

        return tts_mod.SpeechWorker(
            FakeSettings({"tts_engine": "edge"}),
            engine_factory=lambda: engine)

    def test_note_fallback_cooldowns_repeated_notes(self):
        notes = []
        worker = self._worker(self.OkEngine())
        worker.on_fallback = notes.append
        worker._note_fallback("la voz neuronal (Edge): no disponible ahora")
        worker._note_fallback("la voz neuronal (Edge): no disponible otra vez")
        self.assertEqual(len(notes), 1)         # el segundo entro en cooldown

    def test_success_resets_cooldown(self):
        engine = self.OkEngine()
        spoken = []
        engine.say = lambda text: spoken.append(text)
        engine.runAndWait = lambda: None
        worker = self._worker(engine)
        worker.on_fallback = lambda message: None
        worker._note_fallback("corte 1")        # arranca el cooldown
        self.assertGreater(worker._last_fallback_at, 0.0)
        worker.say("prueba")                    # habla OK y resetea el cooldown
        self.assertTrue(_drain(worker))
        self.assertEqual(spoken, ["prueba"])
        self.assertEqual(worker._last_fallback_at, 0.0)
        notes = []
        worker.on_fallback = notes.append
        worker._note_fallback("corte 2")        # nuevo corte: SI avisa
        self.assertEqual(len(notes), 1)

    def test_unavailable_copy_has_no_duplicated_voz(self):
        from aura.tts import _unavailable_copy

        copy = _unavailable_copy(FakeSettings({"tts_engine": "edge"}),
                                 Exception("sin red"))
        self.assertEqual(
            copy, "la voz neuronal (Edge): no disponible ahora (sin red)")
        self.assertNotIn("Voz la voz", copy)


class SpeechMergeTests(unittest.TestCase):
    """Agrupacion de frases en cola: el motor habla UN bloque; entre frases
    va un salto de linea que la prosodia convierte en pausa de frase."""

    class OkEngine:
        def __init__(self):
            self.spoken = []

        def say(self, text):
            self.spoken.append(text)

        def runAndWait(self):
            pass

    def _worker(self, engine):
        from aura import tts as tts_mod

        return tts_mod.SpeechWorker(
            FakeSettings({"tts_engine": "edge"}),
            engine_factory=lambda: engine)

    def test_queued_sentences_speak_as_one(self):
        engine = self.OkEngine()
        worker = self._worker(engine)
        # las dos frases ya estan en cola ANTES de encender el hilo
        worker._last_feed = time.monotonic()
        worker._queue.put("Hola como estas.")
        worker._queue.put("Yo estoy aqui.")
        worker.warm()                     # enciende el hilo de voz
        self.assertTrue(_drain(worker))
        self.assertEqual(engine.spoken,
                         ["Hola como estas.\nYo estoy aqui."])
        self.assertEqual(worker._queue.unfinished_tasks, 0)

    def test_stale_feed_no_extra_window(self):
        """sin streaming reciente no se gana latencia esperando frases."""
        engine = self.OkEngine()
        worker = self._worker(engine)
        worker._last_feed = time.monotonic() - 30.0
        t0 = time.monotonic()
        group = worker._collect("una suelta")
        self.assertEqual(group, ["una suelta"])
        self.assertLess(time.monotonic() - t0, 0.2)

    def test_active_stream_waits_merge_window(self):
        """con streaming vivo se espera (max MERGE_WINDOW_S) por mas frases."""
        engine = self.OkEngine()
        worker = self._worker(engine)
        worker._last_feed = time.monotonic()
        t0 = time.monotonic()
        group = worker._collect("primera")
        elapsed = time.monotonic() - t0
        self.assertEqual(group, ["primera"])
        self.assertGreaterEqual(elapsed, 0.3)

    def test_merged_across_tasks_done(self):
        """task_done por cada frase junta: queue.join() nunca se cuelga."""
        engine = self.OkEngine()
        worker = self._worker(engine)
        worker._last_feed = time.monotonic()
        worker._queue.put("a.")
        worker._queue.put("b.")
        worker._queue.put("c.")
        worker.warm()
        self.assertTrue(_drain(worker))
        self.assertEqual(engine.spoken, ["a.\nb.\nc."])
        self.assertEqual(worker._queue.unfinished_tasks, 0)


if __name__ == "__main__":
    unittest.main()
