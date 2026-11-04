"""Tests de meeting_notes: acta redactada + nota en Notion/copia local.

Sin red: el cerebro y el runtime son falsos y se inyectan por contexto.
"""

from __future__ import annotations

import unittest
from pathlib import Path

from aura.skill_registry import SkillContext, SkillRegistry

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / "aura" / "skills"

MINUTES = ("Asistentes: Ana y Luis\nTemas: presupuesto\n"
           "Decisiones: aprobar 10%\nAcciones: enviar informe")


class FakeBrain:
    def __init__(self, reply=MINUTES, *, flag=True, boom=False):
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
    def __init__(self, *, services=("notion",), notion=True, local=True,
                 error=""):
        self.services = tuple(services)
        self.notion = notion
        self.local = local
        self.error = error
        self.notes: list[str] = []

    def save_note(self, text, *, title=""):
        from aura.skill_runtime import NoteReport

        self.notes.append(text)
        report = NoteReport(services=self.services, local_saved=self.local,
                            error=self.error)
        if self.notion and "notion" in self.services:
            report.notion_id = "page-1"
            report.notion_url = "https://notion.so/page-1"
        return report


def _context(brain, runtime) -> SkillContext:
    data = {"llm_client": brain}
    if runtime is not None:
        data["aura_runtime"] = runtime
    return SkillContext(data=data)


ARGS = {"transcription": "Ana: subimos el presupuesto un 10%. Luis: ok.",
        "target_language": "es"}


class MeetingNotesTests(unittest.TestCase):
    def setUp(self):
        from aura.skills import meeting_notes

        self.mod = meeting_notes

    def test_saves_to_notion_and_local_copy(self):
        runtime = FakeRuntime()
        result = self.mod.execute(dict(ARGS), _context(FakeBrain(), runtime))
        self.assertTrue(result.success)
        self.assertTrue(result.verified)
        self.assertEqual(runtime.notes, [MINUTES])
        self.assertIn("notion.so/page-1", result.summary)
        self.assertIn("copia local", result.summary)

    def test_not_connected_says_so(self):
        runtime = FakeRuntime(services=(), notion=False)
        result = self.mod.execute(dict(ARGS), _context(FakeBrain(), runtime))
        self.assertTrue(result.success)
        self.assertIn("copia local", result.summary)
        self.assertNotIn("notion.so", result.summary)

    def test_storage_failure_is_honest(self):
        runtime = FakeRuntime(notion=False, local=False, error="disco lleno")
        result = self.mod.execute(dict(ARGS), _context(FakeBrain(), runtime))
        self.assertFalse(result.success)
        self.assertEqual(result.error, "guardado_fallido")
        self.assertIn("disco lleno", result.summary)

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

    def test_empty_minutes(self):
        result = self.mod.execute(dict(ARGS),
                                  _context(FakeBrain(reply="  "), FakeRuntime()))
        self.assertFalse(result.success)

    def test_manifest_requires_confirmation(self):
        manifest = SkillRegistry([SKILLS]).get("meeting_notes")
        self.assertTrue(manifest.confirmation_required)


if __name__ == "__main__":
    unittest.main()
