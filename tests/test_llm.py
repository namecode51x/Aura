import unittest
from unittest.mock import patch

from aura import llm as llm_mod
from aura.llm import LLMClient, LLMError, PROVIDERS
from aura.secrets import SecretStore


class FakeResponse:
    def __init__(self, status_code=200, payload=None, text_body=""):
        self.status_code = status_code
        self._payload = payload
        self._text_body = text_body

    def json(self):
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


OK_PAYLOAD = {"choices": [
    {"message": {"content": "hola de vuelta"}}]}


class FakeStreamResponse:
    """SSE realista: lineas bytes UTF-8, content-type SIN charset."""

    def __init__(self, lines):
        self.status_code = 200
        self.encoding = None
        self._lines = lines

    def iter_lines(self, decode_unicode=False):
        # el fix NO debe pedirle a requests que decodifique (latin-1)
        assert decode_unicode is False
        return iter(self._lines)

    def close(self):
        pass


class StreamTransport:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def __call__(self, url, headers=None, json=None, timeout=None,
                 stream=False):
        self.calls.append((url, headers, json, stream))
        return self.response


class FakeKeyring:
    def __init__(self, store=None):
        self.store = store or {}

    def get_password(self, service, user):
        return self.store.get(user)

    def set_password(self, service, user, value):
        self.store[user] = value

    def delete_password(self, service, user):
        self.store.pop(user, None)


class FakeSettings:
    def __init__(self, values=None):
        self.values = values or {}

    def get(self, key, default=None):
        return self.values.get(key, default)


class NoKeyRing(FakeKeyring):
    pass


class TransportRecorder:
    """Deterministic fake requests.post."""

    def __init__(self, script):
        """script: list of FakeResponse (cycled) or Exception per call."""
        self.script = list(script)
        self.calls = []           # (url, header-authorized, payload)

    def __call__(self, url, headers=None, json=None, timeout=None):
        self.calls.append((url, headers.get("Authorization"), json))
        item = self.script.pop(0) if self.script else None
        if isinstance(item, Exception):
            raise item
        if item is None:
            item = FakeResponse(200, OK_PAYLOAD)
        return item


class DateTimeContextTests(unittest.TestCase):
    def test_context_contains_local_iso_date_time_and_timezone(self):
        context = llm_mod._current_local_datetime_context()
        self.assertIn("CONTEXTO TEMPORAL ACTUAL", context)
        self.assertRegex(context, r"\(\d{4}-\d{2}-\d{2}\)")
        self.assertRegex(context, r"Hora local: \d{2}:\d{2}:\d{2}")
        self.assertIn("Zona horaria:", context)
        self.assertRegex(context, r"Instante ISO 8601: .*[-+]\d{2}:\d{2}")

    def test_chat_appends_context_without_mutating_original_messages(self):
        transport = TransportRecorder([])
        client, _ = make_client({"groq": "sk"}, transport=transport)
        messages = [
            {"role": "system", "content": "Eres Aura."},
            {"role": "user", "content": "¿Qué hora es?"},
        ]
        original = [dict(message) for message in messages]

        with patch.object(llm_mod, "_current_local_datetime_context",
                          return_value="HORA ACTUAL DE PRUEBA"):
            client.chat(messages)

        payload_messages = transport.calls[0][2]["messages"]
        self.assertEqual(
            payload_messages[0]["content"],
            "Eres Aura.\n\nHORA ACTUAL DE PRUEBA")
        self.assertEqual(messages, original)

    def test_each_request_refreshes_the_clock_context(self):
        transport = TransportRecorder([])
        client, _ = make_client({"groq": "sk"}, transport=transport)
        with patch.object(
                llm_mod, "_current_local_datetime_context",
                side_effect=["HORA DE PRUEBA 1", "HORA DE PRUEBA 2"]):
            client.chat([{"role": "user", "content": "hora"}])
            client.chat([{"role": "user", "content": "hora"}])

        first_system = transport.calls[0][2]["messages"][0]["content"]
        second_system = transport.calls[1][2]["messages"][0]["content"]
        self.assertIn("HORA DE PRUEBA 1", first_system)
        self.assertIn("HORA DE PRUEBA 2", second_system)

    def test_tool_call_request_receives_the_same_current_context(self):
        transport = TransportRecorder([])
        client, _ = make_client({"groq": "sk"}, transport=transport)
        with patch.object(llm_mod, "_current_local_datetime_context",
                          return_value="HORA ACTUAL PARA HERRAMIENTAS"):
            client.chat_with_tools(
                [{"role": "user", "content": "¿Qué fecha es hoy?"}], [])

        payload_messages = transport.calls[0][2]["messages"]
        self.assertIn(
            "HORA ACTUAL PARA HERRAMIENTAS",
            payload_messages[0]["content"])


def make_client(keyring_store: dict | None, transport=None,
                settings=None) -> tuple[LLMClient, TransportRecorder]:
    ring = FakeKeyring(keyring_store or {})
    store = SecretStore(service="AURA", backend=ring)
    client = LLMClient(store, settings=FakeSettings(settings),
                       transport=transport)
    recorder = transport if transport is not None else None
    return client, recorder


class ProviderConfigTests(unittest.TestCase):
    def test_urls_and_models(self):
        self.assertEqual(PROVIDERS["groq"].base_url,
                         "https://api.groq.com/openai/v1")
        self.assertEqual(PROVIDERS["groq"].default_model,
                         "openai/gpt-oss-120b")
        self.assertTrue(PROVIDERS["openrouter"].env_fallback.startswith("AURA_"))
        self.assertFalse(PROVIDERS["local"].requires_key)

    def test_modern_provider_settings_ignore_stale_legacy_model(self):
        client, _ = make_client(
            {},
            settings={
                "llm_model": "retired-groq-model",
                "llm": {"provider": "groq"},
            },
        )
        self.assertEqual(client.active_model("groq"),
                         PROVIDERS["groq"].default_model)

    def test_selected_cloud_model_id_is_used(self):
        client, _ = make_client(
            {"groq": "groq-key"},
            settings={"llm": {
                "provider": "groq",
                "groq_model": "openai/gpt-oss-20b",
            }})

        self.assertEqual(client.active_model("groq"), "openai/gpt-oss-20b")

    def test_explicit_cloud_provider_does_not_silently_use_other_key(self):
        client, _ = make_client(
            {"groq": "groq-key"},
            settings={"llm": {"provider": "openrouter"}})

        self.assertEqual(client.configured_providers(), [])

    def test_provider_selection_is_read_again_after_settings_change(self):
        secrets = SecretStore(
            service="AURA",
            backend=FakeKeyring({
                "groq": "groq-key",
                "openrouter": "openrouter-key",
            }))
        settings = FakeSettings({"llm": {"provider": "groq"}})
        transport = TransportRecorder([])
        client = LLMClient(secrets, settings=settings, transport=transport)
        messages = [{"role": "user", "content": "hola"}]

        client.chat(messages)
        settings.values["llm"]["provider"] = "openrouter"
        client.chat(messages)

        self.assertIn("api.groq.com", transport.calls[0][0])
        self.assertIn("openrouter.ai", transport.calls[1][0])


class ResolveKeyTests(unittest.TestCase):
    def test_keyring_first_env_second(self):
        import os

        ring = FakeKeyring({"groq": " gsk_fromvault "})
        store = SecretStore(service="AURA", backend=ring)
        old = os.environ.pop("AURA_GROQ_API_KEY", None)
        try:
            self.assertEqual(
                llm_mod.resolve_key(store, "groq"), "gsk_fromvault")
            ring.store.pop("groq")
            os.environ["AURA_GROQ_API_KEY"] = "gsk_fromenv"
            self.assertEqual(llm_mod.resolve_key(store, "groq"),
                             "gsk_fromenv")
            os.environ.pop("AURA_GROQ_API_KEY")
            self.assertIsNone(llm_mod.resolve_key(store, "groq"))
        finally:
            if old is not None:
                os.environ["AURA_GROQ_API_KEY"] = old


class ErrorMappingTests(unittest.TestCase):
    def setUp(self):
        # sleep(0) so retries test logic, not wall-clock patience
        self._old_backoff = llm_mod.BACKOFF_BASE_S
        llm_mod.BACKOFF_BASE_S = 0

    def tearDown(self):
        llm_mod.BACKOFF_BASE_S = self._old_backoff

    STATUS_CASES = {
        # (categoría, intentos http). 429 NO se reintenta: la cuota no mejora
        # esperando un segundo y el mensaje sale de una vez, sin bucle.
        401: ("auth", 1), 404: ("model", 1), 429: ("rate_limit", 1),
        402: ("quota", 1), 500: ("network", 2), 503: ("network", 2),
    }

    def run_case(self, status):
        from tests.support import without_env_keys

        transport = TransportRecorder(
            [FakeResponse(status)] * 3)
        client, _ = make_client({"groq": "sk"}, transport=transport)
        with without_env_keys():
            with self.assertRaises(LLMError) as ctx:
                client.chat([{"role": "user", "content": "hola"}])
        return ctx.exception, transport

    def test_status_codes_map_to_categories_with_bounded_retries(self):
        for status, (category, attempts) in self.STATUS_CASES.items():
            with self.subTest(status=status):
                error, transport = self.run_case(status)
                self.assertEqual(error.category, category)
                self.assertEqual(error.provider, "groq")
                self.assertEqual(len(transport.calls), attempts,
                                 f"http {status} should fire {attempts} calls")

    def test_success_shape_and_meta(self):
        transport = TransportRecorder([])
        client, _ = make_client({"groq": "sk"}, transport=transport)
        text, meta = client.chat([{"role": "user", "content": "hola"}])
        self.assertEqual(text, "hola de vuelta")
        self.assertEqual(meta["provider"], "groq")
        self.assertFalse(meta["fall_back"])
        url, authorization, payload = transport.calls[0]
        self.assertIn("/chat/completions", url)
        self.assertTrue(authorization.startswith("Bearer "))
        self.assertEqual(payload["model"], PROVIDERS["groq"].default_model)

    def test_local_provider_uses_loopback_without_key_or_cloud_fallback(self):
        transport = TransportRecorder([FakeResponse(200, OK_PAYLOAD)])
        client, _ = make_client(
            {"groq": "cloud-key", "openrouter": "other-cloud-key"},
            transport=transport,
            settings={"llm": {
                "provider": "local",
                "local_base_url": "http://127.0.0.1:1234/v1",
                "local_model": "my-installed-model",
            }})
        self.assertEqual(client.configured_providers(), ["local"])
        text, meta = client.chat([{"role": "user", "content": "hola"}])
        self.assertEqual(text, "hola de vuelta")
        self.assertEqual(meta["provider"], "local")
        url, authorization, payload = transport.calls[0]
        self.assertEqual(url, "http://127.0.0.1:1234/v1/chat/completions")
        self.assertIsNone(authorization)
        self.assertEqual(payload["model"], "my-installed-model")

    def test_local_provider_rejects_non_loopback_server(self):
        client, _ = make_client(
            {"groq": "cloud-key"}, transport=TransportRecorder([]),
            settings={"llm": {
                "provider": "local",
                "local_base_url": "http://example.com/v1",
                "local_model": "model",
            }})
        self.assertEqual(client.configured_providers(), [])

    def test_network_exception_becomes_retryable_network_error(self):
        transport = TransportRecorder(
            [ConnectionError("dns down"), FakeResponse(200, OK_PAYLOAD)])
        client, _ = make_client({"groq": "sk"}, transport=transport)
        text, meta = client.chat([{"role": "user", "content": "x"}])
        self.assertEqual(text, "hola de vuelta")
        self.assertEqual(len(transport.calls), 2)

    def test_openrouter_fallback_after_rate_limit(self):
        transport = TransportRecorder([
            FakeResponse(429),                          # groq: 1 intento
            FakeResponse(200, OK_PAYLOAD),              # openrouter works
        ])
        client, _ = make_client(
            {"groq": "sk", "openrouter": "or-sk"}, transport=transport)
        text, meta = client.chat([{"role": "user", "content": "x"}])
        self.assertEqual(meta["provider"], "openrouter")
        self.assertTrue(meta["fall_back"])
        self.assertEqual(len(transport.calls), 2)

    def test_auth_error_short_circuits_fallback(self):
        transport = TransportRecorder([FakeResponse(401), FakeResponse(401)])
        client, _ = make_client(
            {"groq": "bad", "openrouter": "or"}, transport=transport)
        with self.assertRaises(LLMError) as ctx:
            client.chat([{"role": "user", "content": "x"}])
        # auth on primary: no retry and NO fallback (a wrong key will not
        # improve by trying another provider blindly)
        self.assertEqual(len(transport.calls), 1)
        self.assertEqual(ctx.exception.category, "auth")

    def test_fallback_both_fail_collects_categories(self):
        transport = TransportRecorder([
            FakeResponse(429),               # groq: 1 intento (sin reintento)
            FakeResponse(500), FakeResponse(500),
        ])
        client, _ = make_client(
            {"groq": "sk", "openrouter": "or"}, transport=transport)
        with self.assertRaises(LLMError) as ctx:
            client.chat([{"role": "user", "content": "x"}])
        self.assertEqual(ctx.exception.category, "network")
        self.assertEqual(len(transport.calls), 3)   # techo: 1 + 2

    def test_no_key_raises_no_key_without_transport(self):
        from tests.support import without_env_keys

        with without_env_keys():
            client, _ = make_client({}, transport=TransportRecorder([]))
            with self.assertRaises(LLMError) as ctx:
                client.chat([{"role": "user", "content": "x"}])
            self.assertEqual(ctx.exception.category, "no_key")

    def test_ping_reports_latency_and_provider(self):
        transport = TransportRecorder([])
        client, _ = make_client({"groq": "sk"}, transport=transport)
        info = client.ping()
        self.assertEqual(info["provider"], "groq")
        self.assertIn("model", info)
        self.assertGreaterEqual(info["latency_ms"], 0)


class ChatImageTests(unittest.TestCase):
    def test_chat_image_uses_vision_model_and_multimodal_payload(self):
        transport = TransportRecorder([FakeResponse(200, OK_PAYLOAD)])
        client, _ = make_client({"groq": "sk"}, transport=transport)
        text, meta = client.chat_image("data:image/jpeg;base64,QUJD",
                                       "describe la pantalla")
        self.assertEqual(text, "hola de vuelta")
        self.assertEqual(meta["provider"], "groq")
        url, _auth, payload = transport.calls[0]
        self.assertIn("/chat/completions", url)
        self.assertEqual(payload["model"],
                         PROVIDERS["groq"].vision_model)
        self.assertIn("CONTEXTO TEMPORAL ACTUAL",
                      payload["messages"][0]["content"])
        content = payload["messages"][1]["content"]
        self.assertEqual(content[0]["type"], "text")
        self.assertEqual(content[1]["type"], "image_url")
        self.assertEqual(content[1]["image_url"]["url"],
                         "data:image/jpeg;base64,QUJD")

    def test_vision_model_setting_overrides_default(self):
        transport = TransportRecorder([FakeResponse(200, OK_PAYLOAD)])
        client, _ = make_client({"groq": "sk"}, transport=transport,
                                settings={"vision_model": "mi-modelo-vision"})
        client.chat_image("data:image/jpeg;base64,QUJD", "que ves")
        _, _auth, payload = transport.calls[0]
        self.assertEqual(payload["model"], "mi-modelo-vision")

    def test_no_vision_model_falls_back_to_default_model(self):
        old = llm_mod.PROVIDERS["groq"].vision_model
        llm_mod.PROVIDERS["groq"].vision_model = ""
        try:
            transport = TransportRecorder([FakeResponse(200, OK_PAYLOAD)])
            client, _ = make_client({"groq": "sk"}, transport=transport)
            client.chat_image("data:image/jpeg;base64,QUJD", "que ves")
            _, _auth, payload = transport.calls[0]
            self.assertEqual(payload["model"],
                             PROVIDERS["groq"].default_model)
        finally:
            llm_mod.PROVIDERS["groq"].vision_model = old


if __name__ == "__main__":
    unittest.main()


class SseResponse:
    status_code = 200

    def iter_lines(self, decode_unicode=None):
        yield 'data: {"choices":[{"delta":{"content":"hola"}}]}'
        yield "data: [DONE]"

    def close(self):
        pass


class SseTransport:
    """Fake requests.post(done streaming): captures the payload."""

    def __init__(self):
        self.payloads = []

    def __call__(self, url, headers=None, json=None, timeout=None,
                 stream=False):
        self.payloads.append(json)
        return SseResponse()


class BrowserSearchTests(unittest.TestCase):
    def _client(self, transport, keys):
        store = SecretStore(service="AURA",
                            backend=FakeKeyring(keys))
        return LLMClient(store,
                         settings=FakeSettings(
                             {"llm_model": "openai/gpt-oss-20b"}),
                         transport=transport)

    def test_tools_added_for_groq_gpt_oss(self):
        transport = SseTransport()
        client = self._client(transport, {"groq": "gsk_x"})
        text = "".join(client.streamer(
            [{"role": "user", "content": "tema"}], browser_search=True))
        self.assertIn("hola", text)
        payload = transport.payloads[0]
        self.assertEqual(payload["tools"], [{"type": "browser_search"}])
        self.assertEqual(payload["tool_choice"], "required")
        self.assertIn("CONTEXTO TEMPORAL ACTUAL",
                      payload["messages"][0]["content"])

    def test_search_refuses_openrouter_and_without_flag_skips_tool(self):
        from tests.support import without_env_keys

        transport = SseTransport()
        client = self._client(transport, {"openrouter": "or_x"})
        with without_env_keys():
            with self.assertRaises(LLMError):
                "".join(client.streamer(
                    [{"role": "user", "content": "tema"}],
                    browser_search=True))
            self.assertEqual(transport.payloads, [])
            transport2 = SseTransport()          # sin flag: tool nunca se manda
            client2 = self._client(transport2, {"groq": "gsk_x"})
            "".join(client2.streamer([{"role": "user", "content": "tema"}]))
            self.assertNotIn("tools", transport2.payloads[0])


class Utf8StreamTests(unittest.TestCase):
    """SSE sin charset debe decodificarse UTF-8 SIEMPRE (nunca latin-1).

    Regresion del mojibake: '¿Cuál' llegaba como 'Â¿CuÃ¡l' y el TTS
    fonemizaba la basura -> lo que el usuario oia era 'codigo'.
    """

    def _sse_lines(self, pieces):
        lines = []
        for piece in pieces:
            payload = ('{"choices":[{"delta":{"content":"%s"}}]}'
                       % piece).encode("utf-8")
            lines.append(b"data: " + payload)
        lines.append(b"data: [DONE]")
        return lines

    def test_stream_text_is_utf8_not_latin1(self):
        resp = FakeStreamResponse(self._sse_lines(["¿Cuál es la", " URL?"]))
        client, _ = make_client(
            {"groq": "sk"}, transport=StreamTransport(resp))
        deltas = "".join(client.streamer(
            [{"role": "user", "content": "hola"}]))
        self.assertEqual(deltas, "¿Cuál es la URL?")
        self.assertNotIn("Ã", deltas)

    def test_transport_requests_stream_mode(self):
        resp = FakeStreamResponse(self._sse_lines(["x"]))
        transport = StreamTransport(resp)
        client, _ = make_client({"groq": "sk"}, transport=transport)
        "".join(client.streamer([{"role": "user", "content": "hola"}]))
        _, _, _, stream = transport.calls[0]
        self.assertTrue(stream)
