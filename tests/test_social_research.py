"""Tests de la skill social_research y de los helpers de webs por nombre."""

import unittest
from unittest import mock

from aura import social_resolvers, websearch
from aura.skill_registry import SkillContext, SkillResult
from aura.skills import social_research


def _context(**data):
    import threading

    return SkillContext(
        permissions=frozenset(),
        network_domains=frozenset(),
        data=data,
    )


def _hit(title="Titulo", url="https://x.com/a", snippet="algo"):
    return websearch.SearchResult(url, title, snippet)


class SocialResearchSkillTests(unittest.TestCase):
    def test_groups_results_by_platform(self):
        def fake_search(query, *, limit, tavily_api_key=None):
            if "site:youtube.com" in query:
                return [_hit("Video", "https://youtube.com/v")]
            if "site:tiktok.com" in query:
                return [_hit("Tik", "https://tiktok.com/@a")]
            return []

        with mock.patch.object(websearch, "search", side_effect=fake_search):
            result = social_research.execute(
                {"topic": "speedruns", "platforms": ["youtube", "tiktok"]},
                _context())
        self.assertTrue(result.success)
        self.assertTrue(result.verified)
        self.assertEqual(len(result.evidence), 2)
        self.assertIn("[YouTube]", result.evidence[0])
        self.assertIn("[TikTok]", result.evidence[1])
        self.assertIn("speedruns", result.summary)

    def test_default_platforms_used_when_missing(self):
        seen = []

        def fake_search(query, *, limit, tavily_api_key=None):
            seen.append(query.split()[0])
            return []

        with mock.patch.object(websearch, "search", side_effect=fake_search):
            social_research.execute({"topic": "lofi"}, _context())
        self.assertEqual(seen, ["site:youtube.com", "site:tiktok.com",
                                "(site:x.com", "site:reddit.com"])

    def test_empty_results_report_honestly(self):
        with mock.patch.object(websearch, "search",
                               side_effect=websearch.WebError(
                                   "sin_resultados", "nada")):
            result = social_research.execute(
                {"topic": "tema introvable"}, _context())
        self.assertTrue(result.success)
        self.assertTrue(result.verified)
        self.assertEqual(result.evidence,
                         ["Sin resultados en youtube, tiktok, x, reddit "
                          "para: tema introvable"])

    def test_hard_error_propagates_without_inventing(self):
        with mock.patch.object(websearch, "search",
                               side_effect=websearch.WebError(
                                   "red", "sin red")):
            result = social_research.execute({"topic": "cualquier cosa"},
                                             _context())
        self.assertFalse(result.success)
        self.assertEqual(result.error, "red")

    def test_unknown_platform_rejected(self):
        result = social_research.execute(
            {"topic": "algo", "platforms": ["mastodon"]}, _context())
        self.assertFalse(result.success)
        self.assertIn("mastodon", result.summary)

    def test_cancelled_before_searching(self):
        import threading

        context = _context()
        context.cancel_event.set()
        with mock.patch.object(websearch, "search") as spy:
            result = social_research.execute({"topic": "algo"}, context)
        spy.assert_not_called()
        self.assertEqual(result.error, "cancelled")

    def test_limited_search_flagged_in_summary(self):
        limited = websearch.SearchResult(
            "https://es.wikipedia.org/wiki/x", "Wiki", "fragmento",
            limited=True, limited_reason="cuota agotada")
        with mock.patch.object(websearch, "search", return_value=[limited]):
            result = social_research.execute(
                {"topic": "historia", "platforms": ["web"]}, _context())
        self.assertTrue(result.success)
        self.assertIn("BÚSQUEDA LIMITADA", result.summary)

    def test_skill_loads_from_registry_with_valid_manifest(self):
        from aura.skill_registry import SkillRegistry

        registry = SkillRegistry(["aura/skills"])
        manifest = registry.manifests.get("social_research")
        self.assertIsNotNone(manifest)
        self.assertEqual(manifest.risk_level, 0)
        planning = registry.planning_manifests(["social_research"])
        self.assertEqual(planning[0]["skill"], "social_research")


class WebServiceMatchingTests(unittest.TestCase):
    def test_known_brands_match(self):
        for alias, expected in (
                ("chatgpt", "chatgpt"), ("Netflix", "netflix"),
                ("la pagina de netflix", "netflix"), ("x", "x"),
                ("YouTube web", "youtube")):
            self.assertEqual(social_resolvers.match_web_service(alias),
                             expected)

    def test_local_apps_and_garbage_do_not_match(self):
        for alias in ("visual studio code", "mi app local", "", "calculadora"):
            self.assertIsNone(social_resolvers.match_web_service(alias))

    def test_domain_guesses_only_for_simple_tokens(self):
        self.assertEqual(
            social_resolvers.domain_guess_candidates("shein"),
            ["shein.com", "shein.org", "shein.net"])
        self.assertEqual(
            social_resolvers.domain_guess_candidates("la unad"), [])
        self.assertEqual(social_resolvers.domain_guess_candidates(""), [])


if __name__ == "__main__":
    unittest.main()
