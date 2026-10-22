import http.client
import json
import sys
import threading
import types
import unittest
from urllib.parse import urlencode
from unittest import mock

from aura import webserver as webserver_mod
from aura.webserver import DEFAULT_PORT, Broadcast, WebBridge, WebServer


class FakeSettings:
    def __init__(self, values=None):
        self.values = values or {}

    def get(self, key, default=None):
        return self.values.get(key, default)

    def set(self, key, value):
        self.values[key] = value

    def save(self):
        pass


class FakeDb:
    def __init__(self, rows=None):
        self.rows = rows or []

    def recent_messages(self, limit=40):
        return self.rows[:limit]

    def audit(self, event, detail=""):
        pass


class FakeSecrets:
    """Superficie mínima de SecretStore para las rutas de claves."""

    def __init__(self):
        self.keys = {"groq": None, "openrouter": None}
        self.integration_secrets = {}
        self.integration_oauth_clients = {}
        self.deleted = []

    def status(self):
        return {pid: bool(value) for pid, value in self.keys.items()}

    def set_key(self, provider, key):
        if provider not in self.keys:
            raise ValueError(f"provider desconocido: {provider}")
        key = (key or "").strip()
        if not key:
            raise ValueError("clave vacia")
        self.keys[provider] = key

    def delete_key(self, provider):
        if provider not in self.keys:
            raise ValueError(f"provider desconocido: {provider}")
        if not self.keys[provider]:
            return False
        self.keys[provider] = None
        self.deleted.append(provider)
        return True

    def get_integration_secret(self, integration):
        return self.integration_secrets.get(integration)

    def set_integration_secret(self, integration, secret):
        self.integration_secrets[integration] = secret

    def delete_integration_secret(self, integration):
        return self.integration_secrets.pop(integration, None) is not None

    def get_integration_oauth_client(self, integration):
        return self.integration_oauth_clients.get(integration)

    def set_integration_oauth_client(self, integration, client_id, secret):
        self.integration_oauth_clients[integration] = (client_id, secret)

    def set_integration_oauth_tokens(
            self, integration, access_token, refresh_token="", expires_in=None):
        self.integration_secrets[integration] = access_token

    def get_integration_oauth_refresh(self, integration):
        return None

    def get_integration_oauth_expiry(self, integration):
        return None


class FakeApp:
    """Length-0 shape of AuraApp, just what the server handler touches."""

    def __init__(self):
        self.version = "9.9.9-test"
        self.settings = FakeSettings({"hotkey": "Ctrl+Alt+J"})
        self.brain_ready = False
        self.status_line = "Atajo: Ctrl+Alt+J"
        self.db = FakeDb([{"role": "aura", "text": "hola", "ts": 0.0}])
        self.secrets = FakeSecrets()
        self.integration_sync = mock.Mock()
        self.sent = []
        self.stops = 0
        self.sync_calls = 0
        self.tts = mock.Mock()

    def handle_user_text(self, text: str) -> None:
        self.sent.append(text)

    def stop_voice(self) -> None:
        self.stops += 1

    def _sync_integrations(self):
        self.sync_calls += 1


class ServerHarness:
    def __enter__(self):
        self.app = FakeApp()
        self.broadcast = Broadcast()
        self.bridge = WebBridge(self.app, self.broadcast)
        self.server = WebServer(self.bridge, port=0)
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       kwargs={"poll_interval": 0.05},
                                       daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.server.shutdown()
        self.server.server_close()
        self.bridge.shutdown()

    @property
    def port(self):
        return self.server.server_address[1]

    def get(self, path):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("GET", path)
        resp = conn.getresponse()
        data = resp.read()
        status = resp.status
        ctype = resp.getheader("Content-Type")
        conn.close()
        return status, ctype, data

    def post(self, path, body: bytes, token=None):
        headers = {"Content-Type": "application/json"}
        if token is not None:
            headers["X-AURA-Token"] = token
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("POST", path, body=body, headers=headers)
        resp = conn.getresponse()
        status = resp.status
        data = resp.read()
        conn.close()
        return status, data


class StaticAndStateTests(unittest.TestCase):
    def test_index_served_and_links_assets(self):
        with ServerHarness() as h:
            status, ctype, body = h.get("/")
            self.assertEqual(status, 200)
            self.assertIn("text/html", ctype)
            self.assertIn(b"AURA", body)
            self.assertIn(b"/app.js", body)
            self.assertIn(b"/style.css", body)

    def test_css_and_js_served_with_content_type(self):
        with ServerHarness() as h:
            status, ctype, body = h.get("/style.css")
            self.assertEqual(status, 200)
            self.assertIn("text/css", ctype)
            self.assertIn(b"--halo", body)
            status, ctype, body = h.get("/app.js")
            self.assertEqual(status, 200)
            self.assertIn("text/javascript", ctype)
            self.assertIn(b"EventSource", body)

    def test_unknown_routes_404(self):
        with ServerHarness() as h:
            status, _, _ = h.get("/nope")
            self.assertEqual(status, 404)
            status, _, _ = h.get("/../etc")   # traversal-ish
            self.assertEqual(status, 404)

    def test_state_returns_snapshot_with_token(self):
        with ServerHarness() as h:
            status, _, body = h.get("/api/state")
            data = json.loads(body)
            self.assertEqual(status, 200)
            self.assertEqual(data["version"], "9.9.9-test")
            self.assertEqual(data["hotkey"], "Ctrl+Alt+J")
            self.assertEqual(data["messages"][0]["text"], "hola")
            self.assertTrue(data["token"])   # boot token present

    def test_state_exposes_editable_assistant_settings_without_allowlist_paths(self):
        with ServerHarness() as h:
            h.app.settings.set("user_name", "Nico")
            h.app.settings.set("persona_prompt", "Personalidad de prueba")
            h.app.settings.set("voice_input_mode", "push_to_talk")
            status, _, body = h.get("/api/state")
            data = json.loads(body)
            self.assertEqual(status, 200)
            self.assertEqual(data["user_name"], "Nico")
            self.assertEqual(data["persona_prompt"], "Personalidad de prueba")
            self.assertEqual(data["voice_input_mode"], "push_to_talk")
            self.assertNotIn("apps", data)

    def test_save_assistant_settings_through_token_guarded_api(self):
        with ServerHarness() as h:
            for key, value in (
                    ("user_name", "Nico"),
                    ("persona_prompt", "Habla claro y breve."),
                    ("voice_input_mode", "push_to_talk"),
                    ("followup_window_seconds", 12),
                    ("power_commands_enabled", False),
                    ("acknowledgements", ["Dale", "Va"])):
                body = json.dumps({"key": key, "value": value}).encode()
                status, _ = h.post(
                    "/api/settings", body, token=h.server.token)
                self.assertEqual(status, 204, key)
                self.assertEqual(h.app.settings.get(key), value, key)

    def test_connection_wave_settings_are_exposed_and_validated(self):
        with ServerHarness() as h:
            status, _, body = h.get("/api/state")
            state = json.loads(body)
            self.assertEqual(status, 200)
            self.assertTrue(state["connection_wave_enabled"])
            self.assertEqual(state["connection_wave_duration"], "normal")
            for key, value in (
                    ("connection_wave_enabled", False),
                    ("connection_wave_play_on", "windows_sign_in"),
                    ("connection_wave_duration", "short"),
                    ("connection_wave_origin", "center"),
                    ("connection_wave_monitors", "cursor"),
                    ("connection_wave_sound", True),
                    ("connection_wave_status_text", True)):
                body = json.dumps({"key": key, "value": value}).encode()
                status, _ = h.post(
                    "/api/settings", body, token=h.server.token)
                self.assertEqual(status, 204, key)
                self.assertEqual(h.app.settings.get(key), value, key)
            for key, value in (("connection_wave_play_on", "background"),
                               ("connection_wave_duration", 900),
                               ("connection_wave_enabled", "yes")):
                body = json.dumps({"key": key, "value": value}).encode()
                status, _ = h.post(
                    "/api/settings", body, token=h.server.token)
                self.assertEqual(status, 400, key)

    def test_settings_api_rejects_unavailable_wake_word_and_invalid_persona(self):
        with ServerHarness() as h:
            for key, value in (("voice_input_mode", "wake_word"),
                               ("persona_prompt", ""),
                               ("power_commands_enabled", "yes")):
                body = json.dumps({"key": key, "value": value}).encode()
                status, _ = h.post(
                    "/api/settings", body, token=h.server.token)
                self.assertEqual(status, 400, key)

    def test_test_voice_endpoint_speaks_fixed_local_phrase(self):
        with ServerHarness() as h:
            status, _ = h.post(
                "/api/test_voice", b"{}", token=h.server.token)
            self.assertEqual(status, 204)
            h.app.tts.say.assert_called_once_with(
                "Hola, soy Aura. ¿Se escucha bien mi voz?")

    def test_test_voice_endpoint_requires_token(self):
        with ServerHarness() as h:
            status, _ = h.post("/api/test_voice", b"{}")
            self.assertEqual(status, 403)
            h.app.tts.say.assert_not_called()

    def test_integration_status_never_returns_secret(self):
        with ServerHarness() as h:
            h.app.settings.set("integrations", {
                "notion": True, "notion_data_source_id": "source-id",
                "ticktick": False, "ticktick_project_id": "",
            })
            h.app.secrets.set_integration_secret("notion", "secret-notion-token")
            status, _, body = h.get("/api/integrations")
            self.assertEqual(status, 200)
            data = json.loads(body)
            self.assertTrue(data["providers"]["notion"]["connected"])
            self.assertNotIn(b"secret-notion-token", body)

    def test_save_and_delete_integration_credentials(self):
        with ServerHarness() as h:
            body = json.dumps({
                "integration": "notion", "action": "save",
                "token": "secret-notion-token", "target_id": "source-id",
            }).encode()
            status, response = h.post(
                "/api/integrations", body, token=h.server.token)
            self.assertEqual(status, 200)
            self.assertNotIn(b"secret-notion-token", response)
            self.assertEqual(
                h.app.secrets.get_integration_secret("notion"),
                "secret-notion-token")
            self.assertEqual(
                h.app.settings.get("integrations")["notion_data_source_id"],
                "source-id")

            body = json.dumps({
                "integration": "notion", "action": "delete",
            }).encode()
            status, response = h.post(
                "/api/integrations", body, token=h.server.token)
            self.assertEqual(status, 200)
            self.assertIsNone(h.app.secrets.get_integration_secret("notion"))
            self.assertFalse(
                json.loads(response)["providers"]["notion"]["connected"])

    def test_integration_post_requires_boot_token_and_target(self):
        with ServerHarness() as h:
            body = json.dumps({
                "integration": "notion", "token": "token-long-enough",
                "target_id": "source-id",
            }).encode()
            status, _ = h.post("/api/integrations", body)
            self.assertEqual(status, 403)
            body = json.dumps({
                "integration": "notion", "token": "token-long-enough",
            }).encode()
            status, response = h.post(
                "/api/integrations", body, token=h.server.token)
            self.assertEqual(status, 400)
            self.assertIn(b"requerido", response)

    def test_integration_test_and_sync_routes(self):
        with ServerHarness() as h:
            h.app.integration_sync.validate.return_value = None
            body = json.dumps({
                "integration": "ticktick", "action": "test",
            }).encode()
            status, response = h.post(
                "/api/integrations", body, token=h.server.token)
            self.assertEqual(status, 200)
            self.assertTrue(json.loads(response)["ok"])
            h.app.integration_sync.validate.assert_called_once_with("ticktick")

            body = json.dumps({"action": "sync"}).encode()
            status, response = h.post(
                "/api/integrations", body, token=h.server.token)
            self.assertEqual(status, 202)
            self.assertTrue(json.loads(response)["ok"])

    def test_oauth_configuration_and_callback_keep_secrets_private(self):
        with ServerHarness() as h:
            body = json.dumps({
                "integration": "ticktick", "action": "configure_oauth",
                "client_id": "ticktick-client",
                "client_secret": "ticktick-secret-long",
            }).encode()
            status, response = h.post(
                "/api/integrations", body, token=h.server.token)
            self.assertEqual(status, 200)
            self.assertNotIn(b"ticktick-secret-long", response)
            status, _, response = h.get("/api/integrations")
            providers = json.loads(response)["providers"]
            self.assertTrue(providers["ticktick"]["oauth_ready"])
            self.assertIn(
                f"localhost:{h.port}/oauth/callback/ticktick",
                providers["ticktick"]["redirect_uri"])
            self.assertNotIn(b"ticktick-client", response)

            body = json.dumps({
                "integration": "ticktick", "action": "oauth_start",
            }).encode()
            with mock.patch.object(
                    webserver_mod.webbrowser, "open", return_value=True) as open_browser:
                status, response = h.post(
                    "/api/integrations", body, token=h.server.token)
            self.assertEqual(status, 200)
            self.assertTrue(json.loads(response)["waiting"])
            authorize_url = open_browser.call_args.args[0]
            self.assertIn("ticktick.com/oauth/authorize", authorize_url)
            state = next(iter(h.server._oauth_flows))

            with mock.patch(
                    "aura.integration_oauth.exchange_code",
                    return_value={"access_token": "private-access-token"}):
                status, _, _ = h.get(
                    "/oauth/callback/ticktick?" + urlencode({
                        "code": "authorization-code", "state": "wrong-state"}))
                self.assertEqual(status, 400)
                self.assertTrue(h.server.oauth_is_pending("ticktick"))
                status, _, response = h.get(
                    "/oauth/callback/ticktick?" + urlencode({
                        "code": "authorization-code", "state": state}))
            self.assertEqual(status, 200)
            self.assertIn(b"Conexi", response)
            self.assertNotIn(b"private-access-token", response)
            self.assertEqual(
                h.app.secrets.get_integration_secret("ticktick"),
                "private-access-token")
            self.assertTrue(
                h.app.settings.get("integrations")["ticktick"])

            status, _, _ = h.get(
                "/oauth/callback/ticktick?" + urlencode({
                    "code": "authorization-code", "state": state}))
            self.assertEqual(status, 400)

    def test_ui_is_a_bar_not_a_window(self):
        """La barra: sin marco (lo hace el proceso), sin menú lateral viejo
        y con /settings como puerta de los ajustes."""
        with ServerHarness() as h:
            _, _, html = h.get("/")
            self.assertIn(b"settings-view", html)
            self.assertNotIn(b'class="scrim"', html)
            self.assertNotIn(b'class="drawer"', html)

            _, _, css = h.get("/style.css")
            self.assertIn(b".settings", css)
            self.assertNotIn(b".drawer {", css)

            _, _, js = h.get("/app.js")
            self.assertIn(b"/settings", js)        # comando de ajustes
            self.assertIn(b"/api/window", js)      # esconder / no tapar
            self.assertIn(b'"size"', js)           # pide el alto exacto
            self.assertNotIn(b"resizeTo", js)      # el proceso es quien mide
            self.assertNotIn(b"moveTo", js)        # y quien centra

    def test_settings_let_you_paste_the_ai_key(self):
        """La clave de IA se pega en Ajustes: campo password + guardar/borrar."""
        with ServerHarness() as h:
            _, _, html = h.get("/")
            for needle in (b"brain-provider", b"brain-key", b"brain-save",
                           b"brain-forget", b"brain-test",
                           b'type="password"'):
                self.assertIn(needle, html)

            _, _, js = h.get("/app.js")
            self.assertIn(b"/api/api_key", js)     # mismo camino que el chat
            self.assertIn(b"delete: true", js)     # borrar de verdad


class PostSecurityAndRoutingTests(unittest.TestCase):
    def test_send_without_token_rejected(self):
        with ServerHarness() as h:
            status, _ = h.post("/api/send", json.dumps({"text": "hi"}).encode())
            self.assertEqual(status, 403)
            self.assertEqual(h.app.sent, [])

    def test_bad_token_rejected(self):
        with ServerHarness() as h:
            status, _ = h.post("/api/send",
                               json.dumps({"text": "hi"}).encode(),
                               token="not-it")
            self.assertEqual(status, 403)

    def test_send_with_token_reaches_deliver(self):
        with ServerHarness() as h:
            status, _ = h.post("/api/send",
                               json.dumps({"text": "agrega gym"}).encode(),
                               token=h.server.token)
            self.assertEqual(status, 204)
            self.assertEqual(h.app.sent, ["agrega gym"])

    def test_empty_and_oversized_text_rejected(self):
        with ServerHarness() as h:
            token = h.server.token
            status, _ = h.post("/api/send",
                               json.dumps({"text": "   "}).encode(),
                               token=token)
            self.assertEqual(status, 400)
            status, _ = h.post("/api/send",
                               json.dumps({"text": "x" * 5000}).encode(),
                               token=token)
            self.assertEqual(status, 400)
            self.assertEqual(h.app.sent, [])

    def test_malformed_json_is_400_not_500(self):
        with ServerHarness() as h:
            status, _ = h.post("/api/send", b"{not json",
                               token=h.server.token)
            self.assertEqual(status, 400)
            self.assertEqual(h.app.sent, [])

    def test_voice_stop_routes(self):
        with ServerHarness() as h:
            status, _ = h.post("/api/voice_stop", b"{}",
                               token=h.server.token)
            self.assertEqual(status, 204)
            self.assertEqual(h.app.stops, 1)

    def test_window_route_requires_token(self):
        with ServerHarness() as h:
            status, _ = h.post("/api/window", b'{"action": "hide"}')
            self.assertEqual(status, 403)

    def test_window_route_reaches_bridge(self):
        with ServerHarness() as h:
            seen = []
            h.bridge.window_action = lambda *a, **k: seen.append((a, k))
            status, _ = h.post("/api/window",
                               json.dumps({"action": "size", "height": 96,
                                           "anchor": "center"}).encode(),
                               token=h.server.token)
            self.assertEqual(status, 204)
            self.assertEqual(seen, [(("size",),
                                     {"height": 96, "anchor": "center"})])


class ApiKeyRouteTests(unittest.TestCase):
    """La clave de IA también se guarda desde el panel de ajustes.

    Es el mismo camino que el comando de chat: la clave va al Credential
    Manager (fake aquí) y de vuelta solo salen booleanos, nunca el valor.
    """

    def _post(self, h, payload, token=True):
        return h.post("/api/api_key", json.dumps(payload).encode(),
                      token=h.server.token if token else None)

    def test_save_requires_token(self):
        with ServerHarness() as h:
            status, _ = self._post(h, {"provider": "groq",
                                       "key": "gsk_12345678"}, token=False)
            self.assertEqual(status, 403)
            self.assertIsNone(h.app.secrets.keys["groq"])

    def test_save_stores_the_trimmed_key_and_answers_booleans(self):
        with ServerHarness() as h:
            status, body = self._post(h, {"provider": "groq",
                                          "key": "  gsk_secreta_1234  "})
            self.assertEqual(status, 200)
            data = json.loads(body)
            self.assertTrue(data["providers"]["groq"])
            self.assertFalse(data["providers"]["openrouter"])
            self.assertEqual(h.app.secrets.keys["groq"], "gsk_secreta_1234")
            self.assertNotIn(b"gsk_secreta_1234", body)   # la clave no vuelve

    def test_short_or_empty_key_is_400(self):
        with ServerHarness() as h:
            for key in ("", "   ", "abc"):
                status, _ = self._post(h, {"provider": "groq", "key": key})
                self.assertEqual(status, 400, repr(key))
            self.assertIsNone(h.app.secrets.keys["groq"])

    def test_unknown_provider_is_400(self):
        with ServerHarness() as h:
            status, _ = self._post(h, {"provider": "openai",
                                       "key": "sk_12345678"})
            self.assertEqual(status, 400)

    def test_delete_removes_the_key(self):
        with ServerHarness() as h:
            h.app.secrets.keys["groq"] = "gsk_12345678"
            status, body = self._post(h, {"provider": "groq", "delete": True})
            self.assertEqual(status, 200)
            data = json.loads(body)
            self.assertFalse(data["providers"]["groq"])
            self.assertTrue(data["removed"])
            self.assertEqual(h.app.secrets.deleted, ["groq"])

    def test_delete_when_there_was_none_is_honest(self):
        with ServerHarness() as h:
            status, body = self._post(h, {"provider": "openrouter",
                                          "delete": True})
            self.assertEqual(status, 200)
            self.assertFalse(json.loads(body)["removed"])

    def test_key_never_leaks_in_state_nor_status(self):
        with ServerHarness() as h:
            h.app.secrets.keys["groq"] = "gsk_muy_secreta_999"
            _, _, state = h.get("/api/state")
            _, _, status = h.get("/api/api_key")
            self.assertNotIn(b"gsk_muy_secreta_999", state)
            self.assertNotIn(b"gsk_muy_secreta_999", status)
            self.assertTrue(json.loads(status)["providers"]["groq"])


@unittest.skipUnless(sys.platform == "win32", "Win32 only")
class BroadcastAndBridgeTests(unittest.TestCase):
    def test_broadcast_delivers_to_registered_client(self):
        broadcast = Broadcast()
        client_id, client_queue = broadcast.register()
        broadcast.send("msg", {"role": "aura", "text": "hey"})
        event, data = client_queue.get(timeout=2)
        self.assertEqual(event, "msg")
        self.assertIn("hey", data)
        broadcast.unregister(client_id)
        self.assertFalse(broadcast.has_clients())

    def test_send_without_clients_is_safe(self):
        Broadcast().send("msg", {"a": 1})   # no subscribers, no boom

    def test_open_or_wake_opens_the_browser(self):
        """'Abrir chat' ya NO lanza WebView2: abre el navegador default.
        Se hace en el worker (post), nunca en el hilo que llama."""
        app = FakeApp()
        app.window = types.SimpleNamespace(
            server=types.SimpleNamespace(bound_port=9123))
        app.tray = types.SimpleNamespace(notify=lambda *a, **k: None)
        opened = []
        bridge = WebBridge(app, Broadcast())
        self.addCleanup(bridge.shutdown)
        with mock.patch.object(webserver_mod.webbrowser, "open",
                               lambda url, new=0: opened.append(url)):
            bridge.open_or_wake()
        self.assertEqual(opened, ["http://127.0.0.1:9123/"])

    def test_open_or_wake_notifies_when_the_browser_fails(self):
        app = FakeApp()
        app.window = types.SimpleNamespace(
            server=types.SimpleNamespace(bound_port=9123))
        notified = []
        app.tray = types.SimpleNamespace(
            notify=lambda text: notified.append(text))
        bridge = WebBridge(app, Broadcast())
        self.addCleanup(bridge.shutdown)

        def boom(url, new=0):
            raise RuntimeError("no browser")

        with mock.patch.object(webserver_mod.webbrowser, "open", boom):
            bridge.open_or_wake()
        self.assertTrue(notified)          # aviso honesto, sin callar

    def test_window_action_is_a_documented_no_op(self):
        """Sin ventana WebView2 las ordenes del UI se aceptan y descartan."""
        bridge = WebBridge(FakeApp(), Broadcast())
        self.addCleanup(bridge.shutdown)
        bridge.window_action("front")
        bridge.window_action("size", height=999)

    def test_bridge_append_broadcasts(self):
        harness = ServerHarness().__enter__()
        try:
            _id, client_queue = harness.broadcast.register()
            harness.bridge.append("aura", "vamos")
            event, data = client_queue.get(timeout=2)
            self.assertEqual(event, "msg")
            self.assertIn("vamos", data)
            harness.broadcast.unregister(_id)
        finally:
            harness.server.shutdown()
            harness.server.server_close()
            harness.bridge.shutdown()

    def test_bridge_post_runs_actions_in_order(self):
        harness = ServerHarness().__enter__()
        try:
            order = []
            harness.bridge.post(lambda: order.append(1))
            harness.bridge.post(lambda: order.append(2))
            harness.bridge.post(lambda: order.append(3))
        finally:
            harness.server.shutdown()
            harness.server.server_close()
            harness.bridge.shutdown()
        self.assertEqual(order, [1, 2, 3])

    def test_bridge_survives_failing_action(self):
        harness = ServerHarness().__enter__()
        try:
            def boom():
                raise RuntimeError("x")
            harness.bridge.post(boom)
            result = []
            harness.bridge.post(lambda: result.append("still alive"))
        finally:
            harness.server.shutdown()
            harness.server.server_close()
            harness.bridge.shutdown()
        self.assertEqual(result, ["still alive"])

    def test_bridge_speaking_event(self):
        harness = ServerHarness().__enter__()
        try:
            _id, q = harness.broadcast.register()
            harness.bridge.speaking(True)
            harness.bridge.set_status("line")
            events = [q.get(timeout=2)[0], q.get(timeout=2)[0]]
            self.assertIn("speaking", events)
            self.assertIn("status", events)
            harness.broadcast.unregister(_id)
        finally:
            harness.server.shutdown()
            harness.server.server_close()
            harness.bridge.shutdown()


class OpenWindowTests(unittest.TestCase):
    """El 'Abrir chat' es el navegador del usuario: sin proceso satelite."""

    def _bridge(self, port):
        app = FakeApp()
        app.window = types.SimpleNamespace(
            server=types.SimpleNamespace(bound_port=port))
        app.tray = types.SimpleNamespace(notify=lambda *_: None)
        bridge = WebBridge(app, Broadcast())
        self.addCleanup(bridge.shutdown)
        return app, bridge

    def test_base_url_uses_bound_port(self):
        _app, bridge = self._bridge(9123)
        self.assertEqual(bridge._base_url(), "http://127.0.0.1:9123/")

    def test_base_url_falls_back_without_server(self):
        bridge = WebBridge(FakeApp(), Broadcast())
        self.addCleanup(bridge.shutdown)
        self.assertEqual(bridge._base_url(),
                         f"http://127.0.0.1:{DEFAULT_PORT}/")

    def test_shutdown_stops_the_ui_executor(self):
        """shutdown vacia la cola de acciones y se va sin procesos extra."""
        _app, bridge = self._bridge(9123)
        order = []
        bridge.post(lambda: order.append(1))
        bridge.shutdown()
        self.assertEqual(order, [1])       # procesado antes de terminar


class RealDatabaseStateTests(unittest.TestCase):
    """Regression: the old Tk history only read role/text, so a missing
    `ts` in the SQL slipped through; /api/state exposes it to real clients."""

    def test_state_serves_real_rows_with_timestamps(self):
        import tempfile
        from pathlib import Path

        from aura import config as config_mod
        from aura.db import Database

        tmp = tempfile.TemporaryDirectory()
        config_mod.set_data_dir_for_tests(Path(tmp.name))
        try:
            database = Database(config_mod.db_path())
            database.add_message("aura", "hola con ts")
            rows = database.recent_messages(limit=5)
            self.assertIn("ts", rows[0].keys())       # regression core

            app = FakeApp()
            app.db = database
            server = WebServer(WebBridge(app, Broadcast()), port=0)
            thread = threading.Thread(target=server.serve_forever,
                                      kwargs={"poll_interval": 0.05},
                                      daemon=True)
            thread.start()
            try:
                conn = http.client.HTTPConnection(
                    "127.0.0.1", server.server_address[1], timeout=5)
                conn.request("GET", "/api/state")
                resp = conn.getresponse()
                data = json.loads(resp.read())
                self.assertEqual(data["messages"][0]["text"], "hola con ts")
                self.assertGreater(data["messages"][0]["ts"], 0)
            finally:
                server.shutdown()
                server.server_close()
                config_mod.set_data_dir_for_tests(None)
                database.close()
        finally:
            tmp.cleanup()


class SseStreamTests(unittest.TestCase):
    def test_stream_hands_over_a_live_broadcast(self):
        with ServerHarness() as h:
            conn = http.client.HTTPConnection("127.0.0.1", h.port, timeout=8)
            conn.request("GET", "/api/stream")
            resp = conn.getresponse()
            self.assertEqual(resp.status, 200)
            self.assertIn("text/event-stream",
                          resp.getheader("Content-Type"))
            # hello frame first
            chunk = b""
            while b"event: hello" not in chunk:
                chunk += resp.read1(256)
            # then a live push from the process side
            h.bridge.append("aura", "vive")
            got = b""
            while b"vive" not in got:
                got += resp.read1(256)
            self.assertIn(b"event: msg", got)
            conn.close()


if __name__ == "__main__":
    unittest.main()
