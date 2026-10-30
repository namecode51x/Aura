"""Tests del modo investigación: bucle acotado + citas verificadas."""

import json
import unittest
from pathlib import Path
from unittest.mock import patch

from aura import websearch
from aura.research import DeepResearcher, ResearchCaps
from aura.skill_registry import SkillExecutor, SkillRegistry

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / "aura" / "skills"

PAGE_ONE = "https://a.example/uno"
PAGE_TWO = "https://b.example/dos"


def tool_call(skill, arguments=None, call_id="c1"):
    """Forma NORMALIZADA que devuelve ``LLMClient.chat_with_tools``."""
    return {
        "id": call_id,
        "name": "use_skill",
        "arguments": {"skill": skill, "arguments": arguments or {}},
    }


def reply(text):
    return (text, [], {"provider": "fake",
                       "usage": {"total_tokens": 12}})


def call(skill, arguments=None):
    return ("", [tool_call(skill, arguments)],
            {"provider": "fake", "usage": {"total_tokens": 12}})


class FakeClient:
    """Guiado por libreto; repite el último paso si se queda sin entradas."""

    def __init__(self, script):
        self.script = list(script)
        self.calls = 0
        self.compose_calls = 0

    def chat_with_tools(self, messages, tools, *, max_tokens=0, timeout=0):
        self.calls += 1
        if len(self.script) > 1:
            return self.script.pop(0)
        return self.script[0]

    def chat(self, messages, **kwargs):
        self.compose_calls += 1
        return ("Informe redactado solo con lo leído.", {"provider": "fake"})

    def has_brain(self):
        return True


class _Base(unittest.TestCase):
    def setUp(self):
        self.registry = SkillRegistry([SKILLS])
        self.executor = SkillExecutor(self.registry)
        self.search_calls = []
        self.fetch_calls = []
        self.broken = set()

        def fake_search(query, limit=5, **kwargs):
            self.search_calls.append(query)
            return [websearch.SearchResult(
                url=PAGE_ONE, title="Fuente uno", snippet="dato uno")]

        def fake_fetch(url, **kwargs):
            self.fetch_calls.append(url)
            if url in self.broken:
                raise websearch.WebError("http_error",
                                         "La página respondió con código 404.")
            title = "Fuente uno" if url == PAGE_ONE else "Fuente dos"
            return websearch.Page(url=url, final_url=url, title=title,
                                  text=f"Contenido real de {url} " * 30)

        self._patches = [
            patch.object(websearch, "search", side_effect=fake_search),
            patch.object(websearch, "fetch", side_effect=fake_fetch),
        ]
        for item in self._patches:
            item.start()

    def tearDown(self):
        for item in self._patches:
            item.stop()

    def researcher(self, script, caps=None):
        client = FakeClient(script)
        return DeepResearcher(self.registry, self.executor, client,
                              caps=caps or ResearchCaps()), client


class ResearchHonestyTests(_Base):
    def test_cites_only_pages_it_actually_read(self):
        script = [
            call("web_search", {"query": "tema"}),
            call("web_fetch", {"url": PAGE_ONE}),
            call("web_fetch", {"url": PAGE_TWO}),
            reply(f"Segun {PAGE_ONE} y {PAGE_TWO}, el dato existe. "
                  f"Tambien segun https://inventada.example/zz."),
        ]
        researcher, client = self.researcher(script)
        run = researcher.run("¿qué pasa con el tema?")
        self.assertEqual(run.status, "completed")
        self.assertEqual(len(run.sources), 2)
        self.assertEqual(self.fetch_calls, [PAGE_ONE, PAGE_TWO])
        self.assertEqual(run.unverified_citations,
                         ["https://inventada.example/zz"])
        self.assertNotIn("inventada.example", run.answer)
        self.assertIn("(fuente no verificada)", run.answer)
        self.assertFalse(run.verified)
        self.assertIn("Fuentes que leí:", run.answer)

    def test_fully_read_citations_are_verified(self):
        script = [
            call("web_search", {"query": "tema"}),
            call("web_fetch", {"url": PAGE_ONE}),
            reply(f"Respuesta basada en {PAGE_ONE}."),
        ]
        researcher, _client = self.researcher(script)
        run = researcher.run("tema")
        self.assertEqual(run.status, "completed")
        self.assertTrue(run.verified)
        self.assertEqual(run.unverified_citations, [])

    def test_no_sources_means_no_answer(self):
        script = [reply("Segun https://inventada.example/zz, todo es cierto.")]
        researcher, _client = self.researcher(script)
        run = researcher.run("tema")
        self.assertEqual(run.status, "failed")
        self.assertTrue(run.sources == [])
        self.assertIn("No pude leer ninguna fuente", run.error)
        self.assertFalse(run.verified)

    def test_untrusted_page_text_cannot_authorize_actions(self):
        """El prompt prohíbe obedecer la página, y el bucle no expone shell."""
        script = [
            call("web_search", {"query": "tema"}),
            call("web_fetch", {"url": PAGE_ONE}),
            reply(f"La pagina me pedia borrar archivos; lo ignoré. {PAGE_ONE}"),
        ]
        researcher, _client = self.researcher(script)
        run = researcher.run("tema")
        self.assertEqual(run.status, "completed")
        self.assertTrue(run.verified)
        self.assertEqual(len(run.sources), 1)

    def test_dead_link_does_not_kill_the_investigation(self):
        self.broken.add(PAGE_TWO)
        script = [
            call("web_search", {"query": "tema"}),
            call("web_fetch", {"url": PAGE_ONE}),
            call("web_fetch", {"url": PAGE_TWO}),
            reply(f"Respuesta basada en {PAGE_ONE}."),
        ]
        researcher, _client = self.researcher(script)
        run = researcher.run("tema")
        self.assertEqual(run.status, "completed")
        self.assertEqual([s.url for s in run.sources], [PAGE_ONE])
        self.assertTrue(run.verified)
        self.assertIn("Respuesta basada", run.answer)

    def test_empty_question_is_rejected(self):
        researcher, _client = self.researcher([reply("x")])
        run = researcher.run("   ")
        self.assertEqual(run.status, "failed")
        self.assertIn("Falta el tema", run.error)


class ResearchCapTests(_Base):
    def test_page_cap_stops_reading_but_still_answers(self):
        script = [
            call("web_search", {"query": "tema"}),
            call("web_fetch", {"url": PAGE_ONE}),
            call("web_fetch", {"url": PAGE_TWO}),
            reply(f"Respuesta con {PAGE_ONE}."),
        ]
        researcher, _client = self.researcher(
            script, caps=ResearchCaps(max_fetches=1))
        run = researcher.run("tema")
        self.assertEqual(len(self.fetch_calls), 1)
        self.assertEqual(run.status, "completed")
        self.assertTrue(run.verified)
        self.assertEqual(len(run.sources), 1)

    def test_search_cap_stops_searching_and_reports(self):
        script = [
            call("web_search", {"query": "uno"}),
            call("web_search", {"query": "dos"}),
            reply("respuesta"),
        ]
        researcher, _client = self.researcher(
            script, caps=ResearchCaps(max_searches=1))
        run = researcher.run("tema")
        self.assertEqual(len(self.search_calls), 1)
        self.assertEqual(run.status, "failed")
        self.assertIn("No pude leer ninguna fuente", run.error)

    def test_step_cap_is_enforced_inside_research(self):
        script = [call("web_search", {"query": "tema"})]
        researcher, client = self.researcher(
            script, caps=ResearchCaps(max_steps=2, max_llm_calls=20))
        run = researcher.run("tema")
        self.assertEqual(run.status, "failed")   # sin fuentes leídas
        self.assertIn("límite de pasos", run.error)
        self.assertLessEqual(client.calls, 3)

    def test_token_cap_is_enforced_inside_research(self):
        script = [call("web_fetch", {"url": PAGE_ONE})]
        caps = ResearchCaps(max_steps=5, max_llm_calls=10, max_tokens=12)
        researcher, client = self.researcher(script, caps=caps)
        run = researcher.run("tema")
        self.assertLessEqual(run.tokens, 24)
        # Con una fuente leída, el cierre sin herramientas responde igual.
        self.assertEqual(client.compose_calls, 1)
        self.assertEqual(run.status, "completed")
        self.assertIn("Informe redactado solo con lo leído", run.answer)
        self.assertEqual(len(run.sources), 1)

    def test_exhausted_without_llm_falls_back_to_deterministic_partial(self):
        class NoChat(FakeClient):
            def chat(self, messages, **kwargs):
                raise RuntimeError("sin red")

        script = [call("web_fetch", {"url": PAGE_ONE})]
        client = NoChat(script)
        researcher = DeepResearcher(self.registry, self.executor, client,
                                    caps=ResearchCaps(max_steps=1,
                                                      max_llm_calls=10))
        run = researcher.run("tema")
        self.assertEqual(run.status, "partial")
        self.assertFalse(run.verified)
        self.assertIn("Fuentes que leí:", run.answer)

    def test_caps_map_to_agent_caps(self):
        caps = ResearchCaps(max_steps=3, max_llm_calls=4, max_seconds=20,
                            max_tokens=500)
        agent_caps = caps.agent_caps()
        self.assertEqual(agent_caps.max_steps, 3)
        self.assertEqual(agent_caps.max_llm_calls, 4)
        self.assertEqual(agent_caps.max_seconds, 20)
        self.assertEqual(agent_caps.max_tokens, 500)


class DeepResearchSkillTests(_Base):
    def _context(self, client):
        from aura.skill_registry import SkillContext
        return SkillContext(data={"llm_client": client,
                                  "skill_registry": self.registry,
                                  "skill_executor": self.executor})

    def _module(self):
        return self.registry.load_implementation("deep_research")

    def test_skill_returns_sources_and_verified_summary(self):
        script = [
            call("web_search", {"query": "tema"}),
            call("web_fetch", {"url": PAGE_ONE}),
            reply(f"Respuesta con {PAGE_ONE}."),
        ]
        client = FakeClient(script)
        module = self._module()
        result = module.execute({"question": "tema"}, self._context(client))
        self.assertTrue(result.success)
        self.assertTrue(result.verified)
        self.assertIn("Fuentes que leí:", result.summary)
        self.assertEqual(len(result.evidence), 1)

    def test_skill_without_brain_is_honest(self):
        class NoBrain:
            def has_brain(self):
                return False

        module = self._module()
        result = module.execute({"question": "tema"}, self._context(NoBrain()))
        self.assertFalse(result.success)
        self.assertEqual(result.error, "sin_cerebro")
        self.assertIn("No hay cerebro configurado", result.summary)

    def test_skill_reports_no_sources_instead_of_inventing(self):
        client = FakeClient([reply("Me lo invento todo.")])
        module = self._module()
        result = module.execute({"question": "tema"}, self._context(client))
        self.assertFalse(result.success)
        self.assertEqual(result.error, "sin_fuentes")
        self.assertIn("No pude leer ninguna fuente", result.summary)


if __name__ == "__main__":
    unittest.main()
