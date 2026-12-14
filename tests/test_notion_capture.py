"""Captura rapida en Notion: token, pagina de notas y creacion de la nota.

Sin red ni Qt: se prueban los flujos de la app con dobles, y el request real
del adaptador vive en test_integrations.py.
"""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from aura.app import AuraApp
from aura.integrations import (
    IntegrationError,
    NotionNoteCategory,
    NotionNotesDatabase,
)


class FakeSettings:
    def __init__(self, initial=None):
        self._data = dict(initial or {})

    def get(self, key, default=None):
        return self._data.get(key, default)

    def set(self, key, value):
        self._data[key] = value


def make_app(integrations=None):
    app = AuraApp.__new__(AuraApp)
    app._chat_message = Mock()
    app._audit = Mock()
    app.db = Mock()
    app.log = Mock()
    app.tray = SimpleNamespace(notify=Mock())
    app.secrets = Mock()
    app.secrets.get_integration_secret.return_value = "ntn_test_token_123456"
    app.settings = FakeSettings({
        "integrations": dict(integrations or {"notion": True}),
    })
    app.window = SimpleNamespace(server=Mock(), event=Mock())
    app._pending_integration_pick = None
    app._pending_notion_note = None
    app._pending_notion_note_target = None
    app._awaiting_notion_page = False
    return app


def messages(app):
    return [call.args[1] for call in app._chat_message.call_args_list]


class NotionTokenTests(unittest.TestCase):
    @patch("aura.integrations.list_notion_data_sources", return_value=[])
    @patch("aura.integrations.search_notion_pages",
           return_value=[{"id": "p" * 32, "name": "Notas", "url": ""}])
    def test_valid_token_is_stored_and_notes_page_autoselected(self, _pages,
                                                              _sources):
        app = make_app({"notion": False})
        self.assertTrue(app._connect_notion_token(
            "ntn_valid_token_123456789"))
        app.secrets.set_integration_oauth_tokens.assert_called_once_with(
            "notion", "ntn_valid_token_123456789", "", None)
        cfg = app.settings.get("integrations")
        self.assertTrue(cfg["notion"])
        self.assertEqual(cfg["notion_notes_page_id"], "p" * 32)
        text = " ".join(messages(app))
        self.assertIn("conectado", text)
        self.assertIn("Notas", text)
        self.assertNotIn("ntn_valid_token", text)   # jamas se repite el token

    @patch("aura.integrations.list_notion_data_sources",
           side_effect=IntegrationError("Notion: credencial invalida."))
    @patch("aura.integrations.search_notion_pages",
           side_effect=IntegrationError("Notion: credencial invalida."))
    def test_invalid_token_is_not_saved(self, _pages, _sources):
        app = make_app({"notion": False})
        self.assertFalse(app._connect_notion_token(
            "ntn_bad_token_1234567890"))
        app.secrets.set_integration_oauth_tokens.assert_not_called()
        self.assertFalse(app.settings.get("integrations").get("notion"))
        self.assertIn("rechaz", " ".join(messages(app)))

    def test_token_command_never_blocks_and_never_echoes(self):
        app = make_app({"notion": False})
        with patch("aura.app.threading.Thread") as thread:
            handled = app._integration_account_command(
                "notion token ntn_secreto_que_no_debe_salir_123")
        self.assertTrue(handled)
        thread.assert_called_once()
        self.assertNotIn("ntn_secreto", " ".join(messages(app)))


class NotionNoteFlowTests(unittest.TestCase):
    def test_not_connected_note_is_not_claimed_or_left_as_pending(self):
        app = make_app({"notion": False})
        app._flow_notion_note("idea para el libro universal",
                              target="libro universal")
        text = " ".join(messages(app))
        self.assertIn("Notion todavía no está conectado", text)
        self.assertIn("No guardé nada", text)
        self.assertNotIn("no te entiendo", text.lower())
        self.assertIsNone(app._pending_notion_note_target)

    @patch("aura.integrations.search_notion_pages", return_value=[
        {"id": "u" * 32, "name": "Libro Universal", "url": ""}])
    def test_note_targeted_at_named_page_is_resolved(self, _pages):
        app = make_app({"notion": True})
        app._notion_token = Mock(return_value="token")
        app._create_notion_note_async = Mock()
        app._flow_notion_note("idea para Aura", target="libro universal")
        app._create_notion_note_async.assert_called_once_with(
            "u" * 32, "idea para Aura")
        self.assertEqual(
            app.settings.get("integrations")["notion_notes_page_id"],
            "u" * 32)

    def test_note_targeted_at_page_url_does_not_search_by_url_as_a_name(self):
        app = make_app({"notion": True})
        app._notion_token = Mock(return_value="token")
        app._create_notion_note_async = Mock()
        page = "7ad23fd25aa483d99f6881c7a6bd8bf9"
        url = f"https://app.notion.com/p/Notes-{page}?source=copy_link"
        with patch("aura.integrations.search_notion_pages") as search:
            app._flow_notion_note_to_page("token", url, "contenido")

        search.assert_not_called()
        app._create_notion_note_async.assert_called_once_with(
            "7ad23fd2-5aa4-83d9-9f68-81c7a6bd8bf9", "contenido")

    @patch("aura.integrations.search_notion_pages", return_value=[
        {"id": "u" * 32, "name": "Libro Universal", "url": ""}])
    def test_missing_note_content_keeps_page_target_for_followup(self, _pages):
        app = make_app({"notion": True})
        app._notion_token = Mock(return_value="token")
        app._create_notion_note_async = Mock()
        app._flow_notion_note("", target="libro universal")
        self.assertEqual(app._pending_notion_note_target, "libro universal")
        self.assertTrue(app._handle_notion_note_content("idea para Aura"))
        app._create_notion_note_async.assert_called_once_with(
            "u" * 32, "idea para Aura")
        self.assertIsNone(app._pending_notion_note_target)

    def test_configured_page_starts_note_in_background(self):
        app = make_app({"notion": True, "notion_notes_page_id": "p" * 32})
        app._create_notion_note_async = Mock()
        app._flow_notion_note("idea para Vyncs")
        app._create_notion_note_async.assert_called_once_with(
            "p" * 32, "idea para Vyncs")

    def test_without_page_asks_and_keeps_the_note(self):
        app = make_app({"notion": True})
        with patch("aura.integrations.search_notion_pages", return_value=[]):
            app._flow_notion_note("comprar café")
        self.assertEqual(app._pending_notion_note, "comprar café")
        self.assertTrue(app._awaiting_notion_page)
        self.assertIn("enlace", " ".join(messages(app)).lower())

    @patch("aura.integrations.search_notion_pages")
    def test_multiple_pages_are_chosen_by_number(self, pages):
        pages.return_value = [
            {"id": "a" * 32, "name": "Personal", "url": ""},
            {"id": "b" * 32, "name": "Trabajo", "url": ""},
        ]
        app = make_app({"notion": True})
        app._create_notion_note_async = Mock()
        app._flow_notion_note("idea del logo")
        pending = app._pending_integration_pick
        self.assertIsNotNone(pending)
        self.assertEqual(pending["key"], "notion_notes_page_id")
        app._handle_integration_pick("2")
        self.assertEqual(
            app.settings.get("integrations")["notion_notes_page_id"], "b" * 32)
        app._create_notion_note_async.assert_called_once_with(
            "b" * 32, "idea del logo")
        self.assertIsNone(app._pending_notion_note)

    def test_pasted_link_completes_the_note_waiting(self):
        app = make_app({"notion": True})
        app._pending_notion_note = "nota pendiente"
        app._awaiting_notion_page = True
        app._create_notion_note_async = Mock()
        page = "1234567890abcdef1234567890abcdef"
        handled = app._handle_notion_page_answer(
            "https://www.notion.so/Mis-notas-" + page)
        self.assertTrue(handled)
        self.assertFalse(app._awaiting_notion_page)
        self.assertEqual(
            app.settings.get("integrations")["notion_notes_page_id"],
            "12345678-90ab-cdef-1234-567890abcdef")
        app._create_notion_note_async.assert_called_once()

    def test_plain_text_while_waiting_falls_through(self):
        app = make_app({"notion": True})
        app._awaiting_notion_page = True
        app._pending_notion_note = "nota"
        self.assertFalse(app._handle_notion_page_answer("hola aura"))
        self.assertFalse(app._awaiting_notion_page)

    def test_creation_reports_verified_page_and_url(self):
        app = make_app({"notion": True,
                        "notion_notes_page_id": "p" * 32})
        category = NotionNoteCategory("ideas-id", "Ideas")
        database = NotionNotesDatabase(
            "notes-source", "Nombre", "Categoría", "relation", (category,))
        app._polish_notion_note = Mock(
            return_value="Idea profesional\n\n## Objetivo\n\n- Próximo paso")
        app._classify_notion_note = Mock(return_value=category)
        adapter = Mock()
        adapter.find_notes_database.return_value = database
        adapter.create_database_note.return_value = {
            "id": "q" * 32, "url": "https://notion.example/nota"}
        with patch("aura.integrations.NotionAdapter", return_value=adapter):
            app._create_notion_note("p" * 32, "Idea\n\nDetalle")
        app._polish_notion_note.assert_called_once_with("Idea\n\nDetalle")
        app._classify_notion_note.assert_called_once_with(
            "Idea\n\nDetalle", database.categories)
        adapter.create_database_note.assert_called_once_with(
            database, "Idea profesional\n\n## Objetivo\n\n- Próximo paso",
            category)
        text = " ".join(messages(app))
        self.assertIn("Nota redactada y guardada en Notion", text)
        self.assertIn("Ideas", text)
        self.assertIn("https://notion.example/nota", text)
        app.db.audit.assert_called()

    def test_uncategorized_notes_database_creates_database_entry(self):
        app = make_app({"notion": True,
                        "notion_notes_page_id": "p" * 32})
        app._polish_notion_note = Mock(return_value="Idea profesional")
        app._classify_notion_note = Mock()
        database = NotionNotesDatabase("notes-source", "Nombre")
        adapter = Mock()
        adapter.find_notes_database.return_value = database
        adapter.create_database_note.return_value = {
            "id": "q" * 32, "url": "https://notion.example/nota"}
        with patch("aura.integrations.NotionAdapter", return_value=adapter):
            app._create_notion_note("p" * 32, "Idea original")

        adapter.create_database_note.assert_called_once_with(
            database, "Idea profesional", None)
        adapter.create_note.assert_not_called()
        app._classify_notion_note.assert_not_called()
        text = " ".join(messages(app))
        self.assertIn("Nota redactada y guardada en Notion", text)
        self.assertIn("en la base de notas", text)
        self.assertIn("https://notion.example/nota", text)
        self.assertNotIn("en «", text)

    def test_missing_notes_database_does_not_create_a_child_page(self):
        app = make_app({"notion": True,
                        "notion_notes_page_id": "p" * 32})
        adapter = Mock()
        adapter.find_notes_database.side_effect = IntegrationError(
            "Notion: no encontre una base de notas.")
        with patch("aura.integrations.NotionAdapter", return_value=adapter):
            app._create_notion_note("p" * 32, "Idea")

        adapter.create_note.assert_not_called()
        text = " ".join(messages(app))
        self.assertIn("No pude crear la nota", text)
        self.assertNotIn("guardada en Notion", text)

    def test_database_lookup_errors_do_not_fall_back_to_page_creation(self):
        app = make_app({"notion": True,
                        "notion_notes_page_id": "p" * 32})
        adapter = Mock()
        adapter.find_notes_database.side_effect = IntegrationError(
            "Notion: sin permisos.")
        with patch("aura.integrations.NotionAdapter", return_value=adapter):
            app._create_notion_note("p" * 32, "Idea")

        adapter.create_note.assert_not_called()
        text = " ".join(messages(app))
        self.assertIn("No pude crear la nota", text)
        self.assertNotIn("guardada en Notion", text)

    def test_note_category_is_selected_from_available_notion_categories(self):
        app = make_app({"notion": True})
        llm = Mock()
        llm.has_brain.return_value = True
        llm.chat.return_value = ("Ideas", {})
        app.brain = SimpleNamespace(llm=llm)
        categories = (
            NotionNoteCategory("ideas-id", "Ideas"),
            NotionNoteCategory("work-id", "Trabajo"),
        )

        selected = app._classify_notion_note(
            "Tengo una idea para automatizar las tareas.", categories)

        self.assertEqual(selected, categories[0])
        messages_arg = llm.chat.call_args.args[0]
        self.assertIn('"Ideas"', messages_arg[0]["content"])
        self.assertIn("automatizar las tareas", messages_arg[1]["content"])

    def test_polishing_uses_model_with_fidelity_and_structure_constraints(self):
        app = make_app({"notion": True})
        llm = Mock()
        llm.has_brain.return_value = True
        llm.chat.return_value = (
            "Plan de lanzamiento\n\n## Objetivo\n\nValidar la propuesta.", {})
        app.brain = SimpleNamespace(llm=llm)
        original = "lanzamiento en mayo, 3 etapas; falta definir presupuesto"

        polished = app._polish_notion_note(original)

        self.assertIn("## Objetivo", polished)
        llm.chat.assert_called_once()
        messages_arg = llm.chat.call_args.args[0]
        self.assertIn("No inventes datos", messages_arg[0]["content"])
        self.assertIn(original, messages_arg[1]["content"])

    def test_creation_failure_is_honest_and_does_not_claim_saved(self):
        app = make_app({"notion": True,
                        "notion_notes_page_id": "p" * 32})
        app._polish_notion_note = Mock(return_value="Idea")
        category = NotionNoteCategory("ideas-id", "Ideas")
        database = NotionNotesDatabase(
            "notes-source", "Nombre", "Categoría", "relation", (category,))
        app._classify_notion_note = Mock(return_value=category)
        adapter = Mock()
        adapter.find_notes_database.return_value = database
        adapter.create_database_note.side_effect = IntegrationError(
            "Notion: sin permisos.")
        with patch("aura.integrations.NotionAdapter", return_value=adapter):
            app._create_notion_note("p" * 32, "Idea")
        text = " ".join(messages(app))
        self.assertIn("No pude crear la nota", text)
        self.assertNotIn("Anotado en Notion", text)

    def test_note_is_not_saved_unpolished_when_llm_is_unavailable(self):
        app = make_app({"notion": True,
                        "notion_notes_page_id": "p" * 32})
        app.brain = SimpleNamespace(llm=SimpleNamespace(
            has_brain=Mock(return_value=False)))
        category = NotionNoteCategory("ideas-id", "Ideas")
        adapter = Mock()
        adapter.find_notes_database.return_value = NotionNotesDatabase(
            "notes-source", "Nombre", "Categoría", "relation", (category,))
        with patch("aura.integrations.NotionAdapter", return_value=adapter):
            app._create_notion_note("p" * 32, "idea")
        adapter.create_database_note.assert_not_called()
        text = " ".join(messages(app))
        self.assertIn("Necesito el cerebro de Aura conectado", text)
        self.assertNotIn("Anotado en Notion", text)

    def test_page_command_by_name_sets_destination(self):
        app = make_app({"notion": True})
        with patch("aura.integrations.search_notion_pages",
                   return_value=[{"id": "c" * 32, "name": "Mi diario",
                                  "url": ""}]):
            app._flow_notion_page("diario")
        self.assertEqual(
            app.settings.get("integrations")["notion_notes_page_id"], "c" * 32)


if __name__ == "__main__":
    unittest.main()
