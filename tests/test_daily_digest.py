"""Tests de daily_digest: lee las tareas pendientes reales, sin escribir."""

from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from aura.skill_registry import SkillContext


class FakeBrain:
    def __init__(self, reply="Tienes dos cosas para hoy.", *, flag=True, boom=False):
        self.reply = reply
        self.flag = flag
        self.boom = boom
        self.calls = []

    def has_brain(self):
        return self.flag

    def chat(self, messages, *, temperature=0.3, max_tokens=400, timeout=12.0):
        self.calls.append(messages)
        if self.boom:
            raise RuntimeError("proveedor caído")
        return self.reply, {}


class FakeTasks:
    def __init__(self, titles=("Comprar leche", "Llamar al banco")):
        self.titles = list(titles)

    def list_pending(self):
        return [SimpleNamespace(title=title, due_display="hoy 18:00")
                for title in self.titles]


class FakeRuntime:
    def __init__(self, tasks):
        self.task_store = FakeTasks(tasks)


def _context(brain=None, tasks=("Comprar leche", "Llamar al banco")):
    data = {"aura_runtime": FakeRuntime(tasks)}
    if brain is not None:
        data["llm_client"] = brain
    return SkillContext(data=data)


def _google_context(brain):
    app = SimpleNamespace(settings=SimpleNamespace(get=lambda key, default=None: {
        "integrations": {"gmail": True, "google_calendar": True},
        "timezone": "America/Santiago",
    }.get(key, default)))
    return SkillContext(data={
        "aura_runtime": FakeRuntime(("Preparar informe",)),
        "llm_client": brain,
        "app": app,
        "secrets": object(),
    })


class DailyDigestTests(unittest.TestCase):
    def setUp(self):
        from aura.skills import daily_digest

        self.mod = daily_digest

    def test_uses_real_pending_tasks(self):
        brain = FakeBrain()
        result = self.mod.execute({}, _context(brain))
        self.assertTrue(result.success)
        self.assertTrue(result.verified)
        self.assertIn("Tienes dos cosas", result.summary)
        self.assertEqual(len(brain.calls), 1)
        self.assertIn("Comprar leche", brain.calls[0][1]["content"])

    def test_without_brain_lists_tasks_instead_of_inventing(self):
        result = self.mod.execute({}, _context(FakeBrain(flag=False)))
        self.assertTrue(result.success)
        self.assertIn("2 tarea(s) pendiente(s)", result.summary)
        self.assertIn("Llamar al banco", result.summary)

    def test_brain_failure_falls_back_to_real_list(self):
        result = self.mod.execute({}, _context(FakeBrain(boom=True)))
        self.assertTrue(result.success)
        self.assertIn("Comprar leche", result.summary)

    def test_no_pending_tasks(self):
        result = self.mod.execute({}, _context(FakeBrain(), tasks=()))
        self.assertTrue(result.success)
        self.assertIn("no tienes tareas pendientes", result.summary.lower())
        self.assertEqual(result.evidence, ["0 tareas pendientes."])

    def test_never_claims_tasks_that_do_not_exist(self):
        result = self.mod.execute({}, _context(FakeBrain(), tasks=()))
        self.assertNotIn("Comprar", result.summary)

    def test_google_personal_data_is_summarized_without_cloud_llm(self):
        brain = FakeBrain()
        with patch(
                "aura.google_readonly.fetch_personal_briefing",
                return_value={
                    "events": [{"title": "Médico", "start": "2026-12-04T10:00:00Z"}],
                    "emails": [{"sender": "ana@example.com", "subject": "Cita"}],
                    "unread_count": 1,
                    "errors": [],
                }) as fetch:
            result = self.mod.execute({}, _google_context(brain))
        self.assertTrue(result.success)
        self.assertIn("Médico", result.summary)
        self.assertIn("Cita", result.summary)
        self.assertNotIn("ana@example.com", result.summary)
        self.assertIn("no se enviaron al proveedor de IA", result.summary)
        self.assertEqual(brain.calls, [])
        fetch.assert_called_once()


if __name__ == "__main__":
    unittest.main()
