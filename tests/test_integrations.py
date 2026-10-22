import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

import requests

from aura.db import Database
from aura.integrations import (
    IntegrationError,
    IntegrationSync,
    NotionAdapter,
    RemoteTask,
    TickTickAdapter,
)
from aura.tasks import TaskStore


class FakeResponse:
    def __init__(self, data, status=200):
        self.data = data
        self.status_code = status
        self.ok = status < 400

    def json(self):
        return self.data


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.headers = {}
        self.calls = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response

    def get(self, url, **kwargs):
        self.calls.append(("GET", url, kwargs))
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


NOTION_SCHEMA = {
    "properties": {
        "Task": {"type": "title"},
        "Status": {"type": "select", "select": {"options": [
            {"name": "To-do"}, {"name": "Done"}]}},
        "Due": {"type": "date"},
        "Description": {"type": "rich_text"},
    }
}


class AdapterTests(unittest.TestCase):
    def test_notion_validate_and_decode_page(self):
        page = {
            "id": "page-1",
            "url": "https://notion.example/page-1",
            "properties": {
                "Task": {"title": [{"plain_text": "Comprar pan"}]},
                "Status": {"select": {"name": "Done"}},
                "Due": {"date": {"start": "2026-10-20"}},
                "Description": {"rich_text": [{"plain_text": "Integral"}]},
            },
        }
        session = FakeSession([
            FakeResponse(NOTION_SCHEMA),
            FakeResponse({"results": [page], "has_more": False}),
        ])
        adapter = NotionAdapter("notion-secret", "source-id", session)
        task = adapter.list_tasks()[0]
        self.assertEqual(task.title, "Comprar pan")
        self.assertEqual(task.description, "Integral")
        self.assertEqual(task.status, "completed")
        self.assertEqual(task.due_utc, "2026-10-20T04:00:00+00:00")
        self.assertEqual(task.url, "https://notion.example/page-1")
        self.assertEqual(session.headers["Notion-Version"], "2025-09-03")
        self.assertEqual(session.headers["Authorization"], "Bearer notion-secret")

    def test_notion_create_encodes_fields(self):
        response = {
            "id": "page-2",
            "url": "https://notion.example/page-2",
            "properties": {
                "Task": {"title": [{"plain_text": "Revisar proyecto"}]},
                "Status": {"select": {"name": "To-do"}},
                "Due": {"date": {"start": "2026-10-21T12:00:00+00:00"}},
                "Description": {"rich_text": []},
            },
        }
        session = FakeSession([FakeResponse(NOTION_SCHEMA),
                               FakeResponse(response)])
        adapter = NotionAdapter("token", "source-id", session)
        task = adapter.create_task(RemoteTask(
            "", "Revisar proyecto", "Notas",
            "2026-10-21T12:00:00+00:00"))
        self.assertEqual(session.headers["Authorization"], "Bearer token")
        payload = session.calls[-1][2]["json"]
        self.assertEqual(task.id, "page-2")
        self.assertEqual(payload["parent"], {"data_source_id": "source-id"})
        props = payload["properties"]
        self.assertEqual(props["Status"], {"select": {"name": "To-do"}})
        self.assertEqual(props["Description"]["rich_text"][0]["text"]["content"],
                         "Notas")

    def test_notion_date_only_stays_on_the_same_local_calendar_day(self):
        page = {
            "id": "page-3",
            "properties": {
                "Task": {"title": [{"plain_text": "Pagar factura"}]},
                "Status": {"select": {"name": "To-do"}},
                "Due": {"date": {"start": "2026-10-20"}},
                "Description": {"rich_text": []},
            },
        }
        session = FakeSession([
            FakeResponse(NOTION_SCHEMA),
            FakeResponse({"results": [page], "has_more": False}),
        ])
        adapter = NotionAdapter("token", "source-id", session)
        task = adapter.list_tasks()[0]
        self.assertFalse(task.has_time)
        self.assertEqual(task.due_utc, "2026-10-20T04:00:00+00:00")

    def test_notion_writes_date_only_as_a_local_date(self):
        page = {
            "id": "page-4",
            "properties": {
                "Task": {"title": [{"plain_text": "Pagar factura"}]},
                "Status": {"select": {"name": "To-do"}},
                "Due": {"date": {"start": "2026-10-20"}},
                "Description": {"rich_text": []},
            },
        }
        session = FakeSession([FakeResponse(NOTION_SCHEMA),
                               FakeResponse(page)])
        adapter = NotionAdapter("token", "source-id", session)
        adapter.create_task(RemoteTask(
            "", "Pagar factura", due_utc="2026-10-20T04:00:00+00:00",
            has_time=False))
        self.assertEqual(
            session.calls[-1][2]["json"]["properties"]["Due"],
            {"date": {"start": "2026-10-20"}})

    def test_notion_requires_pending_and_complete_status_options(self):
        schema = {"properties": {
            "Task": {"type": "title"},
            "Status": {"type": "select", "select": {"options": [
                {"name": "To-do"}]}},
        }}
        adapter = NotionAdapter("token", "source-id",
                                FakeSession([FakeResponse(schema)]))
        with self.assertRaisesRegex(IntegrationError, "opcion pendiente"):
            adapter.validate()

    def test_notion_rejects_unknown_task_status(self):
        page = {
            "id": "page-1",
            "properties": {
                "Task": {"title": [{"plain_text": "Comprar pan"}]},
                "Status": {"select": {"name": "Blocked"}},
            },
        }
        session = FakeSession([
            FakeResponse(NOTION_SCHEMA),
            FakeResponse({"results": [page], "has_more": False}),
        ])
        adapter = NotionAdapter("token", "source-id", session)
        with self.assertRaisesRegex(IntegrationError, "estado"):
            adapter.list_tasks()

    def test_ticktick_lists_and_decodes_tasks(self):
        session = FakeSession([
            FakeResponse([{"id": "project-1", "kind": "TASK"}]),
            FakeResponse({"tasks": [{
                "id": "task-1", "title": "Llamar al medico",
                "content": "Confirmar horario",
                "dueDate": "2026-10-22T09:00:00+00:00",
                "status": 2, "projectId": "project-1",
            }]}),
        ])
        adapter = TickTickAdapter("tick-token", session=session)
        task = adapter.list_tasks()[0]
        self.assertEqual(task.id, "task-1")
        self.assertEqual(task.title, "Llamar al medico")
        self.assertEqual(task.description, "Confirmar horario")
        self.assertEqual(task.status, "completed")
        self.assertEqual(task.list_id, "project-1")
        self.assertEqual(session.headers["Authorization"], "Bearer tick-token")

    def test_ticktick_all_day_date_uses_local_midnight(self):
        session = FakeSession([
            FakeResponse([{"id": "project-1", "kind": "TASK"}]),
            FakeResponse({"tasks": [{
                "id": "task-2", "title": "Pagar factura",
                "dueDate": "2026-10-20T00:00:00+00:00",
                "isAllDay": True, "status": 0,
                "projectId": "project-1",
            }]}),
        ])
        adapter = TickTickAdapter("tick-token", session=session)
        task = adapter.list_tasks()[0]
        self.assertFalse(task.has_time)
        self.assertEqual(task.due_utc, "2026-10-20T04:00:00+00:00")

    def test_remote_errors_do_not_include_request_credentials(self):
        session = FakeSession([FakeResponse({"message": "bad token"}, 401)])
        adapter = NotionAdapter("must-not-leak", "source-id", session)
        with self.assertRaises(IntegrationError) as caught:
            adapter.validate()
        self.assertNotIn("must-not-leak", str(caught.exception))
        self.assertIn("sin permisos", str(caught.exception))

    def test_network_failure_has_actionable_error(self):
        session = FakeSession([requests.ConnectionError("private detail")])
        adapter = NotionAdapter("must-not-leak", "source-id", session)
        with self.assertRaises(IntegrationError) as caught:
            adapter.validate()
        self.assertIn("fallo de red", str(caught.exception))
        self.assertNotIn("must-not-leak", str(caught.exception))


class SyncTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "aura.db")
        self.tasks = TaskStore(self.db)
        self.local = self.tasks.create_raw("Comprar cafe")
        self.settings = Mock()
        self.secrets = Mock()
        self.sync = IntegrationSync(
            self.db, self.tasks, self.settings, self.secrets)

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def test_sync_imports_new_remote_and_maps_existing_by_title(self):
        adapter = Mock()
        adapter.list_tasks.return_value = [
            RemoteTask("remote-1", "Comprar cafe"),
            RemoteTask("remote-2", "Enviar informe", status="completed"),
        ]
        adapter.update_task.side_effect = lambda task: task
        adapter.create_task.side_effect = lambda task: RemoteTask(
            "created-" + task.title, task.title, task.description,
            task.due_utc, task.status)
        self.sync.configured_adapters = lambda: [("notion", adapter)]

        result = self.sync.sync()

        self.assertIn("1 importadas", result)
        rows = self.db.query("SELECT * FROM tasks ORDER BY id")
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["id"], self.local.id)
        self.assertEqual(rows[1]["title"], "Enviar informe")
        mappings = self.db.query(
            "SELECT local_task_id, notion_page_id FROM task_mapping ORDER BY id")
        self.assertEqual(len(mappings), 2)
        self.assertEqual(mappings[0]["local_task_id"], self.local.id)
        self.assertEqual(mappings[0]["notion_page_id"], "remote-1")
        self.assertEqual(rows[1]["status"], "completed")
        adapter.update_task.assert_not_called()

    def test_sync_applies_remote_change_when_local_is_unchanged(self):
        adapter = Mock()
        baseline = RemoteTask("remote-1", "Comprar cafe")
        self.sync._save_mapping(self.local.id, "notion", baseline, adapter)
        changed = RemoteTask("remote-1", "Comprar cafe molido")
        adapter.list_tasks.return_value = [changed]
        self.sync.configured_adapters = lambda: [("notion", adapter)]

        self.sync.sync()

        row = self.db.query_one(
            "SELECT title FROM tasks WHERE id=?", (self.local.id,))
        self.assertEqual(row["title"], "Comprar cafe molido")
        adapter.update_task.assert_not_called()

    def test_sync_pushes_local_change_when_remote_is_unchanged(self):
        adapter = Mock()
        baseline = RemoteTask("remote-1", "Comprar cafe")
        self.sync._save_mapping(self.local.id, "notion", baseline, adapter)
        self.db.execute(
            "UPDATE tasks SET title='Comprar cafe molido' WHERE id=?",
            (self.local.id,))
        adapter.list_tasks.return_value = [baseline]
        adapter.update_task.side_effect = lambda task: task
        self.sync.configured_adapters = lambda: [("notion", adapter)]

        self.sync.sync()

        adapter.update_task.assert_called_once()
        self.assertEqual(adapter.update_task.call_args.args[0].title,
                         "Comprar cafe molido")

    def test_sync_does_not_overwrite_conflicting_local_and_remote_changes(self):
        adapter = Mock()
        baseline = RemoteTask("remote-1", "Comprar cafe")
        self.sync._save_mapping(self.local.id, "notion", baseline, adapter)
        self.db.execute(
            "UPDATE tasks SET title='Comprar cafe molido' WHERE id=?",
            (self.local.id,))
        adapter.list_tasks.return_value = [
            RemoteTask("remote-1", "Comprar cafe organico")]
        self.sync.configured_adapters = lambda: [("notion", adapter)]

        with self.assertRaisesRegex(IntegrationError, "no sobre"):
            self.sync.sync()

        row = self.db.query_one(
            "SELECT title FROM tasks WHERE id=?", (self.local.id,))
        self.assertEqual(row["title"], "Comprar cafe molido")
        adapter.update_task.assert_not_called()

    def test_sync_does_not_guess_when_remote_and_local_title_match_but_data_differs(self):
        adapter = Mock()
        adapter.list_tasks.return_value = [
            RemoteTask("remote-1", "Comprar cafe", description="Leche")]
        self.sync.configured_adapters = lambda: [("notion", adapter)]

        with self.assertRaisesRegex(IntegrationError, "coincide por titulo"):
            self.sync.sync()

        self.assertEqual(len(self.db.query("SELECT id FROM tasks")), 1)
        self.assertEqual(len(self.db.query("SELECT id FROM task_mapping")), 0)

    def test_sync_requires_an_enabled_integration(self):
        self.sync.configured_adapters = lambda: []
        with self.assertRaisesRegex(IntegrationError, "No hay integraciones"):
            self.sync.sync()

    def test_sync_reports_provider_errors(self):
        adapter = Mock()
        adapter.list_tasks.side_effect = IntegrationError("Notion no disponible.")
        self.sync.configured_adapters = lambda: [("notion", adapter)]
        with self.assertRaisesRegex(IntegrationError, "Notion no disponible"):
            self.sync.sync()
        state = self.db.query_one(
            "SELECT last_error FROM sync_state WHERE key='all'")
        self.assertIn("Notion no disponible", state["last_error"])


if __name__ == "__main__":
    unittest.main()
