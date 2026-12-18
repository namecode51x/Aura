"""Ventana «Tareas de hoy»: payload y guion hablado (sin red, sin Qt)."""

from __future__ import annotations

import unittest
from datetime import datetime, time, timedelta, timezone as dt_timezone
from types import SimpleNamespace

from aura import persona, tasks_hud
from aura.dates_es import get_zone

ZONE = get_zone("America/Santiago")
NOW = datetime(2026, 12, 17, 19, 8, tzinfo=ZONE)


def due(offset: int, hour: int | None = None, minute: int = 0) -> str:
    day = (NOW + timedelta(days=offset)).date()
    moment = time(hour, minute) if hour is not None else time(0, 0)
    return datetime.combine(day, moment, tzinfo=ZONE).astimezone(
        dt_timezone.utc).isoformat()


def task(task_id, title, offset, hour=None, minute=0, status="pending",
         notes=""):
    return SimpleNamespace(
        id=task_id, title=title, status=status, description=notes,
        due_utc=due(offset, hour, minute) if offset is not None else None,
        has_time=hour is not None)


class BuildPayloadTests(unittest.TestCase):
    def setUp(self):
        self.tasks = [
            task("1", "Repaso: SQL JOIN", 0, 9, notes="capítulo 4"),
            task("2", "Comprar pan", 0),
            task("3", "Llamar a Pedro", 0, 18, 30),
            task("4", "Cosa de mañana", 1, 10),
            task("5", "Atrasada vieja", -2, 8),
            task("6", "Ya hecha", 0, 8, status="completed"),
            task("7", "Sin fecha", None),
        ]

    def titles(self, payload):
        return [row["title"] for row in payload["tasks"]]

    def test_today_has_real_pending_tasks_plus_overdue_marked_apart(self):
        payload = tasks_hud.build_payload(
            self.tasks, "today", ZONE, now=NOW)
        # atrasadas primero; luego «todo el día» y por último las horas
        self.assertEqual(self.titles(payload), [
            "Atrasada vieja", "Comprar pan", "Repaso: SQL JOIN",
            "Llamar a Pedro"])
        self.assertEqual(payload["overdueCount"], 1)
        self.assertEqual(payload["total"], 4)
        flags = {row["title"]: row["overdue"] for row in payload["tasks"]}
        self.assertTrue(flags["Atrasada vieja"])
        self.assertFalse(flags["Comprar pan"])

    def test_completed_and_undated_tasks_never_appear(self):
        payload = tasks_hud.build_payload(
            self.tasks, "today_tomorrow", ZONE, now=NOW)
        self.assertNotIn("Ya hecha", self.titles(payload))
        self.assertNotIn("Sin fecha", self.titles(payload))
        self.assertIn("Cosa de mañana", self.titles(payload))

    def test_tomorrow_excludes_today_and_overdue(self):
        payload = tasks_hud.build_payload(
            self.tasks, "tomorrow", ZONE, now=NOW)
        self.assertEqual(self.titles(payload), ["Cosa de mañana"])
        self.assertEqual(payload["overdueCount"], 0)
        self.assertEqual(payload["label"], "MAÑANA")
        self.assertEqual(payload["dateLabel"], "viernes, 18 de diciembre")

    def test_fields_come_from_the_real_task_only(self):
        payload = tasks_hud.build_payload(
            self.tasks, "today", ZONE, now=NOW)
        row = next(r for r in payload["tasks"]
                   if r["title"] == "Repaso: SQL JOIN")
        self.assertEqual(row["time"], "09:00")
        self.assertFalse(row["allDay"])
        self.assertEqual(row["notes"], "capítulo 4")
        self.assertEqual(row["dayOffset"], 0)
        allday = next(r for r in payload["tasks"]
                      if r["title"] == "Comprar pan")
        self.assertIsNone(allday["time"])
        self.assertTrue(allday["allDay"])
        self.assertEqual(set(row), {
            "id", "title", "notes", "time", "allDay", "dayOffset",
            "dueEpochMs", "overdue"})

    def test_payload_carries_clock_data_and_read_mode(self):
        payload = tasks_hud.build_payload(
            self.tasks, "today", ZONE, now=NOW, read="silent")
        self.assertEqual(payload["read"], "silent")
        self.assertEqual(payload["zoneOffsetMinutes"], -180)
        self.assertEqual(payload["timezone"], "America/Santiago")
        self.assertEqual(payload["generatedAt"],
                         int(NOW.timestamp() * 1000))
        default = tasks_hud.build_payload(self.tasks, "today", ZONE, now=NOW)
        self.assertEqual(default["read"], "read")
        bogus = tasks_hud.build_payload(
            self.tasks, "today", ZONE, now=NOW, read="x")
        self.assertEqual(bogus["read"], "read")

    def test_unknown_day_has_no_window(self):
        self.assertIsNone(
            tasks_hud.build_payload(self.tasks, "next_week", ZONE, now=NOW))
        self.assertIsNone(
            tasks_hud.build_payload(self.tasks, None, ZONE, now=NOW))

    def test_hostile_titles_are_flattened_and_capped(self):
        nasty = task("9", "  línea1\n\n<img src=x onerror=1>\t" + "x" * 500,
                     0, 7, notes="n" * 1000)
        payload = tasks_hud.build_payload([nasty], "today", ZONE, now=NOW)
        row = payload["tasks"][0]
        self.assertNotIn("\n", row["title"])
        self.assertLessEqual(len(row["title"]), tasks_hud.MAX_TITLE)
        self.assertLessEqual(len(row["notes"]), tasks_hud.MAX_NOTES)
        # el texto viaja como DATO: el renderer lo pinta como texto, no HTML
        self.assertIn("<img", row["title"])

    def test_row_cap_keeps_the_real_total(self):
        many = [task(str(i), f"T{i:03d}", 0, 6 + (i % 12), i % 60)
                for i in range(tasks_hud.MAX_TASKS + 15)]
        payload = tasks_hud.build_payload(many, "today", ZONE, now=NOW)
        self.assertEqual(len(payload["tasks"]), tasks_hud.MAX_TASKS)
        self.assertEqual(payload["total"], tasks_hud.MAX_TASKS + 15)
        self.assertEqual(payload["truncated"], 15)
        self.assertIn(f"{tasks_hud.MAX_TASKS + 15} tareas",
                      tasks_hud.spoken_brief(payload))

    def test_bad_due_dates_are_skipped_not_fatal(self):
        broken = SimpleNamespace(
            id="x", title="Rota", status="pending", due_utc="no-es-fecha",
            description="", has_time=True)
        payload = tasks_hud.build_payload(
            [broken, task("1", "Buena", 0, 9)], "today", ZONE, now=NOW)
        self.assertEqual(self.titles(payload), ["Buena"])


class SpokenBriefTests(unittest.TestCase):
    def brief(self, tasks, day="today"):
        payload = tasks_hud.build_payload(tasks, day, ZONE, now=NOW)
        return tasks_hud.spoken_brief(payload)

    def test_brief_lists_real_tasks_with_times(self):
        text = self.brief([
            task("1", "Repaso SQL", 0, 9), task("2", "Comprar pan", 0),
            task("3", "Llamar a Pedro", 0, 18, 30)])
        self.assertTrue(text.startswith("Para hoy tienes 3 tareas pendientes."))
        self.assertIn("Primero, Comprar pan, todo el día.", text)
        self.assertIn("Luego, Repaso SQL, a las 09:00.", text)
        self.assertIn("Y por último, Llamar a Pedro, a las 18:30.", text)

    def test_the_speech_engine_says_the_hours_naturally(self):
        spoken = persona.spoken_version(
            self.brief([task("1", "Llamar", 0, 18, 30)]), max_sentences=None)
        self.assertIn("a las seis y media de la tarde", spoken)
        self.assertNotIn(":", spoken)

    def test_single_empty_and_overdue_wording(self):
        single = self.brief([task("1", "Única", 0, 9)])
        self.assertIn("tienes una tarea pendiente", single)
        self.assertIn("Es Única, a las 09:00.", single)
        empty = self.brief([])
        self.assertEqual(empty,
                         "No tienes tareas pendientes para hoy en TickTick.")
        late = self.brief([task("1", "Vieja", -1, 8)])
        self.assertTrue(late.startswith("No tienes tareas pendientes para hoy"))
        self.assertIn("Además, tienes una tarea atrasada.", late)
        two_late = self.brief([task("1", "A", -1, 8), task("2", "B", -3, 8)])
        self.assertIn("Además, tienes 2 tareas atrasadas.", two_late)

    def test_long_lists_stop_at_the_limit_and_point_to_the_window(self):
        many = [task(str(i), f"Tarea {i:02d}", 0, 6 + i) for i in range(12)]
        text = self.brief(many)
        self.assertIn("Tarea 07", text)
        self.assertNotIn("Tarea 08", text)
        self.assertIn("Y 4 más, que puedes ver en la ventana.", text)
        self.assertNotIn("Y por último", text)

    def test_tomorrow_items_in_a_two_day_brief_say_so(self):
        text = self.brief([task("1", "Hoy", 0, 9), task("2", "Mañana", 1, 10)],
                          day="today_tomorrow")
        self.assertIn("Para hoy y mañana tienes 2 tareas pendientes.", text)
        self.assertIn("mañana a las 10:00", text)


if __name__ == "__main__":
    unittest.main()
