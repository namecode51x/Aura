import unittest
import tempfile
import time
from datetime import datetime, timedelta, timezone as dt_timezone
from pathlib import Path

from aura import config
from aura.db import Database
from aura.tasks import AmbiguousMatch, TaskStore, norm


class TaskStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        config.set_data_dir_for_tests(Path(self.tmp.name))
        self.db = Database(config.db_path())
        self.store = TaskStore(self.db)
        Z = dt_timezone(timedelta(hours=-4))
        self._z = Z

    def tearDown(self):
        self.db.close()
        config.set_data_dir_for_tests(None)
        self.tmp.cleanup()

    def _create(self, title, due=None):
        display = ""
        if due:
            display = "sáb 17 oct a las 2:00 PM"
        from aura.dates_es import DueDate

        isodt = None
        has_time = False
        if due:
            local = due
            isodt = local.astimezone(dt_timezone.utc).isoformat()
            has_time = True
        return self.store.create_raw(title, due_utc=isodt, has_time=has_time,
                                     due_display=display, project="dev")

    def test_create_and_read_back(self):
        Z = self._z
        task = self._create("Probarwis integración", datetime(
            2026, 10, 18, 14, 0, tzinfo=Z))
        pending = self.store.list_pending()
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0].id, task.id)
        self.assertEqual(pending[0].title, "Probarwis integración")
        self.assertTrue(pending[0].has_time)

    def test_priority_is_exposed_for_local_planning(self):
        created = self.store.create_raw("Informe urgente", priority=3)
        loaded = self.store.list_pending()[0]

        self.assertEqual(created.priority, 3)
        self.assertEqual(loaded.priority, 3)

    def test_similar_deduplicated(self):
        self._create("Probar la integración de Vyncs")
        dup = self.store.similar(norm("Probar la integracion de Vyncs?"))
        self.assertIsNotNone(dup)
        second = self.store.similar(norm("Comprar pan"))
        self.assertIsNone(second)

    def test_unique_match_substring(self):
        task = self._create("Python práctica diaria")
        self.assertEqual(self.store.unique_match("python practica").id, task.id)
        self.assertIsNone(self.store.unique_match("no existe nada"))

    def test_ambiguous_match_raises(self):
        self._create("llamar ana")
        self._create("llamar a ana clan")
        with self.assertRaises(AmbiguousMatch):
            _ = self.store.unique_match("llamar ana")

    def test_complete_and_reschedule_verified(self):
        Z = self._z
        task = self._create("Ejercicio", datetime(2026, 10, 20, 7, 0, tzinfo=Z))
        self.store.reschedule(task.id, None, False, "sábado")
        done = self.store.complete(task.id)
        self.assertEqual(done.status, "completed")
        self.assertIsNotNone(done.completed_at)
        self.assertEqual([t.id for t in self.store.list_pending()], [])

    def test_complete_with_reschedule_updates_fields(self):
        Z = self._z
        task = self._create("Vet", datetime(2026, 10, 21, 8, 0, tzinfo=Z))
        moved = self.store.reschedule(task.id, datetime(
            2026, 10, 25, 9, 0, tzinfo=Z).\
            astimezone(dt_timezone.utc).isoformat(), True, "domingo a las 9:00")
        self.assertNotEqual(moved.due_utc, task.due_utc)
        self.assertEqual(moved.due_display, "domingo a las 9:00")


if __name__ == "__main__":
    unittest.main()
