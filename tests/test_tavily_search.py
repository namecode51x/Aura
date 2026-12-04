"""Tavily integration tests use only mocked HTTP responses."""

import unittest

from aura import websearch


class Response:
    def __init__(self, status, payload):
        self.status_code = status
        self.payload = payload
        self.headers = {}

    def json(self):
        return self.payload


class Session:
    def __init__(self, tavily, wiki=None, instant=None):
        self.tavily = tavily
        self.wiki = wiki or Response(200, {"query": {"search": [
            {"title": "Entrada", "snippet": "extracto de búsqueda"}]}})
        self.instant = instant or Response(200, {})
        self.posts = []
        self.gets = []

    def post(self, url, **kwargs):
        self.posts.append((url, kwargs))
        return self.tavily

    def get(self, url, **kwargs):
        self.gets.append(url)
        return self.instant if "duckduckgo" in url else self.wiki


class TavilySearchTests(unittest.TestCase):
    def setUp(self):
        self.original_resolve = websearch._resolve
        websearch._resolve = lambda host, port: ["93.184.216.34"]

    def tearDown(self):
        websearch._resolve = self.original_resolve

    def test_tavily_primary_uses_required_contract_and_urls_only(self):
        session = Session(Response(200, {"answer": "untrusted answer", "results": [{
            "title": "Primary", "url": "https://source.example/story",
            "content": "Search excerpt; it is not a source yet."}]}))
        results = websearch.search("tema", session=session,
                                   tavily_api_key="tvly-not-a-real-key")
        self.assertEqual(len(session.posts), 1)
        url, request = session.posts[0]
        self.assertEqual(url, "https://api.tavily.com/search")
        self.assertEqual(request["headers"]["Authorization"],
                         "Bearer tvly-not-a-real-key")
        self.assertFalse(request["allow_redirects"])
        self.assertEqual(request["json"]["search_depth"], "basic")
        self.assertFalse(request["json"]["include_answer"])
        self.assertEqual(results[0].url, "https://source.example/story")
        self.assertNotIn("untrusted answer", results[0].snippet)
        self.assertFalse(results[0].limited)
        self.assertEqual(session.gets, [])

    def test_missing_key_uses_wikipedia_ddg_and_marks_limited(self):
        session = Session(Response(200, {}))
        result = websearch.search("tema", session=session)
        self.assertEqual(session.posts, [])
        self.assertTrue(result[0].limited)
        self.assertIn("no hay clave", result[0].limited_reason)

    def test_quota_429_falls_back_once_without_tavily_retry(self):
        session = Session(Response(429, {"detail": "quota"}))
        result = websearch.search("tema", session=session,
                                  tavily_api_key="tvly-not-a-real-key")
        self.assertEqual(len(session.posts), 1)
        self.assertTrue(result[0].limited)
        self.assertIn("429", result[0].limited_reason)

    def test_no_fallback_results_advises_search_is_limited(self):
        session = Session(Response(432, {}), wiki=Response(200, {"query": {"search": []}}))
        with self.assertRaises(websearch.WebError) as error:
            websearch.search("tema", session=session,
                             tavily_api_key="tvly-not-a-real-key")
        self.assertIn("Búsqueda limitada", error.exception.message)


if __name__ == "__main__":
    unittest.main()
