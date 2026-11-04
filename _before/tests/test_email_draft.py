"""Tests de email_draft: sin red y sin claves del entorno (cerebro falso)."""

from __future__ import annotations

import unittest
from pathlib import Path

from aura.skill_registry import SkillContext, SkillExecutor, SkillRegistry

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / "aura" / "skills"


class FakeBrain:
    def __init__(self, reply: str = "Hola,\n\nQuedamos a las 10.\n\nUn saludo.",
                 *, flag: bool = True, boom: bool = False):
        self.reply = reply
        self.flag = flag
        self.boom = boom
        self.calls: list[list[dict]] = []

    def has_brain(self) -> bool:
        return self.flag

    def chat(self, messages, *, temperature=0.3, max_tokens=400, timeout=12.0):
        self.calls.append(messages)
        if self.boom:
            raise RuntimeError("proveedor caído")
        return self.reply, {"provider": "fake"}


def _context(brain=None) -> SkillContext:
    data = {} if brain is None else {"llm_client": brain}
    return SkillContext(data=data)


ARGS = {"recipient": "fulano@example.com", "subject": "Reunión",
        "body_prompt": "Confirma la reunión del jueves", "target_language": "es"}


class EmailDraftTests(unittest.TestCase):
    def setUp(self):
        from aura.skills import email_draft

        self.mod = email_draft

    def test_draft_is_done_and_asks_for_approval(self):
        brain = FakeBrain()
        result = self.mod.execute(dict(ARGS), _context(brain))
        self.assertTrue(result.success)
        self.assertTrue(result.verified)          # el borrador existe
        self.assertTrue(result.requires_approval)  # falta que lo envíe el usuario
        self.assertIsNone(result.error)
        self.assertIn("No envié", result.summary)
        self.assertIn("Quedamos a las 10", " ".join(result.evidence))

    def test_executor_reports_awaiting_approval_not_failure(self):
        executor = SkillExecutor(SkillRegistry([SKILLS]))
        outcome = executor.request("email_draft", dict(ARGS),
                                   context_data={"llm_client": FakeBrain()})
        self.assertEqual(outcome.status, "awaiting_approval")
        self.assertIsNotNone(outcome.result)
        self.assertTrue(outcome.result.success)

    def test_missing_fields(self):
        result = self.mod.execute({"recipient": "a@b.c", "subject": "Hola"},
                                  _context(FakeBrain()))
        self.assertFalse(result.success)
        self.assertEqual(result.error, "campos_faltantes")
        self.assertIn("contenido", result.summary)

    def test_without_brain(self):
        result = self.mod.execute(dict(ARGS), _context(FakeBrain(flag=False)))
        self.assertFalse(result.success)
        self.assertEqual(result.error, "sin_cerebro")

    def test_brain_failure_is_reported(self):
        result = self.mod.execute(dict(ARGS), _context(FakeBrain(boom=True)))
        self.assertFalse(result.success)
        self.assertEqual(result.error, "cerebro_error")

    def test_empty_draft_is_a_failure(self):
        result = self.mod.execute(dict(ARGS), _context(FakeBrain(reply="   ")))
        self.assertFalse(result.success)
        self.assertEqual(result.error, "cerebro_error")


if __name__ == "__main__":
    unittest.main()
