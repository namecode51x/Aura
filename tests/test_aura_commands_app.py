"""Comandos de Aura en la app (sin Qt, sin red, índice en carpeta temporal)."""

from __future__ import annotations

import json
import logging
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from aura import commands, knowledge, skill_registry
from aura.app import AuraApp


class FakeSettings:
    def __init__(self, data=None):
        self.data = dict(data or {})
        self.saved = []

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value):
        self.data[key] = value
        self.saved.append((key, value))


class FakeDB:
    def __init__(self):
        self.audits = []

    def audit(self, event, detail):
        self.audits.append((event, detail))


def make_app(tmp: Path) -> AuraApp:
    app = AuraApp.__new__(AuraApp)
    app.settings = FakeSettings({"persona_prompt": "base"})
    app.db = FakeDB()
    app.log = logging.getLogger("test.aura_commands")
    app._pending_aura_confirm = None
    app._pending_skill_confirm = None
    app.brain = SimpleNamespace(llm=None)
    app.events = None
    app.tasks = None
    app.secrets = None
    app.integration_sync = None
    app._pron_store = SimpleNamespace(map=lambda: {})
    app.skill_executor = skill_registry.SkillExecutor(
        skill_registry.SkillRegistry(), audit=app._audit)
    app._knowledge_index_obj = knowledge.KnowledgeIndex(tmp / "knowledge.db")
    app._audit = lambda event, detail: app.db.audit(event, detail)
    app._bar_thinking = lambda flag: None
    app._messages = []
    app._chat_message = lambda role, text, **kw: app._messages.append(
        (role, text, kw))
    return app


class AuraCommandTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.app = make_app(Path(self._tmp.name))

    def tearDown(self):
        try:
            self.app._knowledge_index_obj.close()
        except Exception:
            pass
        self._tmp.cleanup()

    def test_skills_listing_uses_the_aura_registry(self):
        text, spoken = self.app._run_aura_command(
            commands.AuraCommand(commands.SKILLS), False)
        self.assertIn("skills disponibles", text)
        self.assertIn("email_draft", text)
        self.assertIn("deep_research", text)
        self.assertTrue(spoken)

    def test_folders_empty_is_honest(self):
        text, _spoken = self.app._run_aura_command(
            commands.AuraCommand(commands.KNOWLEDGE_FOLDERS), False)
        self.assertIn("Todavía no aprobaste", text)

    def test_add_folder_by_voice_is_refused(self):
        command = commands.parse(r"indexa la carpeta C:\Notas")
        text, _spoken = self.app._run_aura_command(command, True)
        self.assertIn("no se aprueba por voz", text)
        self.assertIsNone(self.app._pending_aura_confirm)

    def test_add_folder_asks_for_typed_phrase(self):
        command = commands.parse(r"indexa la carpeta C:\Notas")
        text, _spoken = self.app._run_aura_command(command, False)
        self.assertIn("CONFIRMO INDEXAR C:\\Notas", text)
        pending = self.app._pending_aura_confirm
        self.assertIsNotNone(pending)
        self.assertEqual(pending[1], r"CONFIRMO INDEXAR C:\Notas")

    def test_confirmed_add_really_indexes(self):
        folder = Path(self._tmp.name) / "docs"
        folder.mkdir()
        (folder / "nota.md").write_text("presupuesto 2026", encoding="utf-8")
        command = commands.AuraCommand(commands.KNOWLEDGE_ADD, str(folder))
        text, _spoken = self.app._run_aura_risky(command)
        self.assertTrue(self.app._knowledge_index_obj.folders())
        hits = self.app._knowledge_index_obj.search("presupuesto")
        self.assertTrue(hits)
        self.assertIn("Carpeta aprobada", text)

    def test_search_reports_evidence(self):
        folder = Path(self._tmp.name) / "docs"
        folder.mkdir()
        (folder / "acta.md").write_text("reunión de presupuesto", encoding="utf-8")
        self.app._knowledge_index_obj.add_folder(str(folder))
        self.app._knowledge_index_obj.reindex()
        text, _spoken = self.app._run_aura_command(
            commands.AuraCommand(commands.KNOWLEDGE_SEARCH, "presupuesto"), False)
        self.assertIn("acta.md", text)

    def test_clear_index_requires_typed_confirmation(self):
        command = commands.parse("borra el índice")
        text, _spoken = self.app._run_aura_command(command, False)
        self.assertIn("CONFIRMO BORRAR EL INDICE", text)
        self.assertIsNotNone(self.app._pending_aura_confirm)

    def test_jarvis_mode_toggles_and_persists(self):
        on_text, _s = self.app._run_aura_command(
            commands.AuraCommand(commands.JARVIS_MODE_ON), False)
        self.assertTrue(self.app.settings.get("jarvis_mode"))
        self.assertIn("señor", on_text)
        self.app._run_aura_command(
            commands.AuraCommand(commands.JARVIS_MODE_OFF), False)
        self.assertFalse(self.app.settings.get("jarvis_mode"))


class NativeSkillCommandTests(unittest.TestCase):
    """«usa la skill», «investiga a fondo» y «agente» usan el executor de Aura."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.app = make_app(Path(self._tmp.name))

    def tearDown(self):
        try:
            self.app._knowledge_index_obj.close()
        except Exception:
            pass
        self._tmp.cleanup()

    def test_skill_run_requires_json_arguments(self):
        command = commands.AuraCommand(commands.SKILL_RUN, "web_summarize",
                                       payload="no-es-json")
        text, _spoken = self.app._run_aura_command(command, False)
        self.assertIn("JSON", text)

    def test_unknown_skill_is_honest(self):
        text, _spoken = self.app._run_skill("no_existe", {})
        self.assertIn("No existe la skill", text)

    def test_knowledge_search_runs_through_the_executor(self):
        folder = Path(self._tmp.name) / "docs"
        folder.mkdir()
        (folder / "acta.md").write_text("presupuesto 2026", encoding="utf-8")
        self.app._knowledge_index_obj.add_folder(str(folder))
        self.app._knowledge_index_obj.reindex()
        command = commands.parse(
            'usa la skill knowledge_search con {"query": "presupuesto"}')
        self.assertEqual(command.kind, commands.SKILL_RUN)
        text, _spoken = self.app._run_aura_command(command, False)
        self.assertIn("acta.md", text)

    def test_write_skill_needs_typed_confirmation_then_runs(self):
        folder = Path(self._tmp.name) / "nueva"
        folder.mkdir()
        command = commands.AuraCommand(
            commands.SKILL_RUN, "knowledge_add_folder",
            payload=json.dumps({"path": str(folder)}))
        text, _spoken = self.app._run_aura_command(command, False)
        self.assertIn("Escribe «sí»", text)
        self.assertIsNotNone(self.app._pending_skill_confirm)
        self.assertFalse(self.app._knowledge_index_obj.folders())
        self.app._resolve_skill_confirm("sí")
        self.assertTrue(self.app._knowledge_index_obj.folders())

    def test_unknown_skill_json_shape_is_rejected(self):
        command = commands.AuraCommand(commands.SKILL_RUN, "knowledge_search",
                                       payload='["no", "objeto"]')
        text, _spoken = self.app._run_aura_command(command, False)
        self.assertIn("objeto JSON", text)


class SkillConfirmationVoiceTests(unittest.TestCase):
    """La voz nunca confirma una skill que escribe."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.app = make_app(Path(self._tmp.name))
        self.app.narrator = None
        self.app.tts = None
        self.app.window = None
        self.app._typing_until = 0.0
        self.app.SETTINGS_COMMANDS = frozenset()
        self.app.brain = SimpleNamespace(
            llm=None,
            secret_command=lambda *a: SimpleNamespace(
                handled=False, thread_needed=False, message=""),
            remember=lambda *a: None)
        self.app._pending_skill_confirm = ("knowledge_add_folder", 9e9)

    def tearDown(self):
        try:
            self.app._knowledge_index_obj.close()
        except Exception:
            pass
        self._tmp.cleanup()

    def test_voice_cannot_confirm_a_skill(self):
        self.app.handle_user_text("sí", voice=True)
        self.assertIn("confirmación escrita", self.app._messages[-1][1])
        self.assertIsNotNone(self.app._pending_skill_confirm)


class PendingConfirmationTests(unittest.TestCase):
    """handle_user_text: la voz nunca cierra una confirmación escrita."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.app = make_app(Path(self._tmp.name))
        from types import SimpleNamespace

        self.app.brain = type("B", (), {
            "secret_command": lambda *a: SimpleNamespace(
                handled=False, thread_needed=False, message=""),
            "remember": lambda *a: None})()
        self.app.narrator = None
        self.app.tts = None
        self.app.window = None
        self.app._typing_until = 0.0
        self.app.SETTINGS_COMMANDS = frozenset()
        self.app._pending_spotify = []
        self.app._pending_dup = None
        self.app._pending_power = None
        self.app._awaiting_notion_page = False
        self.app._pending_integration_pick = None
        self.app.proactive = None
        self.app.updater = type("U", (), {"command": lambda *a: type(
            "R", (), {"handled": True, "thread_needed": False})()})()
        self.app._finish_update_step = lambda *a: None
        self.app._pending_aura_confirm = (
            commands.AuraCommand(commands.KNOWLEDGE_CLEAR),
            "CONFIRMO BORRAR EL INDICE", 9e9)

    def tearDown(self):
        try:
            self.app._knowledge_index_obj.close()
        except Exception:
            pass
        self._tmp.cleanup()

    def test_voice_cannot_confirm(self):
        self.app.handle_user_text("CONFIRMO BORRAR EL INDICE", voice=True)
        self.assertIn("confirmación escrita", self.app._messages[-1][1])
        self.assertIsNotNone(self.app._pending_aura_confirm)

    def test_other_command_cancels_pending(self):
        # Cualquier otra cosa cancela la confirmación: no queda abierta.
        self.app.handle_user_text("qué carpetas tengo", voice=False)
        self.assertIsNone(self.app._pending_aura_confirm)
        self.assertEqual(self.app._messages[0][0], "user")


if __name__ == "__main__":
    unittest.main()
