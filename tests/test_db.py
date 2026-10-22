import tempfile
import unittest
from pathlib import Path

from aura import config
from aura.db import Database


class DbTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        config.set_data_dir_for_tests(Path(self.tmp.name))
        self.db = Database(config.db_path())

    def tearDown(self):
        self.db.close()
        config.set_data_dir_for_tests(None)
        self.tmp.cleanup()

    def test_message_roundtrip(self):
        self.db.add_message("user", "hola")
        self.db.add_message("aura", "Aqui Aura")
        rows = self.db.recent_messages()
        self.assertEqual([r["role"] for r in rows], ["user", "aura"])

    def test_audit_persists(self):
        self.db.audit("app_tile", "detail=hello")
        row = self.db._conn.execute(
            "SELECT event FROM audit_log").fetchone()
        self.assertEqual(row["event"], "app_tile")

    def test_schema_tables_exist(self):
        names = {r[0] for r in self.db._conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertLessEqual({"messages", "audit_log", "preferences",
                              "task_mapping", "sync_state",
                              "memory_actions"}, names)


if __name__ == "__main__":
    unittest.main()
