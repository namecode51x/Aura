import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import requests

from aura.db import Database
from aura.integrations import (
    IntegrationError,
    IntegrationSync,
    NotionAdapter,
    NotionNoteCategory,
    NotionNotesDatabase,
    RemoteTask,
    TickTickAdapter,
    integration_task_sources,
    list_notion_data_sources,
    notion_note_title,
    notion_page_id_from_url,
)
from aura.tasks import TaskStore


class FakeResponse:
    def __init__(self, data, status=200):
        self.data = data
        self.status_code = status
        self.ok = status < 400
        self.headers = {}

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
    def test_integration_task_sources_preserve_both_remote_services(self):
        self.assertEqual(integration_task_sources(None, None), ["aura"])
        self.assertEqual(
            integration_task_sources("notion-page", "ticktick-task"),
            ["notion", "ticktick"])

    def test_notion_lists_current_data_source_results(self):
        response = {
            "results": [{
                "object": "data_source",
                "id": "source-1",
                "title": [{"plain_text": "Tareas"}],
                "parent": {
                    "type": "database_id",
                    "database_id": "database-1",
                },
            }],
        }
        session = FakeSession([FakeResponse(response)])

        with patch("aura.integrations.requests.Session", return_value=session):
            sources = list_notion_data_sources("ntn_test_token")

        self.assertEqual(sources, [{
            "id": "source-1",
            "name": "Tareas",
            "data_source_id": "source-1",
            "database_id": "database-1",
        }])
        self.assertEqual(
            session.calls[0][2]["json"]["filter"],
            {"property": "object", "value": "data_source"})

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
        self.assertEqual(task.due_utc, "2026-10-20T03:00:00+00:00")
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
        self.assertEqual(task.due_utc, "2026-10-20T03:00:00+00:00")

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

    def test_notion_note_is_a_child_page_with_real_paragraphs(self):
        parent = "1234567890abcdef1234567890abcdef"
        page_id = "abcdef1234567890abcdef1234567890"
        session = FakeSession([FakeResponse({
            "id": page_id, "url": "https://notion.example/nota",
        })])
        adapter = NotionAdapter("token", "", session)
        created = adapter.create_note(
            "https://www.notion.so/Mi-Pagina-" + parent,
            "Idea para Vyncs\n\n## Objetivo\n\nMejorar el inicio.\n\n"
            "- Usar una lista compacta.\n1. Revisar el diseño.\n"
            "- [ ] Validar con usuarios.")
        payload = session.calls[-1][2]["json"]
        self.assertEqual(payload["parent"],
                         {"type": "page_id", "page_id":
                          "12345678-90ab-cdef-1234-567890abcdef"})
        self.assertIn("Idea para Vyncs",
                      payload["properties"]["title"]["title"][0]["text"]
                      ["content"])
        self.assertEqual(
            [block["type"] for block in payload["children"]],
            ["heading_2", "paragraph", "bulleted_list_item",
             "numbered_list_item", "to_do"])
        self.assertIn(
            "lista compacta",
            payload["children"][2]["bulleted_list_item"]["rich_text"][0]
            ["text"]["content"])
        self.assertFalse(payload["children"][4]["to_do"]["checked"])
        self.assertEqual(created["url"], "https://notion.example/nota")

    def test_notion_note_rejects_empty_destination(self):
        adapter = NotionAdapter("token", "", FakeSession([]))
        with self.assertRaisesRegex(IntegrationError, "pagina valida"):
            adapter.create_note("una pagina cualquiera", "nota")

    def test_find_notes_database_and_relation_categories(self):
        response = FakeSession([
            FakeResponse({"results": [{
                "id": "column-list", "type": "column_list",
                "has_children": True,
            }]}),
            FakeResponse({"results": [{
                "id": "column", "type": "column", "has_children": True,
            }]}),
            FakeResponse({"results": [{
                "id": "notes-database", "type": "child_database",
            }]}),
            FakeResponse({"data_sources": [{"id": "notes-source"}]}),
            FakeResponse({
                "title": [{"plain_text": "Notas"}],
                "properties": {
                    "Nombre": {"type": "title"},
                    "Categoría": {
                        "type": "relation",
                        "relation": {"data_source_id": "categories-source"},
                    },
                },
            }),
            FakeResponse({"properties": {"Nombre": {"type": "title"}}}),
            FakeResponse({"results": [
                {"id": "ideas-id", "properties": {"Nombre": {
                    "title": [{"plain_text": "Ideas"}]}}},
                {"id": "work-id", "properties": {"Nombre": {
                    "title": [{"plain_text": "Trabajo"}]}}},
            ]}),
        ])
        adapter = NotionAdapter("token", "", response)

        target = adapter.find_notes_database("a" * 32)

        self.assertEqual(target.data_source_id, "notes-source")
        self.assertEqual(target.title_property, "Nombre")
        self.assertEqual(target.category_property, "Categoría")
        self.assertEqual(
            [(category.id, category.name) for category in target.categories],
            [("ideas-id", "Ideas"), ("work-id", "Trabajo")])

    def test_find_notes_database_reports_when_page_has_no_notes_database(self):
        adapter = NotionAdapter(
            "token", "", FakeSession([
                FakeResponse({"results": [], "has_more": False}),
            ]))

        with self.assertRaisesRegex(
                IntegrationError, "no encontre una base de notas"):
            adapter.find_notes_database("a" * 32)

    def test_find_notes_database_accepts_uncategorized_notes_collection(self):
        adapter = NotionAdapter("token", "", FakeSession([
            FakeResponse({"results": [{
                "id": "notes-database", "type": "child_database",
            }]}),
            FakeResponse({"data_sources": [{"id": "notes-source"}]}),
            FakeResponse({
                "title": [{"plain_text": "Notas"}],
                "properties": {"Nombre": {"type": "title"}},
            }),
        ]))

        target = adapter.find_notes_database("a" * 32)

        self.assertEqual(target.data_source_id, "notes-source")
        self.assertEqual(target.title_property, "Nombre")
        self.assertEqual(target.categories, ())

    def test_database_note_is_created_as_categorized_database_row(self):
        category = NotionNoteCategory("ideas-id", "Ideas")
        database = NotionNotesDatabase(
            data_source_id="notes-source",
            title_property="Nombre",
            category_property="Categoría",
            category_property_type="relation",
            categories=(category,),
        )
        session = FakeSession([FakeResponse({
            "id": "abcdef1234567890abcdef1234567890",
            "url": "https://notion.example/nota",
        })])
        adapter = NotionAdapter("token", "", session)

        created = adapter.create_database_note(
            database, "Idea de automatización\n\n## Próximo paso\n\nProbarlo.",
            category)

        payload = session.calls[0][2]["json"]
        self.assertEqual(payload["parent"], {
            "data_source_id": "notes-source",
        })
        self.assertEqual(
            payload["properties"]["Categoría"]["relation"],
            [{"id": "ideas-id"}])
        self.assertEqual(
            payload["properties"]["Nombre"]["title"][0]["text"]["content"],
            "Idea de automatización")
        self.assertIn("children", payload)
        self.assertEqual(created["url"], "https://notion.example/nota")

    def test_database_note_is_created_without_optional_category(self):
        session = FakeSession([FakeResponse({
            "id": "abcdef1234567890abcdef1234567890",
            "url": "https://notion.example/nota",
        })])
        adapter = NotionAdapter("token", "", session)
        database = NotionNotesDatabase("notes-source", "Nombre")

        adapter.create_database_note(
            database, "Idea de automatizacion\n\nSiguiente paso")

        payload = session.calls[0][2]["json"]
        self.assertEqual(
            payload["parent"], {"data_source_id": "notes-source"})
        self.assertEqual(
            payload["properties"]["Nombre"]["title"][0]["text"]["content"],
            "Idea de automatizacion")
        self.assertEqual(set(payload["properties"]), {"Nombre"})
        self.assertEqual(
            payload["children"][0]["paragraph"]["rich_text"][0]["text"]
            ["content"],
            "Siguiente paso")

    def test_notion_page_id_accepts_urls_and_compact_ids(self):
        compact = "1234567890abcdef1234567890abcdef"
        dashed = "12345678-90ab-cdef-1234-567890abcdef"
        self.assertEqual(notion_page_id_from_url(compact), dashed)
        self.assertEqual(
            notion_page_id_from_url(
                "https://www.notion.so/Proyecto-" + dashed + "?pvs=4"),
            dashed)
        self.assertIsNone(notion_page_id_from_url("mi pagina de notas"))

    def test_notion_note_title_is_short_and_readable(self):
        self.assertEqual(notion_note_title("  Idea   corta \n detalle"),
                         "Idea corta")
        long = notion_note_title("palabra " * 30)
        self.assertLessEqual(len(long), 81)
        self.assertTrue(long.endswith("…"))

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

    def test_notion_accepts_custom_open_status_option(self):
        schema = {"properties": {
            "Task": {"type": "title"},
            "Status": {"type": "select", "select": {"options": [
                {"name": "Blocked"}, {"name": "Done"}]}},
        }}
        adapter = NotionAdapter("token", "source-id",
                                FakeSession([FakeResponse(schema)]))

        adapter.validate()

    def test_notion_custom_open_status_maps_to_pending(self):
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
        task = adapter.list_tasks()[0]
        self.assertEqual(task.status, "pending")

    def test_notion_encodes_custom_open_status_option(self):
        adapter = NotionAdapter("token", "source-id")
        adapter.properties = {
            "Task": {"type": "title"},
            "Status": {"type": "select", "select": {"options": [
                {"name": "Blocked"}, {"name": "Done"}]}},
        }

        properties = adapter._encode_properties(
            RemoteTask("task-1", "Revisar propuesta", status="pending"))

        self.assertEqual(
            properties["Status"]["select"]["name"], "Blocked")

    def test_retryable_integration_request_retries_rate_limit(self):
        session = FakeSession([
            FakeResponse({"message": "rate limited"}, 429),
            FakeResponse({"id": "source-1"}),
        ])
        adapter = NotionAdapter("token", "source-id", session)

        with patch("aura.integrations.time.sleep") as sleep:
            response = adapter._call("GET", "/data_sources/source-id")

        self.assertEqual(response["id"], "source-1")
        self.assertEqual(len(session.calls), 2)
        sleep.assert_called_once()

    def test_ticktick_project_catalog_retries_rate_limit(self):
        session = FakeSession([
            FakeResponse({"message": "rate limited"}, 429),
            FakeResponse([{"id": "p1", "kind": "TASK"}]),
        ])
        adapter = TickTickAdapter("token", session=session)

        with patch("aura.integrations.time.sleep") as sleep:
            projects = adapter.projects()

        self.assertEqual(projects[0]["id"], "p1")
        self.assertEqual(len(session.calls), 2)
        sleep.assert_called_once()

    def test_non_retryable_page_creation_does_not_duplicate_on_429(self):
        session = FakeSession([FakeResponse({"message": "rate limited"}, 429)])
        adapter = NotionAdapter("token", "source-id", session)

        with patch("aura.integrations.time.sleep") as sleep:
            with self.assertRaisesRegex(IntegrationError, "limite de solicitudes"):
                adapter._call("POST", "/pages", json={})

        self.assertEqual(len(session.calls), 1)
        sleep.assert_not_called()

    def test_ticktick_lists_and_decodes_tasks(self):
        session = FakeSession([
            FakeResponse([{"id": "project-1", "kind": "TASK"}]),
            FakeResponse({"tasks": []}),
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
        # Sin lista configurada se recorren la Bandeja y todas las listas.
        self.assertIn("/project/inbox/data", session.calls[1][1])
        self.assertIn("/project/project-1/data", session.calls[2][1])

    def test_ticktick_create_sets_due_time_and_reminder(self):
        session = FakeSession([
            FakeResponse({"id": "task-9", "title": "Llamar banco",
                          "dueDate": "2026-10-22T09:00:00-0400",
                          "projectId": "inbox-1"}),
        ])
        adapter = TickTickAdapter("tick-token", session=session)
        created = adapter.create_task(RemoteTask(
            "", "Llamar banco", due_utc="2026-10-22T13:00:00+00:00",
            has_time=True))
        payload = session.calls[-1][2]["json"]
        self.assertEqual(created.id, "task-9")
        self.assertEqual(payload["dueDate"], "2026-10-22T10:00:00-0300")
        self.assertEqual(payload["timeZone"], "America/Santiago")
        self.assertEqual(payload["reminders"], ["TRIGGER:PT0S"])
        # Sin lista elegida, TickTick coloca la tarea en la Bandeja.
        self.assertNotIn("projectId", payload)

    def test_ticktick_all_day_has_no_midnight_reminder(self):
        session = FakeSession([
            FakeResponse({"id": "task-10", "title": "Pagar",
                          "isAllDay": True, "projectId": "inbox-1"}),
        ])
        adapter = TickTickAdapter("tick-token", session=session)
        adapter.create_task(RemoteTask(
            "", "Pagar", due_utc="2026-10-20T04:00:00+00:00",
            has_time=False))
        payload = session.calls[-1][2]["json"]
        self.assertTrue(payload["isAllDay"])
        self.assertNotIn("reminders", payload)

    def test_reminder_notifier_choice_only_changes_ticktick_payload_explicitly(self):
        task = RemoteTask(
            "task-11", "Preparar examen",
            due_utc="2026-10-22T13:00:00+00:00", has_time=True)
        existing = TickTickAdapter("tick-token")._payload(task, "inbox")
        aura = TickTickAdapter(
            "tick-token", reminder_notifier="aura")._payload(task, "inbox")
        ticktick = TickTickAdapter(
            "tick-token", reminder_notifier="ticktick")._payload(task, "inbox")

        self.assertEqual(existing["reminders"], ["TRIGGER:PT0S"])
        self.assertEqual(aura["reminders"], [])
        self.assertEqual(ticktick["reminders"], ["TRIGGER:PT0S"])

    def test_ticktick_all_day_date_uses_local_midnight(self):
        session = FakeSession([
            FakeResponse([{"id": "project-1", "kind": "TASK"}]),
            FakeResponse({"tasks": []}),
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
        self.assertEqual(task.due_utc, "2026-10-20T03:00:00+00:00")

    def test_ticktick_update_uses_task_endpoint(self):
        session = FakeSession([
            FakeResponse({"id": "task-3", "title": "Actualizada",
                          "projectId": "project-1", "status": 0}),
        ])
        adapter = TickTickAdapter(
            "tick-token", "project-1", session=session)
        updated = adapter.update_task(RemoteTask(
            "task-3", "Actualizada", list_id="project-1"))
        self.assertEqual(updated.title, "Actualizada")
        self.assertIn("/task/task-3", session.calls[0][1])
        payload = session.calls[0][2]["json"]
        self.assertEqual(payload["id"], "task-3")
        self.assertEqual(payload["projectId"], "project-1")
        self.assertNotIn("status", payload)

    def test_ticktick_update_keeps_current_list_and_never_touches_reminders(
            self):
        session = FakeSession([
            FakeResponse({"id": "task-3", "title": "Actualizada",
                          "projectId": "project-9", "status": 0}),
        ])
        adapter = TickTickAdapter(
            "tick-token", "project-1", session=session)
        adapter.update_task(RemoteTask(
            "task-3", "Actualizada", list_id="project-9"))
        payload = session.calls[0][2]["json"]
        # La lista actual de la tarea, no la configurada como filtro.
        self.assertEqual(payload["projectId"], "project-9")
        self.assertNotIn("reminders", payload)
        self.assertNotIn("status", payload)

    def test_ticktick_update_requires_current_list(self):
        adapter = TickTickAdapter("tick-token", session=FakeSession([]))
        with self.assertRaisesRegex(IntegrationError, "lista actual"):
            adapter.update_task(RemoteTask("task-3", "Sin lista"))

    def test_ticktick_complete_uses_dedicated_endpoint(self):
        session = FakeSession([FakeResponse(None, 200)])
        adapter = TickTickAdapter("tick-token", session=session)

        adapter.complete_task("project-2", "task-4")

        self.assertEqual(session.calls[0][0], "POST")
        self.assertTrue(session.calls[0][1].endswith(
            "/project/project-2/task/task-4/complete"))
        self.assertNotIn("json", session.calls[0][2])

    def test_ticktick_update_aura_notifier_still_clears_reminders(self):
        session = FakeSession([
            FakeResponse({"id": "task-3", "title": "Actualizada",
                          "projectId": "project-1", "status": 0}),
        ])
        adapter = TickTickAdapter(
            "tick-token", "project-1", session=session,
            reminder_notifier="aura")
        adapter.update_task(RemoteTask(
            "task-3", "Actualizada", due_utc="2026-10-22T13:00:00+00:00",
            has_time=True))
        payload = session.calls[0][2]["json"]
        self.assertEqual(payload["reminders"], [])
        self.assertEqual(payload["projectId"], "project-1")
        self.assertNotIn("status", payload)

    def test_ticktick_create_keeps_project_and_reminder_trigger(self):
        session = FakeSession([
            FakeResponse({"id": "task-5", "title": "Nueva",
                          "projectId": "project-1", "status": 0}),
        ])
        adapter = TickTickAdapter(
            "tick-token", "project-1", session=session)
        adapter.create_task(RemoteTask(
            "task-5", "Nueva", due_utc="2026-10-22T13:00:00+00:00",
            has_time=True))
        payload = session.calls[0][2]["json"]
        self.assertEqual(payload["projectId"], "project-1")
        self.assertEqual(payload["reminders"], ["TRIGGER:PT0S"])
        self.assertNotIn("status", payload)

    def test_ticktick_delete_uses_task_endpoint(self):
        session = FakeSession([FakeResponse({}, 204)])
        adapter = TickTickAdapter("tick-token", session=session)

        adapter.delete_task("project-2", "task-4")

        self.assertEqual(session.calls[0][0], "DELETE")
        self.assertTrue(
            session.calls[0][1].endswith("/project/project-2/task/task-4"))

    def test_ticktick_uses_readable_lists_when_one_list_is_inaccessible(self):
        session = FakeSession([
            FakeResponse([{"id": "p1", "kind": "TASK"},
                          {"id": "p2", "kind": "TASK"}]),
            FakeResponse({"tasks": []}),
            IntegrationError("TickTick: lista privada"),
            FakeResponse({"tasks": [{
                "id": "task-7", "title": "Desde p2",
                "status": 0, "projectId": "p2",
            }]}),
        ])
        adapter = TickTickAdapter("tick-token", session=session)
        tasks = adapter.list_tasks()

        self.assertEqual([task.id for task in tasks], ["task-7"])
        self.assertEqual(adapter.inaccessible_project_ids, {"p1"})
        self.assertIn("sincronización parcial", adapter.list_warnings[0])


    def test_remote_errors_do_not_include_request_credentials(self):
        session = FakeSession([FakeResponse({"message": "bad token"}, 401)])
        adapter = NotionAdapter("must-not-leak", "source-id", session)
        with self.assertRaises(IntegrationError) as caught:
            adapter.validate()
        self.assertNotIn("must-not-leak", str(caught.exception))
        self.assertIn("sin permisos", str(caught.exception))

    def test_network_failure_has_actionable_error(self):
        session = FakeSession([
            requests.ConnectionError("private detail") for _ in range(4)])
        adapter = NotionAdapter("must-not-leak", "source-id", session)
        with patch("aura.integrations.time.sleep"):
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
        self.sync._refresh_adapter_token = lambda service, adapter: None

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

    def test_missing_remote_mapping_is_archived_without_recreation(self):
        adapter = Mock()
        adapter.list_tasks.return_value = []
        adapter.inaccessible_project_ids = set()
        adapter.project_id = ""
        self.sync._save_mapping(
            self.local.id, "ticktick",
            RemoteTask("remote-1", "Comprar cafe", list_id="project-1"),
            adapter)
        self.sync.configured_adapters = lambda: [("ticktick", adapter)]

        result = self.sync.sync()

        self.assertNotIn("vínculo(s) remoto(s)", result)
        adapter.create_task.assert_not_called()
        state = self.db.query_one(
            "SELECT last_success, last_error FROM sync_state WHERE key='all'")
        self.assertIsNotNone(state["last_success"])
        local = self.db.query_one(
            "SELECT status FROM tasks WHERE id=?", (self.local.id,))
        self.assertEqual(local["status"], "completed")
        mapping = self.db.query_one(
            "SELECT * FROM task_mapping WHERE local_task_id=?",
            (self.local.id,))
        self.assertIsNone(mapping)

    def test_partial_ticktick_read_does_not_mark_inaccessible_tasks_missing(self):
        adapter = TickTickAdapter(
            "tick-token",
            session=FakeSession([
                FakeResponse([{"id": "p1", "kind": "TASK"},
                              {"id": "p2", "kind": "TASK"}]),
                FakeResponse({"tasks": []}),
                FakeResponse({"message": "private list"}, 403),
                FakeResponse({"tasks": []}),
            ]))
        self.sync._save_mapping(
            self.local.id, "ticktick",
            RemoteTask("remote-1", "Comprar cafe", list_id="p1"), adapter)
        self.sync.configured_adapters = lambda: [("ticktick", adapter)]

        with patch.object(self.sync, "_refresh_adapter_token"):
            result = self.sync.sync()

        self.assertIn("sincronización parcial", result)
        self.assertNotIn("vínculo(s) remoto(s)", result)
        self.assertEqual(adapter.inaccessible_project_ids, {"p1"})

    def test_failed_task_update_does_not_block_other_items_and_is_retryable(self):
        adapter = Mock()
        second = self.tasks.create_raw("Enviar informe")
        for task in (self.local, second):
            self.sync._save_mapping(
                task.id, "notion",
                RemoteTask(f"remote-{task.id}", task.title), adapter)
            self.db.execute(
                "UPDATE tasks SET title=? WHERE id=?",
                (task.title + " actualizado", task.id))
        adapter.list_tasks.return_value = [
            RemoteTask("remote-1", "Comprar cafe"),
            RemoteTask("remote-2", "Enviar informe"),
        ]
        def update_remote(task):
            if task.id == "remote-1":
                raise IntegrationError("Notion: limite de solicitudes.")
            return task

        adapter.update_task.side_effect = update_remote
        self.sync.configured_adapters = lambda: [("notion", adapter)]

        result = self.sync.sync()

        self.assertIn("Sincronizacion parcial", result)
        self.assertEqual(adapter.update_task.call_count, 2)
        rows = self.db.query(
            "SELECT local_task_id, needs_retry, last_error FROM task_mapping "
            "ORDER BY local_task_id")
        self.assertEqual(rows[0]["needs_retry"], 1)
        self.assertIn("limite de solicitudes", rows[0]["last_error"])
        self.assertEqual(rows[1]["needs_retry"], 0)
        self.assertIsNone(rows[1]["last_error"])

    def test_failed_remote_create_is_recorded_and_retried_without_duplication(self):
        adapter = Mock()
        adapter.list_tasks.return_value = []
        adapter.create_task.side_effect = [
            IntegrationError("TickTick: limite de solicitudes."),
            RemoteTask("remote-new", "Comprar cafe"),
        ]
        self.sync.configured_adapters = lambda: [("ticktick", adapter)]

        first_result = self.sync.sync()
        mapping = self.db.query_one(
            "SELECT needs_retry, last_error, ticktick_task_id "
            "FROM task_mapping WHERE local_task_id=?", (self.local.id,))

        self.assertIn("Sincronizacion parcial", first_result)
        self.assertEqual(mapping["needs_retry"], 1)
        self.assertIsNone(mapping["ticktick_task_id"])
        self.assertIn("limite de solicitudes", mapping["last_error"])

        self.sync.sync()
        mapping = self.db.query_one(
            "SELECT needs_retry, last_error, ticktick_task_id "
            "FROM task_mapping WHERE local_task_id=?", (self.local.id,))
        self.assertEqual(adapter.create_task.call_count, 2)
        self.assertEqual(mapping["ticktick_task_id"], "remote-new")
        self.assertEqual(mapping["needs_retry"], 0)
        self.assertIsNone(mapping["last_error"])

    def test_ticktick_selected_list_ignores_mappings_from_other_lists(self):
        adapter = Mock()
        adapter.project_id = "selected-project"
        adapter.list_tasks.return_value = []
        self.sync._save_mapping(
            self.local.id, "ticktick",
            RemoteTask("remote-1", "Comprar cafe", list_id="other-project"),
            adapter)
        self.sync.configured_adapters = lambda: [("ticktick", adapter)]

        result = self.sync.sync()

        self.assertNotIn("Aviso:", result)
        state = self.db.query_one(
            "SELECT last_success, last_error FROM sync_state WHERE key='all'")
        self.assertIsNotNone(state["last_success"])
        self.assertIsNone(state["last_error"])
        adapter.create_task.assert_not_called()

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

    def test_sync_pushes_local_completion_to_ticktick(self):
        session = FakeSession([
            FakeResponse({"tasks": [{
                "id": "remote-1", "title": "Comprar cafe",
                "projectId": "project-1", "status": 0,
            }]}),
            FakeResponse(None, 200),
            FakeResponse({"tasks": []}),
        ])
        adapter = TickTickAdapter(
            "tick-token", "project-1", session=session)
        baseline = RemoteTask(
            "remote-1", "Comprar cafe", list_id="project-1")
        self.sync._save_mapping(
            self.local.id, "ticktick", baseline, adapter)
        self.sync.configured_adapters = lambda: [("ticktick", adapter)]
        self.tasks.complete(self.local.id)

        self.sync.sync()

        post_calls = [call for call in session.calls
                      if call[0] == "POST"]
        self.assertEqual(len(post_calls), 1)
        self.assertTrue(post_calls[0][1].endswith(
            "/project/project-1/task/remote-1/complete"))
        mapping = self.db.query_one(
            "SELECT last_state FROM task_mapping WHERE local_task_id=?",
            (self.local.id,))
        state = json.loads(mapping["last_state"])
        self.assertEqual(state["ticktick"]["remote"]["status"], "completed")
        self.assertEqual(state["ticktick"]["local"]["status"], "completed")
        # TickTick oculta los completados de /project/{id}/data. El siguiente
        # ciclo debe aceptar el estado remoto ya verificado sin fallar ni
        # recrear la tarea.
        result = self.sync.sync()
        self.assertIn("Sincronizacion lista", result)
        self.assertEqual(
            len([call for call in session.calls if call[0] == "POST"]), 1)

    def test_sync_pushes_ticktick_completion_after_field_update(self):
        session = FakeSession([
            FakeResponse({"tasks": [{
                "id": "remote-1", "title": "Comprar cafe",
                "projectId": "project-1", "status": 0,
            }]}),
            FakeResponse({"id": "remote-1", "title": "Comprar cafe molido",
                          "projectId": "project-1", "status": 0}),
            FakeResponse(None, 200),
        ])
        adapter = TickTickAdapter(
            "tick-token", "project-1", session=session)
        self.sync._save_mapping(
            self.local.id, "ticktick",
            RemoteTask("remote-1", "Comprar cafe", list_id="project-1"),
            adapter)
        self.db.execute(
            "UPDATE tasks SET title='Comprar cafe molido' WHERE id=?",
            (self.local.id,))
        self.tasks.complete(self.local.id)
        self.sync.configured_adapters = lambda: [("ticktick", adapter)]

        self.sync.sync()

        self.assertEqual(
            [call[0] for call in session.calls], ["GET", "POST", "POST"])
        update_call, complete_call = session.calls[1], session.calls[2]
        self.assertTrue(update_call[1].endswith("/task/remote-1"))
        update_payload = update_call[2]["json"]
        self.assertEqual(update_payload["projectId"], "project-1")
        self.assertEqual(update_payload["title"], "Comprar cafe molido")
        self.assertNotIn("status", update_payload)
        self.assertTrue(complete_call[1].endswith(
            "/project/project-1/task/remote-1/complete"))

    def test_ticktick_completed_remotely_is_not_recreated_as_pending(self):
        session = FakeSession([
            FakeResponse({"tasks": []}),
            FakeResponse({"tasks": []}),
        ])
        adapter = TickTickAdapter(
            "tick-token", "project-1", session=session)
        self.sync._save_mapping(
            self.local.id, "ticktick",
            RemoteTask("remote-1", "Comprar cafe", list_id="project-1"),
            adapter)
        self.sync.configured_adapters = lambda: [("ticktick", adapter)]

        first = self.sync.sync()
        second = self.sync.sync()

        self.assertIn("Sincronizacion lista", first)
        self.assertIn("Sincronizacion lista", second)
        self.assertEqual(
            [call[0] for call in session.calls], ["GET", "GET"])
        local = self.db.query_one(
            "SELECT status FROM tasks WHERE id=?", (self.local.id,))
        self.assertEqual(local["status"], "completed")
        self.assertIsNone(self.db.query_one(
            "SELECT id FROM task_mapping WHERE local_task_id=?",
            (self.local.id,)))

    def test_completed_local_tasks_without_mapping_are_not_pushed(self):
        adapter = Mock()
        adapter.list_tasks.return_value = []
        adapter.inaccessible_project_ids = set()
        adapter.project_id = ""
        self.tasks.complete(self.local.id)
        self.sync.configured_adapters = lambda: [("ticktick", adapter)]

        result = self.sync.sync()

        self.assertIn("Sincronizacion lista", result)
        adapter.create_task.assert_not_called()

    def test_stale_ticktick_completion_baseline_still_completes_remote(self):
        session = FakeSession([
            FakeResponse({"tasks": [{
                "id": "remote-1", "title": "Comprar cafe",
                "projectId": "project-1", "status": 0,
            }]}),
            FakeResponse(None, 200),
        ])
        adapter = TickTickAdapter(
            "tick-token", "project-1", session=session)
        self.tasks.complete(self.local.id)
        # Baseline viejo/inconsistente: local completada y remoto pendiente.
        self.sync._save_mapping(
            self.local.id, "ticktick",
            RemoteTask("remote-1", "Comprar cafe", list_id="project-1"),
            adapter)
        self.sync.configured_adapters = lambda: [("ticktick", adapter)]

        self.sync.sync()

        post_calls = [call for call in session.calls if call[0] == "POST"]
        self.assertEqual(len(post_calls), 1)
        self.assertTrue(post_calls[0][1].endswith(
            "/project/project-1/task/remote-1/complete"))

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

        result = self.sync.sync()

        self.assertIn("no sobrescribí nada", result)
        row = self.db.query_one(
            "SELECT title FROM tasks WHERE id=?", (self.local.id,))
        self.assertEqual(row["title"], "Comprar cafe molido")
        adapter.update_task.assert_not_called()
        mapping = self.db.query_one(
            "SELECT needs_retry, last_error FROM task_mapping "
            "WHERE local_task_id=?", (self.local.id,))
        self.assertEqual(mapping["needs_retry"], 0)
        self.assertIn("cambió", mapping["last_error"])

    def test_sync_does_not_guess_when_remote_and_local_title_match_but_data_differs(self):
        adapter = Mock()
        adapter.list_tasks.return_value = [
            RemoteTask("remote-1", "Comprar cafe", description="Leche")]
        self.sync.configured_adapters = lambda: [("notion", adapter)]

        result = self.sync.sync()

        self.assertIn("coincide por titulo", result)
        self.assertEqual(len(self.db.query("SELECT id FROM tasks")), 1)
        self.assertEqual(len(self.db.query("SELECT id FROM task_mapping")), 0)

    def test_push_task_creates_remote_now_and_maps_it(self):
        adapter = Mock()
        adapter.create_task.side_effect = lambda task: RemoteTask(
            "remote-new", task.title, due_utc=task.due_utc,
            status=task.status, url="https://todo.example/1")
        self.sync.configured_adapters = lambda: [("ticktick", adapter)]

        pushed = self.sync.push_task(self.local.id)

        self.assertEqual(pushed, {"ticktick": "https://todo.example/1"})
        adapter.create_task.assert_called_once()
        mapping = self.db.query_one(
            "SELECT ticktick_task_id FROM task_mapping WHERE local_task_id=?",
            (self.local.id,))
        self.assertEqual(mapping["ticktick_task_id"], "remote-new")
        # un segundo empuje no duplica: el mapeo ya existe
        self.assertEqual(self.sync.push_task(self.local.id), {})

    def test_push_task_without_integrations_is_a_noop(self):
        self.sync.configured_adapters = lambda: []
        self.assertEqual(self.sync.push_task(self.local.id), {})

    def test_sync_can_target_ticktick_without_querying_notion(self):
        notion = Mock()
        ticktick = Mock()
        local_only = self.tasks.create_raw("Solo local")
        ticktick.list_tasks.return_value = [
            RemoteTask("tick-1", "Comprar cafe")]
        ticktick.update_task.side_effect = lambda task: task
        self.sync.configured_adapters = lambda: [
            ("notion", notion), ("ticktick", ticktick)]
        with patch.object(self.sync, "_refresh_adapter_token"):
            self.sync.sync(services=("ticktick",))

        notion.list_tasks.assert_not_called()
        ticktick.list_tasks.assert_called_once()
        ticktick.create_task.assert_not_called()
        self.assertEqual(
            [task.id for task in self.sync.local_tasks("ticktick")],
            [self.local.id])
        self.assertIsNone(self.db.query_one(
            "SELECT ticktick_task_id FROM task_mapping WHERE local_task_id=?",
            (local_only.id,)))

    def test_delete_ticktick_task_removes_remote_and_local_copy(self):
        adapter = Mock()
        self.sync.configured_adapters = lambda: [("ticktick", adapter)]
        self.sync._save_mapping(
            self.local.id, "ticktick",
            RemoteTask("remote-delete", "Comprar cafe", list_id="project-1"),
            adapter)
        with patch.object(self.sync, "_refresh_adapter_token"):
            self.sync.delete_task(self.local.id)

        adapter.delete_task.assert_called_once_with(
            "project-1", "remote-delete")
        self.assertIsNone(self.db.query_one(
            "SELECT id FROM tasks WHERE id=?", (self.local.id,)))
        self.assertIsNone(self.db.query_one(
            "SELECT id FROM task_mapping WHERE local_task_id=?",
            (self.local.id,)))

    def test_delete_shared_ticktick_task_is_refused_before_remote_delete(self):
        adapter = Mock()
        self.sync.configured_adapters = lambda: [("ticktick", adapter)]
        self.sync._save_mapping(
            self.local.id, "notion",
            RemoteTask("notion-1", "Comprar cafe"), adapter)
        self.sync._save_mapping(
            self.local.id, "ticktick",
            RemoteTask("tick-1", "Comprar cafe"), adapter)

        with self.assertRaisesRegex(IntegrationError, "también está vinculada"):
            self.sync.delete_task(self.local.id)

        adapter.delete_task.assert_not_called()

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
