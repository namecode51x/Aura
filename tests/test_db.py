import sqlite3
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

    def test_message_context_returns_adjacent_user_and_aura_turns(self):
        self.db.add_message("user", "qué pasó con el proyecto Vyncs")
        self.db.add_message("system", "evento interno")
        self.db.add_message("aura", "Hablamos del proyecto Vyncs.")
        rows = self.db.message_context(1)
        self.assertEqual([row["role"] for row in rows], ["user", "aura"])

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

    def test_existing_autonomous_jobs_get_routine_name_column(self):
        legacy_path = Path(self.tmp.name) / "legacy.db"
        connection = sqlite3.connect(legacy_path)
        connection.execute(
            "CREATE TABLE autonomous_jobs ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, skill_id TEXT NOT NULL, "
            "arguments_json TEXT NOT NULL, action_summary TEXT NOT NULL, "
            "risk_level INTEGER NOT NULL, priority INTEGER NOT NULL DEFAULT 0, "
            "status TEXT NOT NULL, budget_json TEXT NOT NULL, "
            "repeat_seconds INTEGER, next_run_at REAL NOT NULL, "
            "attempts INTEGER NOT NULL DEFAULT 0, "
            "run_count INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL, "
            "updated_at REAL NOT NULL, started_at REAL, completed_at REAL, "
            "last_error TEXT NOT NULL DEFAULT '', "
            "result_summary TEXT NOT NULL DEFAULT '')")
        connection.commit()
        connection.close()

        legacy_db = Database(legacy_path)
        try:
            columns = {row[1] for row in legacy_db._conn.execute(
                "PRAGMA table_info(autonomous_jobs)")}
            self.assertIn("routine_name", columns)
            index = legacy_db.query_one(
                "SELECT name FROM sqlite_master WHERE type='index' "
                "AND name='idx_autonomous_jobs_routine'")
            self.assertIsNotNone(index)
        finally:
            legacy_db.close()

    # -- memoria permanente (FTS5) -------------------------------------------
    def test_messages_are_indexed_and_searchable(self):
        self.db.add_message("user", "mañana tengo reunión con Ana")
        rows = self.db.search_messages(["reunion"])
        self.assertEqual(len(rows), 1)
        self.assertIn("Ana", rows[0]["text"])

    def test_search_only_returns_user_and_aura_turns(self):
        self.db.add_message("system", "aviso del sistema sobre reunion")
        self.assertEqual(self.db.search_messages(["reunion"]), [])

    def test_exclude_recent_skips_newest_turns(self):
        self.db.add_message("user", "reunion vieja")
        for index in range(3):
            self.db.add_message("user", f"reunion nueva {index}")
        rows = self.db.search_messages(["reunion"], exclude_recent=3)
        self.assertEqual([row["text"] for row in rows], ["reunion vieja"])

    def test_existing_messages_are_backfilled_into_the_index(self):
        # Simula una base anterior al indice: se inserta sin pasar por
        # add_message y al reabrir debe quedar indexado.
        self.db._conn.execute(
            "INSERT INTO messages (ts, role, text) VALUES (?, 'user', ?)",
            (1.0, "charla vieja sobre el proyecto Vyncs"))
        self.db._conn.commit()
        self.db.close()
        self.db = Database(config.db_path())
        rows = self.db.search_messages(["vyncs"])
        self.assertEqual(len(rows), 1)

    def test_search_falls_back_without_fts5(self):
        # SQLite sin FTS5: LIKE honesto en vez de romper la memoria.
        self.db.add_message("user", "reunion con Ana")
        self.db._fts_enabled = False
        rows = self.db.search_messages(["reunion"])
        self.assertEqual(len(rows), 1)

    def test_message_stats(self):
        self.assertEqual(self.db.message_stats()["total"], 0)
        self.db.add_message("user", "hola")
        self.db.add_message("aura", "hey")
        stats = self.db.message_stats()
        self.assertEqual(stats["total"], 2)
        self.assertIsNotNone(stats["first_ts"])

    def test_wipe_messages_clears_table_and_index(self):
        self.db.add_message("user", "reunion importante")
        self.db.add_message("aura", "anotado")
        self.assertEqual(self.db.wipe_messages(), 2)
        self.assertEqual(self.db.message_stats()["total"], 0)
        self.assertEqual(self.db.search_messages(["reunion"]), [])


if __name__ == "__main__":
    unittest.main()
