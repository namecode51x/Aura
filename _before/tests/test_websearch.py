"""Tests de la capa web nativa: seguridad de URLs, parsing y lectura."""

import http.server
import socketserver
import threading
import unittest

from aura import websearch


class FakeResponse:
    def __init__(self, status=200, body="", headers=None, encoding="utf-8"):
        self.status_code = status
        self._body = body.encode("utf-8") if isinstance(body, str) else body
        self.headers = headers or {}
        self.encoding = encoding
        self.closed = False

    @property
    def text(self):
        return self._body.decode(self.encoding or "utf-8", errors="replace")

    def iter_content(self, size):
        for start in range(0, len(self._body), size):
            yield self._body[start:start + size]

    def close(self):
        self.closed = True


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return self.responses.pop(0)

    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return self.responses.pop(0)


class UrlSafetyTests(unittest.TestCase):
    def setUp(self):
        self._original = websearch._resolve
        websearch._resolve = lambda host, port: ["93.184.216.34"]

    def tearDown(self):
        websearch._resolve = self._original

    def test_accepts_public_https(self):
        self.assertEqual(websearch.check_url("https://example.com/a?b=1#frag"),
                         "https://example.com/a?b=1")

    def test_rejects_loopback_and_private_literals(self):
        for url in ("http://127.0.0.1/x", "http://10.0.0.5/",
                    "http://192.168.1.1/", "http://169.254.1.1/",
                    "http://localhost:80/", "https://equipo.local/",
                    "https://[::1]/"):
            with self.subTest(url=url):
                with self.assertRaises(websearch.WebError) as ctx:
                    websearch.check_url(url)
                self.assertIn(ctx.exception.code, ("red_privada", "url_invalida"))

    def test_rejects_private_dns_resolution(self):
        websearch._resolve = lambda host, port: ["10.1.2.3"]
        with self.assertRaises(websearch.WebError) as ctx:
            websearch.check_url("https://intranet.example.com/")
        self.assertEqual(ctx.exception.code, "red_privada")

    def test_rejects_bad_scheme_port_and_credentials(self):
        for url, code in (
            ("ftp://example.com/", "url_invalida"),
            ("file:///C:/Windows/win.ini", "url_invalida"),
            ("https://example.com:8080/", "url_invalida"),
            ("https://user:pass@example.com/", "url_invalida"),
            ("", "url_invalida"),
        ):
            with self.subTest(url=url):
                with self.assertRaises(websearch.WebError) as ctx:
                    websearch.check_url(url)
                self.assertEqual(ctx.exception.code, code)

    def test_canonical_url_is_stable(self):
        self.assertEqual(websearch.canonical_url("HTTPS://Example.com/a/#x"),
                         "https://example.com/a")
        self.assertEqual(websearch.canonical_url("https://example.com"),
                         "https://example.com/")


class HtmlTests(unittest.TestCase):
    def test_drops_scripts_and_styles(self):
        markup = ("<html><head><title>T</title><style>b{}</style>"
                  "<script>alert(1)</script></head>"
                  "<body><p>Hola</p><div>mundo</div></body></html>")
        text = websearch.html_to_text(markup)
        self.assertIn("Hola", text)
        self.assertIn("mundo", text)
        self.assertNotIn("alert", text)
        self.assertNotIn("b{}", text)
        self.assertEqual(websearch.extract_title(markup), "T")


class FetchTests(unittest.TestCase):
    def setUp(self):
        self._original = websearch._resolve
        websearch._resolve = lambda host, port: ["93.184.216.34"]

    def tearDown(self):
        websearch._resolve = self._original

    def test_reads_and_trims_page(self):
        session = FakeSession([FakeResponse(
            200, "<html><title>Hola</title><body><p>texto util</p></body></html>",
            {"Content-Type": "text/html; charset=utf-8"})])
        page = websearch.fetch("https://example.com/", session=session)
        self.assertEqual(page.title, "Hola")
        self.assertIn("texto util", page.text)
        self.assertTrue(session.responses == [])

    def test_redirects_are_revalidated(self):
        session = FakeSession([
            FakeResponse(302, "", {"Location": "http://127.0.0.1/admin"}),
        ])
        with self.assertRaises(websearch.WebError) as ctx:
            websearch.fetch("https://example.com/", session=session)
        self.assertEqual(ctx.exception.code, "red_privada")

    def test_follows_public_redirect(self):
        session = FakeSession([
            FakeResponse(302, "", {"Location": "/final"}),
            FakeResponse(200, "<title>Fin</title><p>ok</p>",
                         {"Content-Type": "text/html"}),
        ])
        page = websearch.fetch("https://example.com/start", session=session)
        self.assertEqual(page.final_url, "https://example.com/final")
        self.assertIn("ok", page.text)

    def test_rejects_non_text_content_type(self):
        session = FakeSession([FakeResponse(
            200, b"%PDF-1.7", {"Content-Type": "application/pdf"})])
        with self.assertRaises(websearch.WebError) as ctx:
            websearch.fetch("https://example.com/x.pdf", session=session)
        self.assertEqual(ctx.exception.code, "sin_texto")

    def test_truncates_long_text(self):
        session = FakeSession([FakeResponse(
            200, "<p>" + "palabra " * 5000 + "</p>",
            {"Content-Type": "text/html"})])
        page = websearch.fetch("https://example.com/", session=session,
                               max_chars=500)
        self.assertEqual(len(page.text), 500)
        self.assertTrue(page.truncated)


class SearchJsonResponse:
    def __init__(self, status, payload, headers=None):
        self.status_code = status
        self._payload = payload
        self.headers = headers or {
            # cabecera por defecto: como un requests real, siempre existe
            "Retry-After": "0",
        }

    def json(self):
        return self._payload


class RoutingSession:
    """Devuelve respuestas según el host, sin red."""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def get(self, url, params=None, **kwargs):
        self.calls.append((url, params, kwargs))
        for needle, response in self.routes.items():
            if needle in url:
                return response
        return SearchJsonResponse(404, {})


class SearchTests(unittest.TestCase):
    def setUp(self):
        self._original = websearch._resolve
        websearch._resolve = lambda host, port: ["93.184.216.34"]

    def tearDown(self):
        websearch._resolve = self._original

    @staticmethod
    def _wiki(*titles):
        return SearchJsonResponse(200, {"query": {"search": [
            {"title": title,
             "snippet": f'<span class="searchmatch">resumen</span> de {title}'}
            for title in titles]}})

    @staticmethod
    def _instant(abstract="", url="", heading="Tema"):
        return SearchJsonResponse(200, {"AbstractText": abstract,
                                        "AbstractURL": url,
                                        "Heading": heading})

    def test_uses_wikipedia_and_builds_fetchable_urls(self):
        session = RoutingSession({
            "api.duckduckgo.com": self._instant(),
            "es.wikipedia.org": self._wiki("Uno", "Dos"),
        })
        results = websearch.search("tema", session=session)
        self.assertEqual([r.url for r in results], [
            "https://es.wikipedia.org/wiki/Uno",
            "https://es.wikipedia.org/wiki/Dos",
        ])
        self.assertEqual(results[0].title, "Uno")
        self.assertIn("resumen de Uno", results[0].snippet)

    def test_instant_answer_comes_first(self):
        session = RoutingSession({
            "api.duckduckgo.com": self._instant(
                abstract="Respuesta directa", url="https://example.com/a",
                heading="Tokio"),
            "es.wikipedia.org": self._wiki("Tokio"),
        })
        results = websearch.search("tema", session=session)
        self.assertEqual(results[0].url, "https://example.com/a")
        self.assertEqual(results[0].title, "Tokio")
        self.assertEqual(results[1].url, "https://es.wikipedia.org/wiki/Tokio")

    def test_falls_back_to_english_wikipedia(self):
        session = RoutingSession({
            "api.duckduckgo.com": self._instant(),
            "es.wikipedia.org": self._wiki(),
            "en.wikipedia.org": self._wiki("Tokio"),
        })
        results = websearch.search("tema", session=session)
        self.assertEqual(results[0].url, "https://en.wikipedia.org/wiki/Tokio")

    def test_respects_limit(self):
        session = RoutingSession({
            "api.duckduckgo.com": self._instant(),
            "es.wikipedia.org": self._wiki("a", "b", "c", "d"),
        })
        self.assertEqual(len(websearch.search("tema", limit=2,
                                             session=session)), 2)

    def test_ignores_instant_answer_pointing_to_private_host(self):
        session = RoutingSession({
            "api.duckduckgo.com": self._instant(
                abstract="algo", url="http://192.168.0.10/x"),
            "es.wikipedia.org": self._wiki("Uno"),
        })
        results = websearch.search("tema", session=session)
        self.assertEqual([r.url for r in results],
                         ["https://es.wikipedia.org/wiki/Uno"])

    def test_zero_results_is_honest(self):
        session = RoutingSession({
            "api.duckduckgo.com": self._instant(),
            "es.wikipedia.org": self._wiki(),
            "en.wikipedia.org": self._wiki(),
        })
        with self.assertRaises(websearch.WebError) as ctx:
            websearch.search("tema", session=session)
        self.assertEqual(ctx.exception.code, "sin_resultados")


class _RetryBase(unittest.TestCase):
    def setUp(self):
        super().setUp()
        self._original_resolve = websearch._resolve
        websearch._resolve = lambda host, port: ["93.184.216.34"]
        self._original_sleep = websearch._sleep
        self.waits: list[float] = []
        websearch._sleep = self.waits.append

    def tearDown(self):
        websearch._sleep = self._original_sleep
        websearch._resolve = self._original_resolve
        super().tearDown()


class UserAgentTests(unittest.TestCase):
    """User-Agent descriptivo, no un navegador imitado (politica Wikipedia)."""

    def test_user_agent_is_descriptive(self):
        self.assertIn("AuraResearch/1.0", websearch.USER_AGENT)
        self.assertNotIn("Chrome", websearch.USER_AGENT)
        self.assertNotIn("Mozilla", websearch.USER_AGENT)

    def test_search_sends_the_descriptive_ua(self):
        session = RoutingSession({
            "api.duckduckgo.com": SearchTests._instant(),
            "es.wikipedia.org": SearchTests._wiki("Tokio"),
        })
        websearch.search("tema", session=session)
        for _url, _params, kwargs in session.calls:
            self.assertIn("AuraResearch/1.0",
                          kwargs["headers"]["User-Agent"])


class WikiRetryTests(_RetryBase):
    def _wiki403(self):
        return SearchJsonResponse(403, {})

    def test_403_waits_and_retries_once_per_lang(self):
        # cada idioma agota su reintento y ninguno inventa resultados
        session = RoutingSession({
            "api.duckduckgo.com": SearchTests._instant(),
            "es.wikipedia.org": self._wiki403(),
            "en.wikipedia.org": SearchTests._wiki("Tokio"),
        })
        results = websearch.search("tema", session=session)
        self.assertEqual([r.url for r in results],
                         ["https://en.wikipedia.org/wiki/Tokio"])
        wiki_calls = [(url, params)
                      for (url, params, _k) in session.calls
                      if "wikipedia.org" in url and "es." in url]
        self.assertEqual(len(wiki_calls), 2)   # intento + 1 reintento
        self.assertEqual(len(self.waits), 1)   # solo una espera
        self.assertGreaterEqual(self.waits[0], 1.0)
        self.assertLessEqual(self.waits[0], websearch.SPEED_CAP)

    def test_429_respects_retry_after_capped(self):
        response = SearchJsonResponse(429, {})
        response.headers = {"Retry-After": "500"}
        self.assertEqual(websearch._sleep_cap(response), websearch.SPEED_CAP)
        response.headers = {"Retry-After": "2"}
        self.assertEqual(websearch._sleep_cap(response), 5.0)
        response.headers = {}
        self.assertEqual(websearch._sleep_cap(response), 5.0)


class FetchRetryTests(_RetryBase):
    def test_fetch_retries_429_once(self):
        session = FakeSession([
            FakeResponse(429, "", {"Retry-After": "1"}),
            FakeResponse(
                200, "<html><title>ok</title><body><p>texto</p></body></html>",
                {"Content-Type": "text/html"})],
        )
        page = websearch.fetch("https://example.com/", session=session)
        self.assertIn("texto", page.text)
        self.assertEqual(len(self.waits), 1)
        self.assertEqual(len(session.calls), 2)

    def test_fetch_two_rate_limit_responses_fail_honestly(self):
        session = FakeSession([
            FakeResponse(429, ""),
            FakeResponse(429, ""),
        ])
        with self.assertRaises(websearch.WebError) as ctx:
            websearch.fetch("https://example.com/", session=session)
        self.assertEqual(ctx.exception.code, "http_error")
        self.assertEqual(len(session.calls), 2)   # sin bucle


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(b"<html><body><p>pin-ok</p></body></html>")

    def log_message(self, *args):      # silencia el log del servidor de test
        pass


class PinnedConnectionTests(unittest.TestCase):
    """La conexión va a la IP validada, no a lo que diga el DNS en vivo.

    Comprueba el mecanismo anti DNS-rebinding de PinnedAddressAdapter con un
    servidor local: el hostname de la URL NO se puede resolver de verdad, así
    que si la petición alcanza al servidor local es porque la IP se fijó.
    """

    @classmethod
    def setUpClass(cls):
        cls.httpd = socketserver.TCPServer(("127.0.0.1", 0), _Handler)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever,
                                      daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=5)

    def test_connection_uses_the_pinned_ip_and_not_live_dns(self):
        import requests

        session = requests.Session()
        # Pin correcto: hostname sin puerto, IP local. El nombre no se puede
        # resolver de verdad, así que si la petición llega, fue por el pin.
        adapter = websearch.PinnedAddressAdapter({"rebind.invalid": "127.0.0.1"})
        session.mount("http://", adapter)
        response = session.get(
            f"http://rebind.invalid:{self.port}/x", timeout=5)
        self.assertEqual(response.status_code, 200)
        self.assertIn("pin-ok", response.text)

    def test_rebinding_to_a_private_ip_is_refused_in_the_check(self):
        original = websearch._resolve
        websearch._resolve = lambda host, port: ["10.1.2.3"]
        try:
            with self.assertRaises(websearch.WebError) as ctx:
                websearch.fetch("https://público-que-se-rebind-ea.test/")
            self.assertEqual(ctx.exception.code, "red_privada")
        finally:
            websearch._resolve = original



if __name__ == "__main__":
    unittest.main()
