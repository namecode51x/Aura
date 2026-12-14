import unittest
from datetime import datetime, timezone
from types import SimpleNamespace

from aura import day_planner
from aura.dates_es import get_zone


class DayPlannerTests(unittest.TestCase):
    def setUp(self):
        self.zone = get_zone("America/Santiago")
        self.now = datetime(2026, 12, 4, 8, 0, tzinfo=self.zone)

    @staticmethod
    def task(title, due_utc=None, *, has_time=False, priority=0):
        return SimpleNamespace(
            title=title, due_utc=due_utc, has_time=has_time,
            priority=priority, created_at=0)

    def test_orders_due_tasks_and_places_work_around_calendar_events(self):
        due = datetime(2026, 12, 4, 13, 0, tzinfo=self.zone)
        tasks = [
            self.task("Sin fecha"),
            self.task("Entrega", due.astimezone(timezone.utc).isoformat(),
                      has_time=True),
        ]
        events = [{
            "title": "Reunión",
            "start": "2026-12-04T10:00:00-03:00",
            "end": "2026-12-04T11:00:00-03:00",
        }]

        plan = day_planner.build_plan(
            tasks, events, now=self.now, timezone_name="America/Santiago")

        task_blocks = [block for block in plan.blocks if block.kind == "task"]
        event = next(block for block in plan.blocks if block.kind == "event")
        self.assertEqual([block.title for block in task_blocks],
                         ["Entrega", "Sin fecha"])
        self.assertEqual(task_blocks[0].start.hour, 9)
        self.assertEqual((event.start.hour, event.end.hour), (10, 11))
        for left, right in zip(plan.blocks, plan.blocks[1:]):
            self.assertLessEqual(left.end, right.start)
        self.assertEqual(plan.scheduled_task_count, 2)

    def test_earlier_due_time_precedes_later_high_priority_task(self):
        later = datetime(2026, 12, 4, 12, 0, tzinfo=self.zone)
        earlier = datetime(2026, 12, 4, 10, 0, tzinfo=self.zone)
        plan = day_planner.build_plan(
            [
                self.task("Alta prioridad", later.astimezone(
                    timezone.utc).isoformat(), has_time=True, priority=3),
                self.task("Vence primero", earlier.astimezone(
                    timezone.utc).isoformat(), has_time=True),
            ],
            [], now=self.now, timezone_name="America/Santiago")

        task_blocks = [block for block in plan.blocks if block.kind == "task"]
        self.assertEqual([block.title for block in task_blocks],
                         ["Vence primero", "Alta prioridad"])

    def test_all_day_event_blocks_work_window_and_task_remains_unscheduled(self):
        plan = day_planner.build_plan(
            [self.task("Preparar informe")],
            [{"title": "Feriado", "start": "2026-12-04",
              "end": "2026-12-05"}],
            now=self.now, timezone_name="America/Santiago")

        self.assertEqual(plan.scheduled_task_count, 0)
        self.assertEqual(plan.unscheduled_titles, ("Preparar informe",))
        event = next(block for block in plan.blocks if block.kind == "event")
        self.assertTrue(event.all_day)
        self.assertIn(
            "Hay 1 tarea pendiente",
            day_planner.spoken_summary(plan))

    def test_after_work_hours_targets_next_day_and_converts_timezone(self):
        late_utc = datetime(2026, 12, 4, 22, 30, tzinfo=timezone.utc)
        plan = day_planner.build_plan(
            [self.task("Plan de mañana")], [], now=late_utc,
            timezone_name="America/Santiago")

        self.assertTrue(plan.is_next_day)
        self.assertEqual(plan.target_date.isoformat(), "2026-12-05")
        task = next(block for block in plan.blocks if block.kind == "task")
        self.assertEqual(task.start.hour, 9)
        self.assertEqual(
            day_planner.target_date(late_utc, "America/Santiago"),
            plan.target_date)

    def test_calendar_overlap_and_late_deadline_never_create_overlap(self):
        due = datetime(2026, 12, 4, 10, 15, tzinfo=self.zone)
        plan = day_planner.build_plan(
            [self.task("Urgente", due.astimezone(timezone.utc).isoformat(),
                       has_time=True)],
            [{"title": "Bloque ocupado",
              "start": "2026-12-04T09:30:00-03:00",
              "end": "2026-12-04T10:30:00-03:00"}],
            now=self.now, timezone_name="America/Santiago")

        self.assertEqual(plan.scheduled_task_count, 0)
        self.assertEqual(plan.unscheduled_titles, ("Urgente",))
        blocks = sorted(plan.blocks, key=lambda block: block.start)
        for left, right in zip(blocks, blocks[1:]):
            self.assertLessEqual(left.end, right.start)

    def test_invalid_work_window_is_reported(self):
        with self.assertRaises(ValueError):
            day_planner.build_plan(
                [], [], now=self.now, work_start="17:00", work_end="09:00")


if __name__ == "__main__":
    unittest.main()
