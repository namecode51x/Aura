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


class PanelProtocolTests(unittest.TestCase):
    def test_panel_roundtrip(self):
        state = HudState(mode="idle", title="Misiones activas", panel=1,
                         tasks=[{"title": "Pagar agua", "when": "Hoy"}])
        decoded = decode_state(encode_state(state))
        self.assertEqual(decoded.panel, 1)
        self.assertEqual(decoded.tasks[0]["title"], "Pagar agua")

    def test_panel_defaults_and_clamps(self):
        self.assertEqual(HudState().panel, 0)
        decoded = decode_state(b'{"mode": "idle", "panel": 99}')
        self.assertEqual(decoded.panel, 0)
        decoded = decode_state(b'{"mode": "idle", "panel": "caos"}')
        self.assertEqual(decoded.panel, 0)
        self.assertEqual(HudState(mode="idle", panel=-1).clean().panel, 0)

    def test_five_panels_with_reason(self):
        self.assertEqual(hud_state.PANEL_COUNT, 5)
        for panel in hud_state.PANELS:
            self.assertTrue(panel["name"])
            self.assertTrue(panel["purpose"])
            self.assertTrue(panel["reason"])

    def test_finding_event_routes_to_signals_panel(self):
        state = hud_state.state_from_event("finding", skill="deep_research",
                                           detail="5 fuentes")
        self.assertEqual(state.panel, 2)
        other = hud_state.state_from_event("task_started", skill="web_search")
        self.assertEqual(other.panel, 0)


class PanelBoardTests(unittest.TestCase):
    def setUp(self):
        self.board = hud_state.PanelBoard()

    def test_core_always_visible(self):
        self.assertEqual(self.board.visible(now=100.0), (0,))

    def test_tasks_panel_visible_only_with_tasks(self):
        self.board.update(HudState(mode="working", panel=0,
                                   tasks=[{"title": "X", "when": "Hoy"}]),
                          now=100.0)
        self.assertIn(1, self.board.visible(now=100.0))
        self.board.update(HudState(mode="idle", panel=1, tasks=[]),
                          now=101.0)
        self.assertNotIn(1, self.board.visible(now=101.0))

    def test_core_without_tasks_keeps_misiones(self):
        self.board.update(HudState(mode="idle", title="Misiones", panel=1,
                                   tasks=[{"title": "Pagar", "when": "Hoy"}]),
                          now=10.0)
        self.board.update(HudState(mode="working", panel=0), now=11.0)
        self.assertIn(1, self.board.visible(now=11.0))

    def test_tasks_via_panel_one(self):
        self.board.update(HudState(mode="idle", title="Misiones", panel=1,
                                   tasks=[{"title": "Pagar", "when": ""}]),
                          now=10.0)
        self.assertIn(1, self.board.visible(now=10.0))
        self.assertEqual(self.board.lines(1),
                         ["◦ Pagar"])

    def test_findings_accumulate_and_expire(self):
        self.board.update(HudState(mode="thinking", title="web",
                                   detail="fuente 1", panel=2, ts=1.0),
                          now=100.0)
        self.board.update(HudState(mode="thinking", title="news",
                                   detail="fuente 2", panel=2, ts=2.0),
                          now=100.5)
        lines = self.board.lines(2)
        self.assertEqual(lines[0], "news: fuente 2")
        self.assertIn("web: fuente 1", lines)
        self.assertIn(2, self.board.visible(now=100.5))
        self.assertNotIn(2, self.board.visible(
            now=100.5 + hud_state.FINDINGS_TTL_SECONDS + 1))

    def test_system_panel_expires_after_ttl(self):
        self.board.update(HudState(mode="idle", title="Conectado: TickTick",
                                   panel=3), now=50.0)
        self.assertIn(3, self.board.visible(now=60.0))
        self.assertNotIn(3, self.board.visible(
            now=50.0 + hud_state.SYSTEM_TTL_SECONDS + 1))

    def test_registry_only_while_active(self):
        self.board.update(HudState(mode="working", title="paso 1",
                                   detail="web_search", panel=0,
                                   ts=1_700_000_000), now=10.0)
        self.assertIn(4, self.board.visible(now=10.0))
        self.assertIn("· paso 1: web_search", self.board.lines(4)[0])
        self.board.update(HudState(mode="idle", panel=0), now=11.0)
        self.assertNotIn(4, self.board.visible(now=12.0))

    def test_lines_capped(self):
        for index in range(12):
            self.board.update(HudState(mode="thinking", title=f"f{index}",
                                       detail="d", panel=2),
                              now=100.0 + index)
        self.assertEqual(len(self.board.lines(2)),
                         hud_state.PanelBoard.MAX_LINES)


class PanelLayoutTests(unittest.TestCase):
    def test_row_right_to_left(self):
        sizes = [(320, 440), (300, 230), (300, 230)]
        positions = hud_state.panel_layout(3, 1920, 1080, sizes)
        self.assertEqual(len(positions), 3)
        first, second, third = positions
        self.assertEqual(first[0] + 320, 1920 - 24)
        self.assertEqual(second[0] + 300 + 12, first[0])
        self.assertLess(third[0], second[0])

    def test_bottom_aligned(self):
        positions = hud_state.panel_layout(2, 1920, 1080,
                                           [(320, 440), (300, 230)])
        for (x, y), (_, height) in zip(positions,
                                       [(320, 440), (300, 230)]):
            self.assertEqual(y + height, 1080 - 24)

    def test_clamped_inside_screen(self):
        positions = hud_state.panel_layout(5, 900, 600,
                                           [(320, 440)] * 5)
        for x, y in positions:
            self.assertGreaterEqual(x, 24)
            self.assertGreaterEqual(y, 24)

    def test_count_capped_at_sizes(self):
        positions = hud_state.panel_layout(9, 1920, 1080, [(300, 230)] * 5)
        self.assertEqual(len(positions), 5)


if __name__ == "__main__":
    unittest.main()
