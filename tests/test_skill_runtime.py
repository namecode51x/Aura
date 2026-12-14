import unittest
from unittest.mock import Mock, patch

from aura.integrations import NotionNotesDatabase
from aura.skill_runtime import Runtime


class FakeSettings:
    def get(self, key, default=None):
        if key == "integrations":
            return {"notion": True, "notion_notes_page_id": "p" * 32}
        return default


class RuntimeNotionNoteTests(unittest.TestCase):
    def test_uncategorized_collection_receives_database_entry(self):
        db = Mock()
        secrets = Mock()
        secrets.get_integration_secret.return_value = "token"
        sync = Mock()
        sync.configured_adapters.return_value = [("notion", object())]
        adapter = Mock()
        database = NotionNotesDatabase("notes-source", "Nombre")
        adapter.find_notes_database.return_value = database
        adapter.create_database_note.return_value = {
            "id": "q" * 32, "url": "https://notion.example/nota"}
        runtime = Runtime(
            db=db, settings=FakeSettings(), secrets=secrets, sync=sync)

        with patch("aura.integrations.NotionAdapter", return_value=adapter):
            report = runtime.save_note("Idea para Aura")

        adapter.create_database_note.assert_called_once_with(
            database, "Idea para Aura", None)
        adapter.create_note.assert_not_called()
        self.assertEqual(report.notion_id, "q" * 32)
        self.assertEqual(report.notion_url, "https://notion.example/nota")
        self.assertFalse(report.error)


if __name__ == "__main__":
    unittest.main()
