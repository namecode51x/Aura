"""Tests de la memoria por pertinencia: un saludo no dispara tareas.

Caso raíz: "hola" inyectaba task_rules (Notion, etc.) y acciones previas
en el prompt de chat, y el modelo saltaba a temas que nadie pidió.
"""

import unittest

from aura import skill_router
from aura.brain import Brain
from aura.intents import build_stream_messages
from aura.memory import MemoryItem


def _item(item_id, kind, content, *, approved=True, source=""):
    return MemoryItem(
        id=item_id, kind=kind, content=content, approved=approved,
        active=True, created_at=1_700_000_000.0,
        updated_at=1_700_000_000.0, source=source)


class FakeMemoryStore:
    def __init__(self, items=None, actions=None, summaries=None,
                 relevant=None):
        self.items_list = items or []
        self.actions = actions or []
        self.summaries = summaries or []
        self.relevant = relevant or []
        self.calls = {"relevant_items": 0, "relevant_actions": 0,
                      "context_items": 0}

    def context_items(self, *, limit=12, budget_chars=2400):
        self.calls["context_items"] += 1
        return self.items_list[:limit]

    def relevant_items(self, query, limit=4, include_inferred=False):
        self.calls["relevant_items"] += 1
        return self.relevant[:limit]

    def relevant_actions(self, query, limit=2):
        self.calls["relevant_actions"] += 1
        return self.actions[:limit]

    def recent_summaries(self, limit=2):
        return self.summaries[:limit]


class FakeSettings:
    def __init__(self, values=None):
        self.values = values or {}

    def get(self, key, default=None):
        return self.values.get(key, default)


class FakeLLM:
    pass


class IsSmalltalkTests(unittest.TestCase):
    def test_pure_greetings_and_thanks(self):
        for text in ("hola", "¡Hola!", "buenas noches", "gracias",
                     "muchas gracias", "qué tal", "hola, ¿cómo estás?",
                     "oye aura, hola", "adiós", "hasta mañana bro",
                     "hola jajaja", "vale, perfecto"):
            with self.subTest(text=text):
                self.assertTrue(skill_router.is_smalltalk(text), text)

    def test_requests_are_never_smalltalk(self):
        for text in ("hola, agrega leche a la lista",
                     "agrégale azúcar al café", "resume este documento",
                     "abre spotify", "cuéntame un chiste",
                     "¿qué tiempo hará mañana?"):
            with self.subTest(text=text):
                self.assertFalse(skill_router.is_smalltalk(text), text)

    def test_empty_counts_as_smalltalk(self):
        self.assertTrue(skill_router.is_smalltalk(""))
        self.assertTrue(skill_router.is_smalltalk("   "))


class MemoryRulesForSmalltalkTests(unittest.TestCase):
    def setUp(self):
        self.store = FakeMemoryStore(items=[
            _item(1, "task_rule", "agregar ideas de video a Notion"),
            _item(2, "preference", "prefiere respuestas cortas"),
            _item(3, "preference", "no le gusta el fútbol", approved=False),
            _item(4, "decision", "usa VS Code para todo"),
        ], actions=[type("A", (), {"summary": "agregó nota a Notion"})()],
        summaries=[{"local_date": "2026-01-02",
                    "summary": "hablaron de Notion"}])
        self.brain = Brain(FakeLLM(), memory_store=self.store,
                           settings=FakeSettings())

    def test_greeting_injects_no_tasks_actions_or_summaries(self):
        rules = self.brain._memory_rules("hola")
        joined = "\n".join(rules)
        self.assertNotIn("Notion", joined)
        self.assertNotIn("Resumen de conversación", joined)
        self.assertIn("prefiere respuestas cortas", joined)
        self.assertLessEqual(len(rules), 4)

    def test_greeting_skips_relevant_and_action_queries(self):
        self.brain._memory_rules("hola")
        self.assertEqual(self.store.calls["relevant_items"], 0)
        self.assertEqual(self.store.calls["relevant_actions"], 0)

    def test_thanks_is_also_smalltalk(self):
        rules = self.brain._memory_rules("gracias!")
        self.assertNotIn("Notion", "\n".join(rules))


class MemoryRulesForRealMessagesTests(unittest.TestCase):
    def setUp(self):
        self.notion_task = _item(
            1, "task_rule", "agregar ideas de video a Notion")
        self.cafe_pref = _item(2, "preference", "toma el café sin azúcar")
        self.store = FakeMemoryStore(
            items=[self.notion_task, self.cafe_pref],
            relevant=[self.cafe_pref],
            actions=[type("A", (), {"summary": "agregó recordatorio"})()],
            summaries=[{"local_date": "2026-01-02", "summary": "café"}])
        self.brain = Brain(FakeLLM(), memory_store=self.store,
                           settings=FakeSettings())

    def test_relevant_items_come_first(self):
        rules = self.brain._memory_rules("¿qué café tomo?")
        self.assertIn("toma el café sin azúcar", rules[0])

    def test_actions_injected_for_imperative_only(self):
        rules = self.brain._memory_rules("agrega azúcar al café")
        self.assertIn("Cambio previo confirmado", "\n".join(rules))

    def test_actions_not_injected_for_questions(self):
        rules = self.brain._memory_rules("¿qué café tomo?")
        self.assertNotIn("Cambio previo confirmado", "\n".join(rules))
        self.assertEqual(self.store.calls["relevant_actions"], 0)


class KnowledgeGatingTests(unittest.TestCase):
    class FakeHit:
        def evidence_line(self):
            return "[contrato.txt] cláusula quinta"

    class FakeIndex:
        def search(self, query, limit=4):
            return [KnowledgeGatingTests.FakeHit()]

    def test_greeting_pulls_no_knowledge(self):
        brain = Brain(FakeLLM(), memory_store=None,
                      knowledge_index=self.FakeIndex())
        self.assertEqual(brain._knowledge_lines("hola"), [])

    def test_real_request_still_pulls_knowledge(self):
        brain = Brain(FakeLLM(), memory_store=None,
                      knowledge_index=self.FakeIndex())
        lines = brain._knowledge_lines("resume el contrato de arrendamiento")
        self.assertTrue(lines)
        self.assertIn("cláusula quinta", lines[0])


class PromptFramingTests(unittest.TestCase):
    def test_memory_framing_forbids_starting_tasks(self):
        messages = build_stream_messages(
            "hola", memory_rules=["Recuerdo aprobado [2026-01-01]: "
                                  "agregar ideas a Notion"])
        system = messages[0]["content"]
        self.assertIn("NO ejecutes ninguna tarea guardada", system)
        self.assertIn("solo al saludo", system)

    def test_no_framing_without_rules(self):
        messages = build_stream_messages("hola", memory_rules=[])
        self.assertNotIn("NO ejecutes", messages[0]["content"])


if __name__ == "__main__":
    unittest.main()
