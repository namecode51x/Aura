"""Tests de la lógica pura del HUD Jarvis (aura.hud_state, sin Qt)."""

import socket
import threading
import time
import unittest

from aura import hud_state
from aura.hud_state import HudState, decode_state, encode_state


class EncodeDecodeTests(unittest.TestCase):
    def test_roundtrip(self):
        state = HudState(mode="working", title="Deep research",
                         detail="paso 2 de 5",
                         tasks=[{"title": "Pagar agua", "when": "Hoy"}],
                         seq=7, ts=123.5)
        decoded = decode_state(encode_state(state))
        self.assertIsNotNone(decoded)
        self.assertEqual(decoded.mode, "working")
        self.assertEqual(decoded.title, "Deep research")
        self.assertEqual(decoded.detail, "paso 2 de 5")
        self.assertEqual(decoded.tasks[0]["when"], "Hoy")
        self.assertEqual(decoded.seq, 7)

    def test_garbage_is_none(self):
        self.assertIsNone(decode_state(b"not json"))
        self.assertIsNone(decode_state(b""))
        self.assertIsNone(decode_state(b"[1, 2, 3]"))
        self.assertIsNone(decode_state(b'{"sin": "modo"}'))

    def test_clean_clamps_unknown_mode_and_lengths(self):
        state = HudState(mode="caos", title="x" * 500, detail="y" * 500)
        clean = state.clean()
        self.assertEqual(clean.mode, "idle")
        self.assertLessEqual(len(clean.title), hud_state.MAX_DETAIL_CHARS)
        encoded = decode_state(encode_state(state))
        self.assertEqual(encoded.mode, "idle")

    def test_tasks_capped_at_five(self):
        state = HudState(mode="idle",
                         tasks=[{"title": f"t{i}", "when": ""}
                                for i in range(12)])
        self.assertEqual(len(state.clean().tasks), 5)


class StateFromEventTests(unittest.TestCase):
    def test_event_kinds_map_to_modes(self):
        cases = {
            "task_started": "working",
            "milestone": "working",
            "finding": "thinking",
            "waiting": "thinking",
            "step_done": "working",
            "step_failed": "error",
            "task_done": "result",
            "task_failed": "error",
        }
        for kind, mode in cases.items():
            with self.subTest(kind=kind):
                self.assertEqual(
                    hud_state.state_from_event(kind).mode, mode)

    def test_unknown_kind_is_idle(self):
        self.assertEqual(
            hud_state.state_from_event("cualquiera").mode, "idle")

    def test_skill_name_becomes_title(self):
        state = hud_state.state_from_event(
            "task_started", skill="deep_research",
            detail="leyendo fuentes")
        self.assertEqual(state.title, "deep_research")
        self.assertEqual(state.detail, "leyendo fuentes")

    def test_done_without_skill_gets_honest_title(self):
        state = hud_state.state_from_event("task_done")
        self.assertEqual(state.title, "Tarea lista")


class FormatTasksTests(unittest.TestCase):
    ROWS = [
        {"title": "Sin fecha", "due_utc": None, "status": "pending"},
        {"title": "Vencida", "due_utc": "2026-02-08T15:00:00+00:00",
         "status": "pending"},
        {"title": "Hecha", "due_utc": "2026-02-11T15:00:00+00:00",
         "status": "completed"},
        {"title": "De mañana", "due_utc": "2026-02-11T15:00:00+00:00",
         "status": "pending"},
        {"title": "De hoy", "due_utc": "2026-02-10T18:00:00+00:00",
         "status": "pending"},
        {"title": "Lejana", "due_utc": "2026-03-01T15:00:00+00:00",
         "status": "pending"},
    ]

    def test_order_labels_and_completed_excluded(self):
        import datetime
        tasks = hud_state.format_tasks(
            self.ROWS, datetime.date(2026, 2, 10), timezone_name="UTC")
        titles = [task["title"] for task in tasks]
        self.assertEqual(titles, ["Vencida", "De hoy", "De mañana",
                                  "Lejana", "Sin fecha"])
        whens = [task["when"] for task in tasks]
        self.assertEqual(whens, ["08 Feb", "Hoy", "Mañana", "01 Mar", ""])

    def test_limit(self):
        import datetime
        tasks = hud_state.format_tasks(
            self.ROWS, datetime.date(2026, 2, 10), timezone_name="UTC",
            limit=2)
        self.assertEqual(len(tasks), 2)


class SendStateTests(unittest.TestCase):
    def test_send_reaches_a_local_listener(self):
        receiver = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        receiver.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        receiver.bind((hud_state.HUD_HOST, 0))
        port = receiver.getsockname()[1]
        received: list[bytes] = []

        def listen() -> None:
            receiver.settimeout(2.0)
            try:
                received.append(receiver.recv(4096))
            except OSError:
                pass

        thread = threading.Thread(target=listen)
        thread.start()
        time.sleep(0.05)
        ok = hud_state.send_state(
            HudState(mode="listening", title="test"), port=port)
        thread.join(timeout=3.0)
        receiver.close()
        self.assertTrue(ok)
        self.assertTrue(received)
        state = decode_state(received[0])
        self.assertEqual(state.mode, "listening")

    def test_send_without_listener_is_a_noop(self):
        ok = hud_state.send_state(
            HudState(mode="idle"), port=hud_state.HUD_PORT)
        self.assertIsInstance(ok, bool)


if __name__ == "__main__":
    unittest.main()
