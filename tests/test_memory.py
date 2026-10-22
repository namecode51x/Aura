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


if __name__ == "__main__":
    unittest.main()
