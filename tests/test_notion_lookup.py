"""Lectura e investigacion del Notion del usuario (busca/leer/resumir).

Sin red: dobles de session (patron de test_integrations.py) y mocks de
cerebro. El ruteo va en su propia clase (patron de test_router.py).
"""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from aura import router
from aura.app import AuraApp
from aura import integrations as integ
from aura.integrations import IntegrationError, _request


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
        return self.responses.pop(0)


def _search_response(pages):
    return {"results": pages, "has_more": False}


def _search_page(page_id, name, url=""):
    return {
        "object": "page",
        "id": page_id,
        "archived": False,
        "in_trash": False,
        "url": url,
        "properties": {
            "title": {"type": "title",
                      "title": [{"plain_text": name}]},
        },
    }


PAGE_ID = "a" * 32


class ReadPageTests(unittest.TestCase):
    def test_read_page_flattens_rich_text(self):
        children = {"results": [
            {"object": "block", "type": "heading_1",
             "heading_1": {"rich_text": [{"plain_text": "Recetas"}]}},
            {"object": "block", "type": "paragraph",
             "paragraph": {"rich_text": [
                 {"plain_text": "Pumpkin spice lofi"}]}},
            {"object": "block", "type": "to_do",
             "to_do": {"rich_text": [{"plain_text": "Comprar calabaza"}]}},
            {"object": "block", "type": "divider", "divider": {}},
        ], "has_more": False}
        session = FakeSession([FakeResponse(children)])
        with patch.object(integ.requests, "Session", return_value=session):
            text = integ.read_notion_page("ntn_", PAGE_ID)
        joined = "\n".join(text.splitlines())
        self.assertIn("Recetas", joined)
        self.assertIn("Pumpkin spice lofi", joined)
        self.assertIn("Comprar calabaza", joined)
        self.assertNotIn("divider", joined)

    def test_read_page_uses_notion_version_header(self):
        session = FakeSession([FakeResponse({"results": [], "has_more": False})])
        with patch.object(integ.requests, "Session", return_value=session):
            integ.read_notion_page("ntn_", PAGE_ID)
        self.assertEqual(session.headers["Notion-Version"],
                         integ.NOTION_VERSION)
        self.assertEqual(session.headers["Authorization"], "Bearer ntn_")

    def test_read_page_paginates_has_more(self):
        first = {"results": [{"type": "paragraph",
                              "paragraph": {"rich_text": [
                                  {"plain_text": "parte 1"}]}}],
                 "has_more": True, "next_cursor": "cur-1"}
        second = {"results": [{"type": "paragraph",
                               "paragraph": {"rich_text": [
                                   {"plain_text": "parte 2"}]}}],
                  "has_more": False}
        session = FakeSession([FakeResponse(first), FakeResponse(second)])
        with patch.object(integ.requests, "Session", return_value=session):
            text = integ.read_notion_page("ntn_", PAGE_ID)
        self.assertIn("parte 1", text)
        self.assertIn("parte 2", text)
        self.assertIn("cur-1", session.calls[-1][2]["params"]["start_cursor"])

    def test_read_page_error_bubbles(self):
        session = FakeSession([IntegrationError("Notion: limite de "
                                                "solicitudes.")])
        with patch.object(integ.requests, "Session", return_value=session), \
                patch.object(integ, "_request",
                             side_effect=IntegrationError("x")):
            with self.assertRaises(IntegrationError):
                integ.read_notion_page("ntn_", PAGE_ID)


class InvestigateTests(unittest.TestCase):
    @patch.object(integ, "search_notion_pages", return_value=[
        {"id": PAGE_ID, "name": "Proyecto Vyncs", "url": "u1"},
        {"id": PAGE_ID + "2", "name": "Recetas", "url": "u2"}])
    @patch.object(integ, "read_notion_page",
                  side_effect=["texto vyncs largo", "texto recetas"])
    def test_investigate_returns_page_texts(self, _read, _search):
        findings = integ.investigate_notion("ntn_", "vyncs")
        self.assertEqual(len(findings), 2)
        self.assertEqual(findings[0]["name"], "Proyecto Vyncs")
        self.assertEqual(findings[0]["text"], "texto vyncs largo")

    @patch.object(integ, "search_notion_pages", return_value=[
        {"id": PAGE_ID, "name": "Solo imagen", "url": ""}])
    @patch.object(integ, "read_notion_page",
                  side_effect=IntegrationError("Notion: fallo de red."))
    def test_investigate_keeps_page_with_empty_text(self, _read, _search):
        findings = integ.investigate_notion("ntn_", "x")
        self.assertEqual(findings[0]["text"], "")
        digest = integ.notion_digest(findings)
        self.assertIn("Solo imagen", digest)
        self.assertIn("sin texto legible", digest)

    @patch.object(integ, "search_notion_pages", return_value=[])
    def test_investigate_empty_when_nothing_shared(self, _search):
        self.assertEqual(integ.investigate_notion("ntn_", "lo que sea"), [])

    def test_notion_digest_lists_pages(self):
        digest = integ.notion_digest([
            {"name": "A", "url": "https://n.so/a", "text": "hola"},
            {"name": "B", "url": "", "text": ""}])
        self.assertIn("Página: «A» (https://n.so/a)", digest)
        self.assertIn("hola", digest)
        self.assertIn("(sin texto legible)", digest)


class LookupFlowTests(unittest.TestCase):
    """Flujo de app: pagina elegida y resumen con cerebro/muestra cruda."""

    def _app(self):
        app = AuraApp.__new__(AuraApp)
        app._chat_message = Mock()
        app._audit = Mock()
        app.db = Mock()
        app.log = Mock()
        app.settings = SimpleNamespace(get=lambda k, d=None: d)
        app.brain = Mock()
        app.brain.notion_reply.return_value = SimpleNamespace(
            message="Tu Notion dice: receta pumpkin en «Recetas».",
            source="llm", audit="notion_lookup provider=groq", spoken="")
        return app

    @patch.object(integ, "investigate_notion", return_value=[
        {"name": "Recetas", "url": "https://n.so/r",
         "text": "Pumpkin spice cereal"}])
    def test_worker_summarizes_with_brain(self, _inv):
        app = self._app()
        with patch.object(AuraApp, "_notion_token", return_value="ntn_"):
            pass
        app._notion_lookup_worker("ntn_", "pumpkin")
        app.brain.notion_reply.assert_called_once()
        text = app._chat_message.call_args[0][1]
        self.assertIn("pumpkin", text)
        app.db.audit.assert_any_call("notion_lookup",
                                     "ok=true results=1 read=1")

    @patch.object(integ, "investigate_notion", return_value=[])
    def test_worker_reports_nothing_found(self, _inv):
        app = self._app()
        app._notion_lookup_worker("ntn_", "fantasma")
        text = app._chat_message.call_args[0][1]
        self.assertIn("fantasma", text)
        self.assertIn("Conexiones", text)
        app.brain.notion_reply.assert_not_called()

    @patch.object(integ, "investigate_notion", return_value=[
        {"name": "Muro", "url": "", "text": ""}])
    def test_worker_reports_empty_pages(self, _inv):
        app = self._app()
        app._notion_lookup_worker("ntn_", "x")
        text = app._chat_message.call_args[0][1]
        self.assertIn("Muro", text)
        self.assertIn("vacías", text)
        app.brain.notion_reply.assert_not_called()

    def test_flow_without_token_is_honest(self):
        app = self._app()
        app.settings = SimpleNamespace(
            get=lambda k, d=None: {"integrations": {}} if k == "integrations"
            else d)
        app._flow_notion_lookup("probando")
        text = app._chat_message.call_args[0][1]
        self.assertIn("no está conectado", text)
        app.db.audit.assert_called_with("notion_lookup",
                                        "ok=false reason=not-connected")


class RouterLookupTests(unittest.TestCase):
    def _route(self, text):
        return router.route(text)

    def test_lookup_phrases(self):
        cases = {
            "busca en mi notion recetas": "recetas",
            "revisa en notion": "",
            "revisa mi notion": "",
            "que dice mi notion sobre vyncs": "vyncs",
            "investiga mi notion": "",
            "que hay en mi notion?": "",
            "recetas en mi notion": "recetas",
            "busca la receta de pasteles en mi notion":
                "la receta de pasteles",
        }
        for text, arg in cases.items():
            with self.subTest(text=text):
                cmd = self._route(text)
                self.assertIsNotNone(cmd, text)
                self.assertEqual(cmd.intent, "notion_lookup")
                self.assertEqual(cmd.arg, arg)

    def test_write_phrases_do_not_become_lookup(self):
        for text in ("apunta en notion: idea",
                     "anota esto en mi notion: hablar con ana",
                     "nota: revisar notion",
                     "nota 3"):
            with self.subTest(text=text):
                cmd = self._route(text)
                if "nota" in text or "apunta" in text or "anota" in text:
                    self.assertNotEqual(
                        (cmd.intent if cmd else None), "notion_lookup", text)

    def test_not_blocked_others(self):
        cmd = self._route("busca la playlist drill en spotify")
        self.assertEqual(cmd.intent, "spotify_search")
        cmd = self._route("investiga sobre fisica cuantica")
        self.assertEqual(cmd.intent, "research")
        cmd = self._route("busca clima en internet")
        self.assertEqual(cmd.intent, "web_search")


class ShorthandNoteRouterTests(unittest.TestCase):
    def test_nota_colon_sends_to_notion(self):
        cases = {
            "nota: comprar cafe manana": "comprar cafe manana",
            "notame: idea del proyecto X": "idea del proyecto X",
            "nota = repasar git": "repasar git",
        }
        for text, arg in cases.items():
            with self.subTest(text=text):
                cmd = router.route(text)
                self.assertIsNotNone(cmd)
                self.assertEqual(cmd.intent, "notion_note")
                self.assertEqual(cmd.arg, arg)

    def test_nota_without_colon_does_not_steal(self):
        self.assertIsNone(router.route("nota 3"))
        cmd = router.route("apunta en notion: idea para el rediseno")
        self.assertEqual(cmd.intent, "notion_note")
        self.assertEqual(cmd.arg, "idea para el rediseno")


class IntentParserTests(unittest.TestCase):
    def test_notion_lookup_parse(self):
        from aura.intents import parse_intent
        parsed = parse_intent(
            '{"action": "notion_lookup", "arg": "vyncs", "confidence": 0.9}')
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed.task.action, "notion_lookup")
        self.assertEqual(parsed.task.arg, "vyncs")

    def test_notion_write_parse(self):
        from aura.intents import parse_intent
        parsed = parse_intent(
            '{"action": "notion_write", "arg": "presupuesto de ana 500", '
            '"confidence": 0.9}')
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed.task.action, "notion_write")

    def test_notion_write_without_text_rejected(self):
        from aura.intents import parse_intent
        self.assertIsNone(parse_intent(
            '{"action": "notion_write", "confidence": 0.9}'))

    def test_unknown_action_still_rejected(self):
        from aura.intents import parse_intent
        self.assertIsNone(parse_intent(
            '{"action": "notion_delete_world", "confidence": 0.9}'))


class BrainCommandTests(unittest.TestCase):
    def _result(self, action, **kw):
        from aura.brain import intents
        result = intents.IntentResult(
            action=action,
            task=intents.TaskIntent(action=action, **kw))
        return result

    def test_command_map_notion_actions(self):
        from aura.brain import Brain
        from aura.router import Command
        cmd = Brain._command_for(self._result(
            "notion_write", arg="presupuesto 500"))
        self.assertEqual((cmd.intent, cmd.arg), ("notion_note",
                                                 "presupuesto 500"))
        cmd = Brain._command_for(self._result(
            "notion_lookup", arg="vyncs"))
        self.assertEqual((cmd.intent, cmd.arg), ("notion_lookup", "vyncs"))


class NotionReplyTests(unittest.TestCase):
    def test_notion_reply_uses_chat_with_evidence(self):
        from aura.brain import Brain, FallbackResult
        brain = Brain.__new__(Brain)
        brain.llm = Mock()
        brain.llm.has_brain.return_value = True
        brain.llm.chat.return_value = (
            "En «Recetas» hay pumpkin spice.",
            {"provider": "groq"})
        brain.settings = None
        brain.memory = None
        brain.memory_store = Mock()
        brain.memory_store.approved_rules.return_value = []
        brain.persona_prompt = None
        brain.user_name = ""
        answer = brain.notion_reply(
            "pumpkin", "<notion_del_usuario>\nPágina: «Recetas»\n"
                       "pumpkin spice\n</notion_del_usuario>")
        self.assertEqual(answer.message, "En «Recetas» hay pumpkin spice.")
        messages = brain.llm.chat.call_args[0][0]
        self.assertIn("DATOS", messages[0]["content"])
        self.assertIn("<notion_del_usuario>", messages[1]["content"])

    def test_notion_reply_without_brain_is_empty(self):
        from aura.brain import Brain
        brain = Brain.__new__(Brain)
        brain.llm = Mock()
        brain.llm.has_brain.return_value = False
        answer = brain.notion_reply("x", "evidencia")
        self.assertEqual(answer.message, "")
        self.assertEqual(answer.source, "no_key")
        brain.llm.chat.assert_not_called()


class _RequestContractTests(unittest.TestCase):
    """_request acepta params (escritos por read_notion_page)."""

    def test_request_passes_params(self):
        session = FakeSession([FakeResponse({"results": []})])
        data = _request(session, "Notion", "GET", "https://x",
                        params={"page_size": 100})
        self.assertEqual(data, {"results": []})
        self.assertEqual(session.calls[0][2]["params"],
                         {"page_size": 100})


if __name__ == "__main__":
    unittest.main()
