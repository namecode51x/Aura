"""Tests de todo_from_notes: crea tareas y empuja a las apps conectadas.

Nada de red: el runtime y el cerebro son falsos y se inyectan por contexto.
"""

from __future__ import annotations

import unittest
from pathlib import Path

from aura.skill_registry import SkillContext, SkillRegistry
from aura.skill_runtime import TaskPushReport

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / "aura" / "skills"


class FakeBrain:
    def __init__(self, reply="Comprar leche\n- Llamar al banco\n2. Enviar informe",
                 *, flag=True, boom=False):
        self.reply = reply
        self.flag = flag
        self.boom = boom
        self.calls = []

    def has_brain(self):
        return self.flag

    def chat(self, messages, *, temperature=0.3, max_tokens=400, timeout=12.0):
        self.calls.append(messages)
        if self.boom:
            raise RuntimeError("sin cuota")
        return self.reply, {}


class FakeRuntime:
    """Copia el contrato de aura.skill_runtime.Runtime."""

    def __init__(self, services=("notion", "ticktick"), duplicates=(),
                 errors=()):
        self.services = tuple(services)
        self.duplicates = list(duplicates)
        self.errors = list(errors)
        self.calls: list[list[str]] = []

    def create_tasks(self, titles):
        titles = list(titles)
        self.calls.append(titles)
        report = TaskPushReport(services=self.services)
        next_id = 100
        for title in titles:
            if title in self.duplicates:
                report.duplicates.append(title)
                continue
            report.created.append((next_id, title))
            if self.services:
                report.pushed[next_id] = {
                    name: f"https://{name}.example/{next_id}"
                    for name in self.services}
            next_id += 1
        report.errors.extend(self.errors)
        return report


def _context(brain, runtime) -> SkillContext:
    data = {"llm_client": brain}
    if runtime is not None:
        data["aura_runtime"] = runtime
    return SkillContext(data=data)


ARGS = {"note_text": "Reunión del lunes: comprar leche, llamar al banco.",
        "target_language": "es"}


class ParsingTests(unittest.TestCase):
    def test_parse_strips_bullets_and_numbers(self):
        from aura.skills.todo_from_notes import parse_tasks

        self.assertEqual(
            parse_tasks("Comprar leche\n- Llamar al banco\n2) Enviar informe\n*  x "),
            ["Comprar leche", "Llamar al banco", "Enviar informe", "x"])

    def test_parse_dedupes_and_limits(self):
        from aura.skills.todo_from_notes import MAX_TASKS, parse_tasks

        titles = parse_tasks("\n".join(f"tarea {i}" for i in range(40)))
        self.assertEqual(len(titles), MAX_TASKS)
        self.assertEqual(parse_tasks("A\nA\na"), ["A"])

    def test_parse_none(self):
        from aura.skills.todo_from_notes import parse_tasks

        self.assertEqual(parse_tasks("NINGUNA"), [])
        self.assertEqual(parse_tasks(""), [])


class TodoFromNotesTests(unittest.TestCase):
    def setUp(self):
        from aura.skills import todo_from_notes

        self.mod = todo_from_notes

    def test_creates_every_task_in_both_apps(self):
        runtime = FakeRuntime()
        result = self.mod.execute(dict(ARGS), _context(FakeBrain(), runtime))
        self.assertTrue(result.success)
        self.assertTrue(result.verified)
        self.assertEqual(runtime.calls[0],
                         ["Comprar leche", "Llamar al banco", "Enviar informe"])
        self.assertIn("3 tarea(s) creada(s)", result.summary)
        self.assertIn("notion", result.summary)
        self.assertIn("ticktick", result.summary)
        self.assertTrue(any("notion.example" in line for line in result.evidence))

    def test_says_honestly_when_no_app_is_connected(self):
        runtime = FakeRuntime(services=())
        result = self.mod.execute(dict(ARGS), _context(FakeBrain(), runtime))
        self.assertTrue(result.success)
        self.assertIn("solo en Aura", result.summary)
        self.assertIn("no están conectados", result.summary)

    def test_does_not_duplicate_existing_tasks(self):
        runtime = FakeRuntime(duplicates=("Comprar leche",))
        result = self.mod.execute(dict(ARGS), _context(FakeBrain(), runtime))
        self.assertTrue(result.success)
        self.assertIn("1 ya existían", result.summary)
        self.assertEqual(len(runtime.calls[0]), 3)
        self.assertTrue(any("ya existía" in line for line in result.evidence))

    def test_service_error_is_reported_and_not_verified(self):
        runtime = FakeRuntime(errors=("ticktick: sin permisos",))
        result = self.mod.execute(dict(ARGS), _context(FakeBrain(), runtime))
        self.assertTrue(result.success)
        self.assertFalse(result.verified)
        self.assertIn("sin permisos", result.summary)

    def test_no_tasks_found(self):
        result = self.mod.execute(dict(ARGS),
                                  _context(FakeBrain(reply="NINGUNA"), FakeRuntime()))
        self.assertFalse(result.success)
        self.assertEqual(result.error, "sin_tareas")

    def test_without_brain(self):
        result = self.mod.execute(dict(ARGS),
                                  _context(FakeBrain(flag=False), FakeRuntime()))
        self.assertFalse(result.success)
        self.assertEqual(result.error, "sin_cerebro")

    def test_brain_failure(self):
        result = self.mod.execute(dict(ARGS),
                                  _context(FakeBrain(boom=True), FakeRuntime()))
        self.assertFalse(result.success)
        self.assertEqual(result.error, "cerebro_error")

    def test_bad_language(self):
        result = self.mod.execute({"note_text": "hola mundo", "target_language": "fr"},
                                  _context(FakeBrain(), FakeRuntime()))
        self.assertFalse(result.success)
        self.assertEqual(result.error, "idioma_invalido")

    def test_manifest_requires_confirmation(self):
        registry = SkillRegistry([SKILLS])
        manifest = registry.get("todo_from_notes")
        self.assertTrue(manifest.confirmation_required)
        self.assertGreaterEqual(manifest.risk_level, 1)


if __name__ == "__main__":
    unittest.main()
