import unittest
import tempfile
from pathlib import Path

from aura import config, memory
from aura.db import Database


class MemoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        config.set_data_dir_for_tests(Path(self.tmp.name))
        self.db = Database(config.db_path())
        self.mem = memory.MemoryStore(self.db)

    def tearDown(self):
        self.db.close()
        config.set_data_dir_for_tests(None)
        self.tmp.cleanup()

    def test_builtin_rule_seeds_once_and_stays_approved(self):
        self.mem.seed_builtin_rules()
        earones = self.mem.add("preference", "sin audionotas en mis replies",
                               approved=False)
        self.mem.seed_builtin_rules()   # idempotent
        rules = self.mem.items(kind="task_rule")
        self.assertEqual(len(rules), 1)
        self.assertTrue(rules[0].approved)
        prefs = self.mem.items(kind="preference")
        self.assertEqual(len(prefs), 1)
        self.assertFalse(prefs[0].approved)     # inferred state works

    def test_edit_approve_delete(self):
        item_id = self.mem.add("project", "App Aura Desktop")
        self.assertTrue(self.mem.edit(item_id, "App Aura Desktop fase 2"))
        self.assertTrue(self.mem.approve(item_id, True))
        items = self.mem.items(kind="project")
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].content, "App Aura Desktop fase 2")
        self.assertTrue(self.mem.delete(item_id))
        self.assertEqual(len(self.mem.items(kind="project")), 0)
        self.assertFalse(self.mem.delete(999))

    def test_invalid_kind_rejected(self):
        with self.assertRaises(ValueError):
            _ = self.mem.add("tokens_dinero", "prohibit", approved=True)

    # -- memoria semantica automatica ----------------------------------------
    def test_inferred_facts_are_stored_with_provenance(self):
        saved = self.mem.add_inferred_facts(
            ["Prefiere respuestas cortas"], source="charla")
        self.assertEqual(saved, 1)
        item = self.mem.items(kind="preference")[0]
        self.assertFalse(item.approved)
        self.assertEqual(item.source, "charla")

    def test_inferred_facts_do_not_duplicate(self):
        self.mem.add_inferred_facts(["Prefiere respuestas cortas"])
        saved = self.mem.add_inferred_facts(
            ["prefiere respuestas cortas", "Prefiere respuestas cortas."])
        self.assertEqual(saved, 0)
        self.assertEqual(len(self.mem.items(kind="preference")), 1)

    def test_near_duplicate_facts_are_merged(self):
        self.mem.add_inferred_facts(["Prefiere VS Code para programar"],)
        saved = self.mem.add_inferred_facts(
            ["Prefiere VS Code para programar en Windows"])
        self.assertEqual(saved, 0)

    def test_secrets_are_never_saved_as_facts(self):
        saved = self.mem.add_inferred_facts(
            ["Su clave de groq es gsk_abcdef1234567890"])
        self.assertEqual(saved, 0)
        self.assertEqual(self.mem.items(), [])

    def test_inferred_items_are_capped(self):
        original = memory.MAX_INFERRED_ITEMS
        memory.MAX_INFERRED_ITEMS = 2
        try:
            for index in range(4):
                self.mem.add_inferred_facts([f"Hecho numero {index}"])
            self.assertEqual(len(self.mem.items(kind="summary")), 2)
        finally:
            memory.MAX_INFERRED_ITEMS = original

    def test_wipe_removes_facts_and_actions_but_reseeds_rules(self):
        self.mem.seed_builtin_rules()
        self.mem.add_inferred_facts(["Prefiere respuestas cortas"])
        self.mem.record_action("create_task", "gym", "Tarea creada",
                                verified=True)
        self.assertEqual(self.mem.wipe(), 1)      # solo el hecho del usuario
        self.assertEqual(self.mem.items(kind="preference"), [])
        self.assertEqual(self.mem.recent_actions(), [])
        self.assertEqual(len(self.mem.items(kind="task_rule")), 1)

    # -- comandos nuevos ------------------------------------------------------
    def test_conversation_search_command(self):
        for text, expected in (
                ("que hablamos sobre el proyecto vyncs", "el proyecto vyncs"),
                ("que hablamos de Aura", "Aura"),
                ("recuerdas cuando hablamos de la boda", "la boda"),
                ("busca en nuestras conversaciones el bug del login",
                 "el bug del login")):
            cmd = memory.parse_memory_command(text)
            self.assertIsNotNone(cmd, text)
            self.assertEqual(cmd.action, "search_conversations", text)
            self.assertEqual(cmd.content, expected, text)

    def test_wipe_commands(self):
        for text, scope in (("borra el historial", "chat"),
                            ("borra mi historial de conversaciones", "chat"),
                            ("limpia el chat", "chat"),
                            ("borra toda tu memoria", "all"),
                            ("olvida todo", "all"),
                            ("borra todo lo que recuerdas de mi", "all")):
            cmd = memory.parse_memory_command(text)
            self.assertIsNotNone(cmd, text)
            self.assertEqual(cmd.action, "wipe", text)
            self.assertEqual(cmd.content, scope, text)

    def test_forget_single_memory_still_works(self):
        cmd = memory.parse_memory_command(
            "olvida que me gusta el cafe en tu memoria")
        self.assertEqual(cmd.action, "forget")
        self.assertEqual(cmd.content, "me gusta el cafe")


if __name__ == "__main__":
    unittest.main()
