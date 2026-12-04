import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from aura import config, memory
from aura.app import AuraApp
from aura.db import Database
from aura.router import Command


class MemoryCommandTests(unittest.TestCase):
    def test_explicit_memory_phrases_parse_with_accents_and_filler(self):
        cases = {
            "guarda que prefiero respuestas cortas en tu memoria bro":
                ("save", "prefiero respuestas cortas"),
            "guárdame que me llames bro en mi memoria":
                ("save", "me llames bro"),
            "recuerda mi proyecto Aura en memoria":
                ("save", "mi proyecto Aura"),
            "haz la tarea del gimnasio y guárdalo en tu memoria bro":
                ("save_then_act", "haz la tarea del gimnasio"),
            "qué recuerdas de mí": ("list", ""),
            "qué recuerdas de Aura": ("search", "Aura"),
            "qué hiciste con gimnasio": ("search", "gimnasio"),
            "qué hiciste hoy": ("activity", "today"),
            "olvida respuestas cortas de tu memoria": ("forget",
                                                        "respuestas cortas"),
        }
        for text, (action, content) in cases.items():
            with self.subTest(text=text):
                parsed = memory.parse_memory_command(text)
                self.assertIsNotNone(parsed)
                self.assertEqual(parsed.action, action)
                self.assertEqual(parsed.content, content)

    def test_explicit_correction_and_forget_id_parse(self):
        correction = memory.parse_memory_command(
            "corrige el recuerdo #12 por: Mi tienda habitual es Amazon")
        self.assertEqual(correction.action, "correct")
        self.assertEqual(correction.item_id, 12)
        self.assertEqual(correction.content, "Mi tienda habitual es Amazon")

        deletion = memory.parse_memory_command("olvida recuerdo #12")
        self.assertEqual(deletion.action, "forget_id")
        self.assertEqual(deletion.item_id, 12)

    def test_memory_phrase_is_not_detected_without_explicit_memory_request(self):
        self.assertIsNone(memory.parse_memory_command("recuerda comprar leche"))
        self.assertIsNone(memory.parse_memory_command("me gusta el café"))

    def test_credential_like_content_is_rejected(self):
        for content in (
                "mi contraseña es hunter2",
                "mi clave es gsk_abcdefghijklmnop",
                "texto pegado tvly-abcdefghijklmnop",
                "Bearer abcdefghijk",
                "token para la cuenta"):
            with self.subTest(content=content):
                self.assertTrue(memory.is_sensitive_content(content))

    def test_generic_credential_values_are_redacted_before_processing(self):
        for value in (
                "Mi contraseña es hunter2, guárdala",
                "API key: abcdef123456",
                "Authorization: Bearer abcdef123456"):
            safe, changed = memory.redact_sensitive_content(value)
            self.assertTrue(changed)
            self.assertNotIn("hunter2", safe)
            self.assertNotIn("abcdef123456", safe)
        self.assertFalse(memory.is_sensitive_content(
            "prefiero que me llames bro"))


class MemoryStoreLongTermTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        config.set_data_dir_for_tests(Path(self.tmp.name))
        self.db = Database(config.db_path())
        self.store = memory.MemoryStore(self.db)

    def tearDown(self):
        self.db.close()
        config.set_data_dir_for_tests(None)
        self.tmp.cleanup()

    def test_explicit_save_is_approved_deduplicated_and_persistent(self):
        item_id, created = self.store.remember(
            "Prefiero que me llames bro")
        self.assertTrue(created)
        item = self.store.items()[0]
        self.assertEqual(item.id, item_id)
        self.assertEqual(item.kind, "preference")
        self.assertTrue(item.approved)

        duplicate_id, created = self.store.remember(
            "Prefiero que me llames bro")
        self.assertEqual(duplicate_id, item_id)
        self.assertFalse(created)

        restored = memory.MemoryStore(self.db)
        self.assertEqual(restored.items()[0].content,
                         "Prefiero que me llames bro")

    def test_relevant_retrieval_includes_preferences_and_matching_context_only(self):
        self.store.remember("Prefiero que me llames bro")
        project_id = self.store.add("project", "Estoy trabajando en Aura Desktop")
        self.store.add("summary", "Mi receta favorita es lasaña")

        items = self.store.relevant_items("mejorar Aura Desktop", limit=4)
        self.assertEqual(
            {item.id for item in items},
            {1, project_id},
        )
        self.assertNotIn("lasaña", " ".join(item.content for item in items))

    def test_inferred_and_inactive_memories_are_not_retrieved(self):
        inferred = self.store.add("project", "Proyecto Aura local", approved=False)
        inactive = self.store.add("project", "Proyecto Aura privado")
        self.store.db.execute(
            "UPDATE preferences SET active=0 WHERE id=?", (inactive,))
        self.assertEqual(self.store.relevant_items("proyecto Aura"), [])
        self.assertNotEqual(inferred, inactive)

    def test_forget_matches_explicit_content_only(self):
        self.store.remember("Prefiero que me llames bro")
        self.store.remember("Estoy trabajando en Aura Desktop")
        removed = self.store.forget_matching("llames bro")
        self.assertEqual(removed, 1)
        self.assertEqual(len(self.store.items()), 1)

    def test_verified_actions_are_persistent_and_retrieved_only_when_relevant(self):
        action_id = self.store.record_action(
            "task_created", "plan gimnasio",
            "AURA creó la tarea «plan gimnasio».", verified=True)
        self.assertGreater(action_id, 0)
        self.assertEqual(len(self.store.recent_actions()), 1)
        self.assertEqual(
            [item.subject for item in self.store.relevant_actions("gimnasio")],
            ["plan gimnasio"],
        )
        self.assertEqual(self.store.relevant_actions("receta de lasaña"), [])

        self.assertEqual(self.store.forget_matching("gimnasio"), 1)
        self.assertEqual(self.store.recent_actions(), [])

    def test_unverified_action_cannot_be_added_to_the_action_memory(self):
        with self.assertRaisesRegex(ValueError, "verificados"):
            self.store.record_action(
                "task_created", "plan gimnasio",
                "AURA intentó crear la tarea «plan gimnasio».")
        self.assertEqual(self.store.recent_actions(), [])

    def test_sensitive_or_oversized_memories_are_not_saved(self):
        with self.assertRaisesRegex(ValueError, "No guardo"):
            self.store.remember("mi contraseña es hunter2")
        with self.assertRaisesRegex(ValueError, "muy largo"):
            self.store.remember("x" * (memory.MAX_MEMORY_CHARS + 1))
        self.assertEqual(self.store.items(), [])


class MemoryCommandAppTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        config.set_data_dir_for_tests(Path(self.tmp.name))
        self.db = Database(config.db_path())
        self.store = memory.MemoryStore(self.db)

    def tearDown(self):
        self.db.close()
        config.set_data_dir_for_tests(None)
        self.tmp.cleanup()

    def make_app(self):
        app = AuraApp.__new__(AuraApp)
        app.SETTINGS_COMMANDS = set()
        app.brain = SimpleNamespace(secret_command=lambda _text, **_kwargs:
                                    SimpleNamespace(handled=False),
                                    remember=Mock(), recall=None,
                                    conversation=SimpleNamespace(clear=Mock()))
        app.memory = self.store
        app._chat_message = Mock()
        app._audit = Mock()
        app._start_memory_skill = Mock()
        app._spotify_command = lambda _text: False
        app._spotify_library_command = lambda _text: False
        app._pending_spotify = []
        app._pending_dup = None
        app._pending_power = None
        app.updater = SimpleNamespace(command=lambda _text:
                                      SimpleNamespace(handled=False))
        app.log = Mock()
        return app

    def test_direct_save_is_handled_without_llm_or_action_routing(self):
        app = self.make_app()
        app._execute = Mock()
        app._brain_step = Mock()
        with patch("aura.app.router.route") as route:
            app.handle_user_text(
                "Aura, guarda que prefiero que me llames bro en tu memoria bro")
        self.assertEqual(self.store.items(), [])
        app._start_memory_skill.assert_called_once()
        self.assertEqual(app._start_memory_skill.call_args.args[0],
                         "memory_manage")
        self.assertEqual(
            app._start_memory_skill.call_args.args[1]["action"], "save")
        route.assert_not_called()
        app._brain_step.assert_not_called()
        app._execute.assert_not_called()

    def test_direct_memory_search_uses_saved_facts_and_actions(self):
        self.store.remember("Estoy preparando una rutina de gimnasio")
        self.store.record_action(
            "task_created", "plan gimnasio",
            "AURA creó la tarea «plan gimnasio».", verified=True)
        app = self.make_app()
        app._execute = Mock()
        app._brain_step = Mock()
        with patch("aura.app.router.route") as route:
            app.handle_user_text("qué recuerdas de gimnasio")
        route.assert_not_called()
        app._brain_step.assert_not_called()
        app._execute.assert_not_called()
        app._start_memory_skill.assert_called_once()
        self.assertEqual(app._start_memory_skill.call_args.args[0],
                         "memory_lookup")
        self.assertEqual(app._start_memory_skill.call_args.args[1]["scope"],
                         "all")

    def test_compound_save_records_action_then_routes_action_text(self):
        app = self.make_app()
        app._execute = Mock()
        app._brain_step = Mock()
        expected = Command(intent="create_task", arg="gym")

        class ImmediateThread:
            def __init__(self, target, args, **_kwargs):
                self.target = target
                self.args = args

            def start(self):
                self.target(*self.args)

        with (patch("aura.app.router.route", return_value=expected) as route,
              patch("aura.app.threading.Thread", ImmediateThread)):
            app.handle_user_text(
                "crea una tarea para ir al gimnasio y guárdalo en tu memoria")
        route.assert_not_called()
        app._execute.assert_not_called()
        app._start_memory_skill.assert_called_once()
        self.assertEqual(app._start_memory_skill.call_args.args[0],
                         "memory_manage")

    def test_rejected_sensitive_memory_is_masked_in_chat_history(self):
        app = self.make_app()
        app._execute = Mock()
        app._brain_step = Mock()
        secret_request = (
            "guarda mi contraseña es hunter2 en tu memoria")
        app.handle_user_text(secret_request)
        persisted_user_text = app._chat_message.call_args_list[0].args[1]
        self.assertNotIn("hunter2", persisted_user_text)
        self.assertEqual(self.store.items(), [])

    def test_generic_credential_message_is_not_stored_or_sent_to_brain(self):
        app = self.make_app()
        app._brain_step = Mock()
        app.handle_user_text("Mi contraseña es hunter2, ¿me ayudas?")
        app._brain_step.assert_not_called()
        self.assertTrue(app._chat_message.called)
        self.assertTrue(all(
            "hunter2" not in str(call.args)
            for call in app._chat_message.call_args_list))

    def test_tavily_key_in_plain_chat_is_masked_and_never_sent_to_brain(self):
        app = self.make_app()
        app._brain_step = Mock()
        key = "tvly-test-secret-123456"
        app.handle_user_text(f"esta es mi clave {key}")
        app._brain_step.assert_not_called()
        rendered = " ".join(str(call.args) for call in app._chat_message.call_args_list)
        self.assertNotIn(key, rendered)
        self.assertIn("Mensaje omitido", rendered)

    def test_successfully_created_task_is_saved_as_verified_action(self):
        from aura import dates_es, tasks

        app = AuraApp.__new__(AuraApp)
        app.tasks = tasks.TaskStore(self.db)
        app.memory = self.store
        app._pending_dup = None
        app.settings = SimpleNamespace(get=lambda _key, default=None: default)
        app.window = SimpleNamespace(event=Mock())
        app._chat_message = Mock()
        app._acknowledgements = SimpleNamespace(next=lambda: "Listo")

        app._flow_create("plan gimnasio", dates_es.DueDate(None, None, False, ""))

        recorded = self.store.recent_actions()
        self.assertEqual(len(recorded), 1)
        self.assertEqual(recorded[0].action, "task_created")
        self.assertEqual(recorded[0].subject, "plan gimnasio")
        self.assertEqual(app.tasks.list_pending()[0].title, "plan gimnasio")


class MemoryWipeTests(unittest.TestCase):
    """Borrar memoria: dos pasos, y cada alcance dice la verdad."""

    def setUp(self):
        import tempfile
        from pathlib import Path

        from aura import config
        from aura.db import Database

        self.tmp = tempfile.TemporaryDirectory()
        config.set_data_dir_for_tests(Path(self.tmp.name))
        self.db = Database(config.db_path())
        self.store = memory.MemoryStore(self.db)
        self.app = AuraApp.__new__(AuraApp)
        self.app.db = self.db
        self.app.memory = self.store
        self.app.brain = SimpleNamespace(
            recall=None, conversation=SimpleNamespace(clear=Mock()))
        self.app._chat_message = Mock()
        self.app._audit = Mock()
        self.app._start_memory_skill = Mock()
        self.app._fact_turns = 4
        self.app.log = Mock()

    def tearDown(self):
        self.db.close()
        config.set_data_dir_for_tests(None)
        self.tmp.cleanup()

    def test_wipe_asks_before_deleting(self):
        self.app._handle_memory_command(memory.MemoryCommand("wipe", "all"))
        self.app._start_memory_skill.assert_called_once_with(
            "memory_clear", {"scope": "memoria completa"},
            "borrar memoria completa")
        self.db.add_message("user", "hola")
        self.assertEqual(self.db.message_stats()["total"], 1)   # no borro nada

    def test_wipe_all_is_queued_for_skill_confirmation(self):
        self.db.add_message("user", "charla vieja")
        self.store.add_inferred_facts(["Prefiere respuestas cortas"])
        self.app._wipe_memory("all")
        self.assertEqual(self.db.message_stats()["total"], 1)
        self.assertEqual(len(self.store.items(kind="preference")), 1)
        self.app._start_memory_skill.assert_called_once_with(
            "memory_clear", {"scope": "memoria completa"},
            "borrar memoria completa")

    def test_wipe_chat_is_queued_and_does_not_touch_saved_facts(self):
        self.db.add_message("user", "charla vieja")
        item = self.store.add("preference", "prefiero respuestas cortas")
        self.app._wipe_memory("chat")
        self.assertEqual(self.db.message_stats()["total"], 1)
        self.assertEqual(len(self.store.items(kind="preference")), 1)
        self.assertEqual(self.store.items(kind="preference")[0].id, item)
        self.app._start_memory_skill.assert_called_once_with(
            "memory_clear", {"scope": "historial"},
            "borrar historial")

    def test_conversation_search_reports_honestly_when_empty(self):
        self.app._reply_conversation_search("ornitorrinco")
        message = self.app._chat_message.call_args[0][1]
        self.assertIn("No encontré nada", message)

    def test_conversation_search_finds_old_turns(self):
        from aura.recall import ConversationRecall

        self.db.add_message("user", "la reunion con Ana es el martes")
        self.db.add_message("aura", "Confirmé que la reunión con Ana es el martes.")
        self.app.brain.recall = ConversationRecall(self.db)
        self.app._reply_conversation_search("cuando es la reunion con ana")
        message = self.app._chat_message.call_args[0][1]
        self.assertIn("Ana", message)
        self.assertIn("De nuestras conversaciones", message)
        self.assertIn("Confirmé", message)


class SkillConfirmInputTests(unittest.TestCase):
    def test_voice_never_confirms_or_clears_a_pending_skill(self):
        app = AuraApp.__new__(AuraApp)
        app._pending_skill_confirm = (
            "memory_forget", time.monotonic() + 45,
            3, "CONFIRMO OLVIDAR RECUERDO 12", True)
        app._chat_message = Mock()
        with patch("aura.app.threading.Thread") as thread:
            consumed = app._handle_pending_skill_input(
                "CONFIRMO OLVIDAR RECUERDO 12", voice=True)
        self.assertTrue(consumed)
        self.assertIsNotNone(app._pending_skill_confirm)
        thread.assert_not_called()
        self.assertIn("por escrito",
                      app._chat_message.call_args.args[1])

    def test_written_risk_three_phrase_is_dispatched_to_executor(self):
        app = AuraApp.__new__(AuraApp)
        app._pending_skill_confirm = (
            "memory_forget", time.monotonic() + 45,
            3, "CONFIRMO OLVIDAR RECUERDO 12", True)
        app._chat_message = Mock()
        with patch("aura.app.threading.Thread") as thread:
            consumed = app._handle_pending_skill_input(
                "CONFIRMO OLVIDAR RECUERDO 12", voice=False)
        self.assertTrue(consumed)
        self.assertIsNone(app._pending_skill_confirm)
        thread.assert_called_once()
        self.assertEqual(
            thread.call_args.kwargs["args"],
            ("CONFIRMO OLVIDAR RECUERDO 12", "memory_forget"))


class FactLearningTriggerTests(unittest.TestCase):
    """El aprendizaje automatico corre cada N turnos, nunca de mas."""

    class NoThread:
        def __init__(self, target=None, name=None, daemon=None):
            self.target = target

        def start(self):
            FactLearningTriggerTests.started += 1

    started = 0

    def _app(self, config_dict, has_brain=True):
        app = AuraApp.__new__(AuraApp)
        app.settings = SimpleNamespace(
            get=lambda key, default=None: config_dict
            if key == "memory" else default)
        app.brain = SimpleNamespace(
            llm=SimpleNamespace(has_brain=lambda: has_brain))
        app._facts_running = False
        app._fact_turns = 0
        app.log = Mock()
        return app

    def setUp(self):
        FactLearningTriggerTests.started = 0

    def test_learns_every_batch_of_turns(self):
        app = self._app({"auto_facts": True, "fact_batch": 2})
        with patch("aura.app.threading.Thread", self.NoThread):
            app._maybe_learn_facts()
            self.assertEqual(self.started, 0)
            app._maybe_learn_facts()
        self.assertEqual(self.started, 1)
        self.assertEqual(app._fact_turns, 0)

    def test_disabled_in_settings_never_learns(self):
        app = self._app({"auto_facts": False, "fact_batch": 2})
        with patch("aura.app.threading.Thread", self.NoThread):
            for _ in range(5):
                app._maybe_learn_facts()
        self.assertEqual(self.started, 0)

    def test_without_brain_never_learns(self):
        app = self._app({"auto_facts": True, "fact_batch": 2},
                        has_brain=False)
        with patch("aura.app.threading.Thread", self.NoThread):
            for _ in range(5):
                app._maybe_learn_facts()
        self.assertEqual(self.started, 0)


if __name__ == "__main__":
    unittest.main()
