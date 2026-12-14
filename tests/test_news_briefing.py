"""Tests de la skill news_briefing: feeds propios y búsqueda por tema."""

import unittest
from unittest.mock import patch

from aura.skill_registry import SkillContext
from aura.skills import news_briefing

RSS = b"""<?xml version="1.0"?>
<rss version="2.0"><channel>
  <item><title>Primera noticia del dia</title>
    <link>https://fuente.com/a</link><pubDate>Mon, 02 Jan 2026 10:00:00 GMT</pubDate></item>
  <item><title>Segunda noticia</title>
    <link>https://fuente.com/b</link></item>
</channel></rss>"""

ATOM = b"""<?xml version="1.0"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <entry><title>Novedad atom</title>
    <link href="https://atom.com/x"/><updated>2026-01-02T10:00:00Z</updated></entry>
</feed>"""


class FakeResponse:
    def __init__(self, status_code=200, content=b""):
        self.status_code = status_code
        self.content = content


class FakeSession:
    def __init__(self, by_url):
        self.by_url = by_url
        self.calls = []

    def get(self, url, timeout=None, headers=None):
        self.calls.append(url)
        item = self.by_url[url]
        if isinstance(item, Exception):
            raise item
        return item


class FakeSettings:
    def __init__(self, values=None):
        self.values = values or {}

    def get(self, key, default=None):
        return self.values.get(key, default)


def _context(session=None, settings=None):
    return SkillContext(data={
        "http_session": session,
        "settings": settings,
    })


class NewsBriefingTests(unittest.TestCase):
    def test_reads_rss_and_atom_with_dates(self):
        session = FakeSession({
            "https://fuente.com/rss": FakeResponse(content=RSS),
            "https://atom.com/feed": FakeResponse(content=ATOM),
        })
        result = news_briefing.execute(
            {}, _context(session=session, settings=FakeSettings({
                "news_feeds": ["https://fuente.com/rss",
                               "https://atom.com/feed"]})))
        self.assertTrue(result.success, result.summary)
        self.assertEqual(len(result.evidence), 3)
        self.assertIn("[fuente.com] [2026-01-02]", result.evidence[0])
        self.assertIn("[atom.com]", result.evidence[2])
        self.assertIn("titular(es) de tus fuentes", result.summary)

    def test_accepts_comma_string_and_caps_feeds(self):
        feeds = ",".join(f"https://f{i}.com/rss" for i in range(9))
        session = FakeSession({
            f"https://f{i}.com/rss": FakeResponse(content=RSS)
            for i in range(9)})
        result = news_briefing.execute(
            {}, _context(session=session,
                         settings=FakeSettings({"news_feeds": feeds})))
        self.assertTrue(result.success)
        self.assertEqual(len(session.calls), news_briefing.MAX_FEEDS)

    def test_dead_feed_reported_others_still_read(self):
        session = FakeSession({
            "https://buena.com/rss": FakeResponse(content=RSS),
            "https://muerta.com/rss": ConnectionError("no hay red"),
        })
        result = news_briefing.execute(
            {}, _context(session=session, settings=FakeSettings({
                "news_feeds": ["https://buena.com/rss",
                               "https://muerta.com/rss"]})))
        self.assertTrue(result.success)
        self.assertIn("muerta.com", result.summary)
        self.assertTrue(result.evidence)

    def test_all_feeds_down_is_honest_failure(self):
        session = FakeSession({
            "https://x.com/rss": FakeResponse(status_code=500, content=b"")})
        result = news_briefing.execute(
            {}, _context(session=session,
                         settings=FakeSettings(
                             {"news_feeds": ["https://x.com/rss"]})))
        self.assertFalse(result.success)
        self.assertEqual(result.error, "feeds_unavailable")

    def test_no_feeds_configured_guides_user(self):
        result = news_briefing.execute({}, _context())
        self.assertTrue(result.success)
        self.assertIn("news_feeds", result.summary)

    def test_non_http_urls_ignored(self):
        result = news_briefing.execute(
            {}, _context(settings=FakeSettings({
                "news_feeds": ["file:///etc/passwd",
                               "ftp://x.com/rss"]})))
        self.assertTrue(result.success)
        self.assertIn("No tienes fuentes", result.summary)

    def test_topic_uses_web_search(self):
        hit = news_briefing.websearch.SearchResult(
            "https://medio.com/nota", "Nota importante", "resumen")
        with patch.object(news_briefing.websearch, "search",
                          return_value=[hit]) as spy:
            result = news_briefing.execute(
                {"topic": "energia solar"}, _context())
        spy.assert_called_once()
        self.assertIn("energia solar noticias", spy.call_args.args[0])
        self.assertTrue(result.success)
        self.assertIn("medio.com", result.evidence[0])

    def test_topic_without_results_is_honest(self):
        with patch.object(news_briefing.websearch, "search",
                          side_effect=news_briefing.websearch.WebError(
                              "sin_resultados", "nada")):
            result = news_briefing.execute({"topic": "tema raro"},
                                           _context())
        self.assertTrue(result.success)
        self.assertIn("No encontré noticias", result.summary)

    def test_cancelled(self):
        context = _context()
        context.cancel_event.set()
        result = news_briefing.execute({}, context)
        self.assertEqual(result.error, "cancelled")

    def test_skill_loads_and_enters_automation_catalog(self):
        from aura.skill_registry import SkillRegistry

        registry = SkillRegistry(["aura/skills"])
        manifest = registry.manifests.get("news_briefing")
        self.assertIsNotNone(manifest)
        self.assertEqual(manifest.risk_level, 0)
        catalog = {item["skill"] for item in registry.automation_catalog(
            unattended_only=True)}
        self.assertIn("news_briefing", catalog)


if __name__ == "__main__":
    unittest.main()
