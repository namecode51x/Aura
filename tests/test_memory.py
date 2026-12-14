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

    def test_inferred_fact_does_not_replace_an_approved_memory(self):
        approved_id, _ = self.mem.remember(
            "Mi tienda habitual para compras es Amazon")
        self.assertEqual(self.mem.add_inferred_facts(
            ["Mi tienda habitual para compras es Mercado Libre"]), 0)
        active = self.mem.items(active_only=True)
        self.assertEqual([item.id for item in active], [approved_id])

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

    def test_inferred_items_are_retained_without_a_fixed_count_cap(self):
        self.db.execute(
            "WITH RECURSIVE facts(n) AS (SELECT 1 UNION ALL "
            "SELECT n + 1 FROM facts WHERE n < 301) "
            "INSERT INTO preferences "
            "(kind, content, status, active, created_at, updated_at, source) "
            "SELECT 'summary', 'Hecho singular de prueba ' || n, "
            "'inferred', 1, 1, 1, 'test' FROM facts")
        self.assertEqual(
            self.mem.add_inferred_facts(["Hecho singular de prueba 302"]), 1)
        self.assertEqual(len(self.mem.items(kind="summary")), 302)

    def test_context_items_prioritize_profile_facts_with_a_character_budget(self):
        project_id = self.mem.remember(
            "Estoy trabajando en mi proyecto Aura Desktop")[0]
        store_id = self.mem.remember(
            "Mi tienda habitual para compras es Mercado Libre")[0]
        self.mem.remember("Mi marca habitual de teclados es Keychron")
        for index in range(20):
            self.mem.remember(f"Prefiero detalle opcional numero {index}")

        selected = self.mem.context_items(limit=8, budget_chars=700)
        selected_ids = {item.id for item in selected}
        self.assertIn(project_id, selected_ids)
        self.assertIn(store_id, selected_ids)
        self.assertLessEqual(
            sum(min(len(item.content), 300) + 32 for item in selected), 700)

    def test_new_habitual_store_replaces_old_fact_and_keeps_provenance(self):
        old_id, _ = self.mem.remember(
            "Mi tienda habitual es Mercado Libre")
        new_id, created = self.mem.remember(
            "Mi tienda habitual es Amazon")
        self.assertTrue(created)
        active = self.mem.items(kind="preference", active_only=True)
        self.assertEqual([item.id for item in active], [new_id])
        history = self.db.query(
            "SELECT memory_id, previous_content, replaced_by, source "
            "FROM memory_history WHERE memory_id=?", (old_id,))
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["previous_content"],
                         "Mi tienda habitual es Mercado Libre")
        self.assertEqual(history[0]["replaced_by"], None)
        self.assertEqual(history[0]["source"], "user")

    def test_new_inferred_store_replaces_old_inferred_fact(self):
        self.assertEqual(self.mem.add_inferred_facts(
            ["Mi tienda habitual es Mercado Libre"]), 1)
        old = self.mem.items(kind="preference", active_only=True)[0]
        self.assertEqual(self.mem.add_inferred_facts(
            ["Mi tienda habitual es Amazon"]), 1)
        active = self.mem.items(kind="preference", active_only=True)
        self.assertEqual(len(active), 1)
        self.assertEqual(active[0].content, "Mi tienda habitual es Amazon")
        archived = self.db.query(
            "SELECT previous_content, source FROM memory_history "
            "WHERE memory_id=?", (old.id,))
        self.assertEqual(archived[0]["previous_content"],
                         "Mi tienda habitual es Mercado Libre")
        self.assertEqual(archived[0]["source"], "charla")

    def test_correcting_memory_archives_previous_value(self):
        item_id, _ = self.mem.remember("Mi tienda habitual es Mercado Libre")
        self.assertTrue(self.mem.edit(
            item_id, "Mi tienda habitual es Amazon",
            source="user_correction"))
        active = self.mem.items(active_only=True)
        self.assertEqual([item.content for item in active],
                         ["Mi tienda habitual es Amazon"])
        history = self.db.query(
            "SELECT previous_content, replaced_by, source FROM memory_history "
            "WHERE memory_id=?", (item_id,))
        self.assertEqual(history[0]["previous_content"],
                         "Mi tienda habitual es Mercado Libre")
        self.assertEqual(history[0]["replaced_by"], item_id)
        self.assertEqual(history[0]["source"], "user")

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

    def test_memory_scopes_and_temporary_mode_are_isolated(self):
        profile = memory.MemoryStore(self.db, scope="profile")
        project = memory.MemoryStore(self.db, scope="project")
        profile_id = profile.add("preference", "Prefiero respuestas cortas")
        project.add("project", "Proyecto secreto", source_ref="project:alpha")
        self.assertEqual([item.id for item in profile.items()], [profile_id])
        self.assertEqual([item.content for item in project.items()],
                         ["Proyecto secreto"])
        self.assertFalse(project.delete(profile_id))
        temporary = memory.MemoryStore(self.db, scope="project", temporary=True)
        self.assertEqual(temporary.items(), [])
        with self.assertRaises(ValueError):
            temporary.add("project", "no persistir")

    def test_expired_memory_is_not_read_and_source_erase_removes_derivatives(self):
        expired = self.mem.add("summary", "dato vencido", expires_at=1)
        self.assertNotIn(expired, [item.id for item in self.mem.items()])
        self.mem.add("project", "dato de proyecto", source_ref="capture:1")
        self.db.add_message("user", "captura privada", source_ref="capture:1")
        self.db.save_message_embedding(1, "[0.1, 0.2]")
        removed = self.mem.forget_source("capture:1")
        self.assertEqual(removed["preferences"], 1)
        self.assertEqual(self.db.search_messages(["captura"]), [])
        self.assertIsNone(self.db.message_embedding(1))


if __name__ == "__main__":
    unittest.main()
