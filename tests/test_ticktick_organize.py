"""Tests de la skill ticktick_organize (organizar solo cuando se pide)."""

import unittest
from datetime import date, datetime, timedelta
from unittest.mock import MagicMock

from aura.skill_registry import SkillContext, SkillRegistry
from aura.integrations import RemoteTask
from aura.skills import ticktick_organize

TODAY = date(2026, 2, 10)
WEEK_END = TODAY + timedelta(days=7)


class FakeSettings:
    def __init__(self, values=None):
        self.values = values or {}

    def get(self, key, default=None):
        return self.values.get(key, default)


def _task(task_id, title, *, due=None, status="pending", list_id="l1"):
    return RemoteTask(task_id, title, due_utc=due, status=status,
                      list_id=list_id)


class FakeAdapter:
    def __init__(self, tasks, projects):
        self._tasks = tasks
        self._projects = projects
        self.calls = []

    def list_tasks(self):
        self.calls.append(("list_tasks",))
        return list(self._tasks)

    def projects(self):
        self.calls.append(("projects",))
        return list(self._projects)

    def _call(self, method, path, json=None):
        self.calls.append((method, path, json))
        if path == "/project":
            return {"id": f"new-{json['name']}"}
        return {"id": json.get("id", "")}


TODAY = date(2026, 2, 10)
PROJECTS = [{"id": "l1", "name": "Bandeja"}, {"id": "l2", "name": "Hoy"}]


def _context(adapter=None, cancel=False, today=TODAY):
    import threading
    event = threading.Event()
    if cancel:
        event.set()
    data = {"ticktick_adapter": adapter,
            "settings": FakeSettings({"timezone": "UTC"}),
            "today": today}
    return SkillContext(data=data, cancel_event=event)


class BucketTests(unittest.TestCase):
    def test_buckets_by_due_date(self):
        self.assertEqual(
            ticktick_organize._bucket_for(None, TODAY, WEEK_END),
            "sin_fecha")
        self.assertEqual(
            ticktick_organize._bucket_for(
                datetime(2026, 2, 9, 12), TODAY, WEEK_END), "vencidas")
        self.assertEqual(
            ticktick_organize._bucket_for(
                datetime(2026, 2, 10, 23), TODAY, WEEK_END), "hoy")
        self.assertEqual(
            ticktick_organize._bucket_for(
                datetime(2026, 2, 14, 10), TODAY, WEEK_END), "semana")
        self.assertIsNone(
            ticktick_organize._bucket_for(
                datetime(2026, 3, 30, 10), TODAY, WEEK_END))


class BuildPlanTests(unittest.TestCase):
    def name_of(self, list_id):
        return {"l1": "Bandeja", "l2": "Hoy"}.get(list_id, "")

    def test_moves_pending_tasks_to_their_date_list(self):
        tasks = [
            _task("t1", "Pagar agua", due="2026-02-08T12:00:00+00:00",
                  list_id="l1"),
            _task("t2", "Llamar al médico", due="2026-02-10T15:00:00+00:00",
                  list_id="l1"),
            _task("t3", "Proyecto grande", due="2026-03-01T15:00:00+00:00"),
        ]
        moves = ticktick_organize.build_plan(tasks, self.name_of, TODAY)
        targets = {move["task_id"]: move["to"] for move in moves}
        self.assertEqual(targets["t1"], "Vencidas")
        self.assertEqual(targets["t2"], "Hoy")
        self.assertNotIn("t3", targets)

    def test_completed_tasks_never_moved(self):
        tasks = [_task("t1", "Ya hecha", due="2026-02-01T12:00:00+00:00",
                       status="completed")]
        self.assertEqual(
            ticktick_organize.build_plan(tasks, self.name_of, TODAY), [])

    def test_tasks_already_in_place_are_not_moved(self):
        tasks = [_task("t1", "Hoy de verdad",
                       due="2026-02-10T15:00:00+00:00", list_id="l2")]
        moves = ticktick_organize.build_plan(tasks, self.name_of, TODAY)
        self.assertEqual(moves, [])

    def test_far_future_tasks_are_left_alone(self):
        tasks = [_task("t1", "Algún día", due="2026-06-01T12:00:00+00:00")]
        self.assertEqual(
            ticktick_organize.build_plan(tasks, self.name_of, TODAY), [])

    def test_cap_of_moves(self):
        tasks = [_task(f"t{i}", f"Vencida {i}",
                       due="2026-01-01T12:00:00+00:00")
                 for i in range(ticktick_organize.MAX_MOVES + 10)]
        moves = ticktick_organize.build_plan(tasks, self.name_of, TODAY)
        self.assertEqual(len(moves), ticktick_organize.MAX_MOVES)


class SkillActionsTests(unittest.TestCase):
    def test_overview_groups_by_list_without_writes(self):
        adapter = FakeAdapter(
            [_task("t1", "Comprar pan", due="2026-02-11T12:00:00+00:00")],
            PROJECTS)
        result = ticktick_organize.execute(
            {"action": "overview"}, _context(adapter))
        self.assertTrue(result.success, result.summary)
        self.assertTrue(result.verified)
        self.assertIn("Bandeja", result.evidence[0])
        self.assertTrue(
            all(call[0] in ("list_tasks", "projects")
                for call in adapter.calls))

    def test_plan_shows_moves_without_writes(self):
        adapter = FakeAdapter(
            [_task("t1", "Pagar agua", due="2026-02-08T12:00:00+00:00")],
            PROJECTS)
        result = ticktick_organize.execute(
            {"action": "plan"}, _context(adapter))
        self.assertTrue(result.success, result.summary)
        self.assertIn("Vencidas", result.evidence[0])
        self.assertTrue(
            all(call[0] in ("list_tasks", "projects")
                for call in adapter.calls))

    def test_apply_creates_missing_lists_and_moves(self):
        adapter = FakeAdapter(
            [_task("t1", "Pagar agua", due="2026-02-08T12:00:00+00:00")],
            PROJECTS)
        result = ticktick_organize.execute(
            {"action": "apply"}, _context(adapter))
        self.assertTrue(result.success, result.summary)
        self.assertTrue(result.verified)
        created = [call for call in adapter.calls
                   if call[:2] == ("POST", "/project")]
        self.assertEqual(len(created), 1)
        self.assertEqual(created[0][2]["name"], "Vencidas")
        moved = [call for call in adapter.calls
                 if call[0] == "POST" and call[1].startswith("/task/")]
        self.assertEqual(len(moved), 1)
        self.assertEqual(moved[0][2]["projectId"], "new-Vencidas")

    def test_apply_stops_on_first_failure_and_reports(self):
        adapter = FakeAdapter(
            [_task(f"t{i}", f"Vencida {i}",
                   due="2026-01-0%iT12:00:00+00:00" % (i + 1))
             for i in range(3)],
            PROJECTS)

        def failing_call(method, path, json=None):
            adapter.calls.append((method, path, json))
            if path.startswith("/task/t2"):
                raise RuntimeError("boom")
            if path == "/project":
                return {"id": f"new-{json['name']}"}
            return {"id": json.get("id", "")}

        adapter._call = failing_call
        result = ticktick_organize.execute(
            {"action": "apply"}, _context(adapter))
        self.assertFalse(result.success)
        self.assertIn("Vencida 0", "\n".join(result.evidence))
        self.assertIn("Vencida 1", "\n".join(result.evidence))
        self.assertNotIn("Vencida 2", "\n".join(result.evidence))

    def test_already_organized_reports_cleanly(self):
        adapter = FakeAdapter(
            [_task("t1", "Hoy", due="2026-02-10T12:00:00+00:00",
                   list_id="l2")],
            PROJECTS)
        for action in ("plan", "apply"):
            result = ticktick_organize.execute(
                {"action": action}, _context(adapter))
            self.assertTrue(result.success, result.summary)
            self.assertIn("ya están organizadas", result.summary)

    def test_cancelled_run_is_rejected(self):
        result = ticktick_organize.execute(
            {"action": "plan"}, _context(cancel=True))
        self.assertFalse(result.success)
        self.assertIn("cancelada", result.summary)

    def test_invalid_action_is_rejected(self):
        result = ticktick_organize.execute(
            {"action": "delete"}, _context(FakeAdapter([], PROJECTS)))
        self.assertFalse(result.success)
        self.assertEqual(result.error, "invalid_action")

    def test_missing_token_reports_honestly(self):
        class FakeSecrets:
            def get_integration_secret(self, service):
                return ""

        context = SkillContext(data={
            "secrets": FakeSecrets(),
            "settings": FakeSettings()})
        result = ticktick_organize.execute({"action": "plan"}, context)
        self.assertFalse(result.success)
        self.assertEqual(result.error, "ticktick_error")
        self.assertIn("no está conectado", result.summary)


class ManifestTests(unittest.TestCase):
    def test_manifest_risk_2_confirmation_no_automation(self):
        registry = SkillRegistry(["aura/skills"])
        manifest = registry.get("ticktick_organize")
        self.assertEqual(manifest.risk_level, 2)
        self.assertTrue(manifest.confirmation_required)
        self.assertIsNone(manifest.automation)
        self.assertEqual(tuple(manifest.network_domains),
                         ("api.ticktick.com",))


if __name__ == "__main__":
    unittest.main()
