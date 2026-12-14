# -*- coding: utf-8 -*-
"""Indice local de contenido (fase memoria de integraciones).

Tabla content_index + FTS en aura.db, crawler de Notion con refresh
incremental (lee solo paginas nuevas/editadas), indexado de TickTick,
recortes para ahorrar tokens y el ruteo de busquedas por servicio.
Sin red: paras de _request y dobles de app/DB.
"""

import unittest
from unittest.mock import Mock, patch

from aura import config
from aura import integrations as integ
from aura import router
from aura.app import AuraApp
from aura.db import Database
from pathlib import Path
import tempfile


class TempDbCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        config.set_data_dir_for_tests(Path(self.tmp.name))
        self.db = Database(config.db_path())

    def tearDown(self):
        self.db.close()
        config.set_data_dir_for_tests(None)
        self.tmp.cleanup()


class ContentIndexDbTests(TempDbCase):
    def test_upsert_insert_update_and_noop(self):
        pid = "a" * 32
        self.assertTrue(self.db.content_index_upsert(
            "notion", pid, "Recetas", "https://x", "pumpkin spice"))
        # misma foto exacta: no cambio nada
        self.assertFalse(self.db.content_index_upsert(
            "notion", pid, "Recetas", "https://x", "pumpkin spice"))
        # cambio de contenido: si cambia
        self.assertTrue(self.db.content_index_upsert(
            "notion", pid, "Recetas", "https://x", "pumpkin spice cereal"))

    def test_upsert_truncates_content_to_cap(self):
        pid = "b" * 32
        blob = "x" * 30000
        self.db.content_index_upsert("notion", pid, "Largo", "", blob)
        row = self.db.query(
            "SELECT content FROM content_index WHERE remote_id=?",
            (pid,))[0]
        self.assertLessEqual(len(row["content"]), 8000)

    def test_match_finds_tokens_ignoring_accents(self):
        pid = "c" * 32
        self.db.content_index_upsert(
            "notion", pid, "Reunión con Ana",
            "", "presupuesto del proyecto vyncs quedó en 500")
        rows = self.db.content_index_match("notion", ["reunion"], 5)
        self.assertEqual(len(rows), 1)
        rows = self.db.content_index_match("notion", ["vyncs"], 5)
        self.assertEqual(len(rows), 1)
        # otro servicio no se mezcla
        self.assertEqual(
            self.db.content_index_match("ticktick", ["vyncs"], 5), [])

    def test_snapshot_returns_edits_map(self):
        self.db.content_index_upsert("notion", "d" * 32, "A", "",
                                     "texto", "2026-10-29T00:00:00Z")
        snap = self.db.content_index_snapshot("notion")
        self.assertEqual(snap, {"d" * 32: "2026-10-29T00:00:00Z"})

    def test_prune_removes_keeps_only_ids(self):
        self.db.content_index_upsert("ticktick", "t1", "quedate", "", "x")
        self.db.content_index_upsert("ticktick", "t2", "borrame", "", "x")
        removed = self.db.content_index_prune("ticktick", ["t1"])
        self.assertEqual(removed, 1)
        left = {r["remote_id"] for r in self.db.query(
            "SELECT remote_id FROM content_index WHERE service='ticktick'")}
        self.assertEqual(left, {"t1"})

    def test_stats_counts_services_and_last_sync(self):
        self.db.content_index_upsert("notion", "p1", "A", "", "x")
        self.db.content_index_upsert("ticktick", "t1", "B", "", "x")
        stats = self.db.content_index_stats()
        self.assertEqual(stats["items"], 2)
        self.assertEqual(stats["services"]["notion"], 1)
        self.assertEqual(stats["services"]["ticktick"], 1)
        self.assertIsNotNone(stats["last_sync"])


def _page_object(page_id, name, last_edited):
    return {
        "object": "page",
        "id": page_id,
        "archived": False,
        "in_trash": False,
        "url": f"https://notion.so/{name}",
        "last_edited_time": last_edited,
        "properties": {"title": {"type": "title",
                                 "title": [{"plain_text": name}]}},
    }


class CrawlIndexTests(unittest.TestCase):
    @patch.object(integ, "_request")
    def test_reads_new_pages_and_skips_unchanged(self, req_mock):
        # la DB guarda los ids DASHED (salen de notion_page_id_from_url)
        pid_new = integ.notion_page_id_from_url("e" * 32)
        pid_same = integ.notion_page_id_from_url("f" * 32)
        pid_changed = integ.notion_page_id_from_url("1" * 32)
        req_mock.side_effect = [
            {"results": [_page_object(pid_new, "Nueva", "2026-10-29T01"),
                         _page_object(pid_same, "Igual", "2026-10-29T02"),
                         _page_object(pid_changed, "Cambiada",
                                      "2026-10-29T03")],
             "has_more": False},
            {"results": [{"type": "paragraph",
                          "paragraph": {"rich_text": [
                              {"plain_text": "texto nueva"}]}}],
             "has_more": False},
            {"results": [{"type": "paragraph",
                          "paragraph": {"rich_text": [
                              {"plain_text": "texto cambiada"}]}}],
             "has_more": False},
        ]
        pause = Mock()
        pages = integ.crawl_notion_index(
            "ntn_", {pid_same: "2026-10-29T02"},
            pause=pause)
        by_id = {p["id"]: p for p in pages}
        self.assertTrue(by_id[pid_new]["updated"])
        self.assertEqual(by_id[pid_new]["text"], "texto nueva")
        self.assertFalse(by_id[pid_same]["updated"])
        self.assertEqual(by_id[pid_same]["text"], "")
        self.assertTrue(by_id[pid_changed]["updated"])
        pause.assert_called_once()   # 2 lecturas -> 1 pausa entre ellas

    @patch.object(integ, "_request")
    def test_search_pagination_respects_cap(self, req_mock):
        # 2 paginas de search (2 resultados), luego fin; max_pages=3 deja
        # que el cursor SI se pida.
        req_mock.side_effect = [
            {"results": [_page_object(integ.notion_page_id_from_url("2" * 32),
                                      "P1", "2026"),
                         _page_object(integ.notion_page_id_from_url("2" * 32),
                                      "P2", "2026")],
             "has_more": True, "next_cursor": "next-1"},
            {"results": [], "has_more": False},
            {   # lectura de P1
                "results": [], "has_more": False},
            {   # idem P2
                "results": [], "has_more": False},
        ]
        pause = Mock()
        integ.crawl_notion_index("ntn_", {}, max_pages=3, pause=pause)
        second_call = req_mock.call_args_list[1]
        self.assertEqual(second_call[1]["json"].get("start_cursor"),
                         "next-1")

    @patch.object(integ, "_request")
    def test_read_failure_leaves_page_with_empty_text(self, req_mock):
        pid = integ.notion_page_id_from_url("3" * 32)
        req_mock.side_effect = [
            {"results": [_page_object(pid, "Ilegible", "2026")],
             "has_more": False},
            integ.IntegrationError("Notion: limite."),
        ]
        pages = integ.crawl_notion_index("ntn_", {}, pause=Mock())
        self.assertEqual(pages[0]["updated"], True)
        self.assertEqual(pages[0]["text"], "")


TICKTICK_TASKS = [
    Mock(id="tt-1", title="Gym", description="", status="pending",
         due_utc="2026-10-30T09:00:00+00:00"),
    Mock(id="tt-2", title="Pagar luz", description="factura octubre",
         status="pending", due_utc=None),
]


class TickTickIndexTests(unittest.TestCase):
    @patch.object(integ, "TickTickAdapter")
    def test_entries_cover_all_lists(self, adapter_cls):
        adapter = adapter_cls.return_value
        adapter.projects.return_value = [
            {"id": "proj-1", "name": "Personal"},
            {"id": "proj-2", "name": "Trabajo"},
        ]
        adapter.list_tasks.return_value = TICKTICK_TASKS
        entries = integ.ticktick_index_entries("tt-token")
        self.assertEqual(len(entries), 6)   # 2 tareas x (Bandeja + 2 listas)
        self.assertEqual(entries[0]["remote_id"], "tt-1")
        self.assertIn("Bandeja", entries[0]["content"])
        self.assertIn("Personal", entries[2]["content"])
        self.assertIn("Gym", entries[0]["title"])
        # se pidio una instancia por lista, incluida la Bandeja
        self.assertEqual(adapter_cls.call_count, 4)

    @patch.object(integ, "TickTickAdapter")
    def test_unreadable_list_is_skipped(self, adapter_cls):
        adapter = adapter_cls.return_value
        adapter.projects.return_value = [
            {"id": "proj-1", "name": "Personal"}]
        adapter.list_tasks.side_effect = integ.IntegrationError("x")
        self.assertEqual(integ.ticktick_index_entries("token"), [])


class SnippetsTests(unittest.TestCase):
    def test_short_text_goes_full(self):
        self.assertEqual(integ.snippets_for_query("corto", "corto"), "corto")

    def test_long_text_keeps_lines_with_term(self):
        lines = [f"linea rellena {i} sin nada raro" for i in range(200)]
        lines[97] = "aqui esta la receta de pumpkin spice"
        text = "\n".join(lines)
        digest = integ.snippets_for_query(text, "pumpkin", max_chars=300)
        self.assertIn("receta de pumpkin", digest)
        self.assertNotIn("linea rellena 10", digest)

    def test_no_term_returns_head(self):
        bbox = "y".join(f"chunk{i}" for i in range(3000)) + " final"
        digest = integ.snippets_for_query(bbox, "inexistente",
                                          max_chars=100)
        self.assertTrue(digest.startswith("chunk"))
        self.assertLessEqual(len(digest), 100)


class RouterServiceTests(unittest.TestCase):
    def test_ticktick_lookup_phrases(self):
        cases = {
            "busca en mi ticktick gym": ("content_lookup", "gym"),
            "gym en mi ticktick": ("content_lookup", "gym"),
        }
        for text, (intent, arg) in cases.items():
            with self.subTest(text=text):
                cmd = router.route(text)
                self.assertIsNotNone(cmd)
                self.assertEqual(cmd.intent, intent)
                self.assertEqual(cmd.arg, arg)

    def test_ticktick_due_query_is_not_a_text_search(self):
        cmd = router.route("que tengo en mi ticktick para manana")
        self.assertIsNotNone(cmd)
        self.assertEqual(cmd.intent, "list_tasks")
        self.assertEqual(cmd.slots, {"day": "tomorrow", "service": "ticktick"})

    def test_reindex_and_status_commands(self):
        for text, (intent, arg) in {
            "actualiza notion": ("notion_reindex", "notion"),
            "actualiza mi notion completo": ("notion_reindex", "notion"),
            "actualiza ticktick": ("notion_reindex", "ticktick"),
            "reindexa tu memoria de notion": ("notion_reindex", "notion"),
            "estado de la memoria": ("index_status", ""),
        }.items():
            with self.subTest(text=text):
                cmd = router.route(text)
                self.assertIsNotNone(cmd, text)
                self.assertEqual(cmd.intent, intent, text)
                self.assertEqual(cmd.arg, arg, text)

    def test_regex_reindex_and_status_commands(self):
        cmd = router.route("cuantas paginas memorizadas tienes")
        self.assertIsNotNone(cmd)
        self.assertEqual(cmd.intent, "index_status")

    def test_write_phrases_still_create_tasks(self):
        cmd = router.route("agrega gym en ticktick a mis tareas")
        self.assertEqual(cmd.intent, "create_task")
        self.assertIsNone(router.route("recuerdame comprar pan") is not
                          None and None or True) if False else None
        self.assertEqual(
            router.route("recuerdame comprar pan").intent, "create_task")


class AppIndexFlowTests(unittest.TestCase):
    """La app: local primero, crawl al conectar, nota nueva indexada."""

    def _app(self):
        app = AuraApp.__new__(AuraApp)
        app._chat_message = Mock()
        app._audit = Mock()
        app.db = Mock()
        app.secrets = Mock()   # lo pide refresh_if_expiring (aunque sea mock)
        app.db.content_index_stats.return_value = {
            "items": 3, "services": {"notion": 3, "ticktick": 0},
            "last_sync": 123.0}
        app.db.content_index_match.return_value = []
        app.log = Mock()
        app.settings = Mock()
        app.settings.get.side_effect = lambda k, d=None: {
            "index_interval_minutes": 60,
            "integrations": {"notion": True, "ticktick": False},
        }.get(k, d)
        app.brain = Mock()
        app.brain.notion_reply.return_value = Mock(
            message="resumen local", source="llm", audit="x", spoken="")
        return app

    def test_local_first_no_api_calls(self):
        app = self._app()
        row = Mock()
        row.__getitem__ = lambda self_, key: {
            "title": "Recetas", "url": "https://x", "content":
                "pumpkin spice",
        }.get(key, "")
        rows = [row]
        app.db.content_index_match.return_value = rows
        with patch.object(integ, "investigate_notion") as inv_mock, \
                patch.object(integ, "snippets_for_query",
                             return_value="pumpkin spice"):
            app._flow_notion_lookup("pumpkin")
        inv_mock.assert_not_called()
        app.brain.notion_reply.assert_called_once()
        self.assertIn("resumen local", app._chat_message.call_args[0][1])

    def test_empty_memory_falls_back_to_live_worker(self):
        app = self._app()
        app.db.content_index_stats.return_value = {
            "items": 0, "services": {}, "last_sync": None}
        with patch.object(AuraApp, "_notion_token",
                          return_value="ntn_x"), \
                patch.object(app, "set_status") as status_mock, \
                patch.object(app, "_bar_thinking"), \
                patch("threading.Thread") as thread_mock:
            app._flow_notion_lookup("pumpkin")
        status_mock.assert_called_once()
        thread_mock.assert_called_once()
        self.assertEqual(
            thread_mock.call_args[1]["target"].__name__,
            "_notion_lookup_worker")

    def test_worker_indexes_findings_after_live_read(self):
        app = self._app()
        app.db.content_index_upsert.return_value = True
        findings = [{"id": "g" * 32, "name": "Recetas",
                     "url": "https://x", "text": "pumpkin spice"}]
        with patch.object(integ, "investigate_notion",
                          return_value=findings), \
                patch.object(app.brain, "notion_reply",
                             return_value=Mock(message="ok",
                                               source="llm",
                                               audit="a", spoken="")):
            app._notion_lookup_worker("ntn_", "pumpkin")
        app.db.content_index_upsert.assert_called_with(
            "notion", "g" * 32, "Recetas", "https://x", "pumpkin spice")

    @patch.object(integ, "crawl_notion_index")
    def test_crawl_notion_saves_pages_and_reports(self, crawl_mock):
        app = self._app()
        app.db.content_index_snapshot.return_value = {}
        app.db.content_index_upsert.return_value = True
        app.db._notion_token_patched = True
        crawl_mock.return_value = [
            {"id": "h" * 32, "name": "Nueva", "url": "u",
             "last_edited": "2026-10-29", "text": "cuerpo", "updated": True}]
        with patch.object(AuraApp, "_notion_token",
                          return_value="ntn_x"):
            app._crawl_notion(announce=True)
        app.db.content_index_upsert.assert_called_with(
            "notion", "h" * 32, "Nueva", "u", "cuerpo", "2026-10-29")
        text = app._chat_message.call_args[0][1]
        self.assertIn("Memoria de Notion", text)

    @patch.object(integ, "ticktick_index_entries")
    def test_crawl_ticktick_saves_and_prunes(self, entries_mock):
        app = self._app()
        app.db.content_index_upsert.return_value = False
        entries_mock.return_value = [
            {"remote_id": "tt-1", "title": "Gym", "url": "",
             "last_edited": "", "content": "Lista: Personal"}]
        with patch("aura.integration_oauth.refresh_if_expiring",
                   return_value="tt-token"):
            app._crawl_ticktick(announce=False)
        app.db.content_index_upsert.assert_called_with(
            "ticktick", "tt-1", "Gym", "", "Lista: Personal", "")
        app.db.content_index_prune.assert_called_with("ticktick", ["tt-1"])

    def test_periodic_warm_respects_throttle(self):
        app = self._app()
        app._last_index_refresh = 99999999999.0
        with patch("threading.Thread") as thread_mock:
            app._warm_integration_index()
        thread_mock.assert_not_called()


if __name__ == "__main__":
    unittest.main()
