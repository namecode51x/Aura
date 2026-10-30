"""Puente AURA <-> OpenJarvis: motor, agente, tools, skills y permisos.

Todo corre con transporte falso: no se gasta ni una llamada real ni se necesita
clave. Los tests que dependen del framework vendorizado se saltan si falta.
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

from aura import config

VENDOR = Path(__file__).resolve().parents[1] / "vendor" / "openjarvis"
HAS_VENDOR = (VENDOR / "src" / "openjarvis" / "__init__.py").is_file()
if HAS_VENDOR:
    # Mismo bootstrap que hace aura.jarvis.bridge al cargar el framework.
    _SRC = str(VENDOR / "src")
    if _SRC not in sys.path:
        sys.path.insert(0, _SRC)


class FakeSecrets:
    def __init__(self, keys=None):
        # Ojo: keys={} significa "sin claves", no "usa el default".
        self.keys = dict({"groq": "test-key"} if keys is None else keys)

    def get_key(self, provider):
        return self.keys.get(provider)


class FakeResponse:
    def __init__(self, data, status_code=200):
        self._data = data
        self.status_code = status_code

    @property
    def text(self):
        return json.dumps(self._data)

    def json(self):
        return self._data


def completion(content="", tool_calls=None, finish_reason="stop"):
    message = {"content": content}
    if tool_calls:
        message["tool_calls"] = [
            {
                "id": call[0],
                "type": "function",
                "function": {"name": call[1], "arguments": call[2]},
            }
            for call in tool_calls
        ]
    return FakeResponse({
        "choices": [{"message": message, "finish_reason": finish_reason}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5},
        "model": "test-model",
    })


@unittest.skipUnless(HAS_VENDOR, "falta vendor/openjarvis")
class EngineTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        config.set_data_dir_for_tests(Path(self._tmp.name))

    def tearDown(self):
        config.set_data_dir_for_tests(None)
        self._tmp.cleanup()

    def test_generate_parses_tool_calls_and_usage(self):
        from aura.jarvis import engine as engine_mod
        from openjarvis.core.types import Message, Role

        captured = {}

        def transport(url, headers=None, json=None, timeout=None):
            captured["url"] = url
            captured["payload"] = json
            captured["headers"] = headers
            return completion(
                tool_calls=[("call_9", "aura_system", '{"x": 1}')],
                finish_reason="tool_calls",
            )

        engine_mod.configure_engine(
            lambda pid: "test-key" if pid == "groq" else None, {}, transport)
        motor = engine_mod.AuraCloudEngine()
        result = motor.generate(
            [Message(role=Role.USER, content="hola")],
            model="openai/gpt-oss-120b",
            tools=[{"type": "function",
                    "function": {"name": "aura_system", "parameters": {}}}],
        )
        self.assertIn("groq", captured["url"])
        self.assertEqual(captured["payload"]["model"], "openai/gpt-oss-120b")
        self.assertIn("tools", captured["payload"])
        self.assertEqual(result["tool_calls"][0]["name"], "aura_system")
        self.assertEqual(result["usage"]["prompt_tokens"], 10)

    def test_provider_prefix_routes_to_openrouter(self):
        from aura.jarvis import engine as engine_mod
        from openjarvis.core.types import Message, Role

        captured = {}

        def transport(url, headers=None, json=None, timeout=None):
            captured["url"] = url
            return completion(content="ok")

        engine_mod.configure_engine(
            lambda pid: "or-key" if pid == "openrouter" else None, {}, transport)
        motor = engine_mod.AuraCloudEngine()
        motor.generate([Message(role=Role.USER, content="hola")],
                       model="openrouter:openai/gpt-4o-mini")
        self.assertIn("openrouter.ai", captured["url"])

    def test_auth_error_is_honest(self):
        from aura.jarvis import engine as engine_mod
        from openjarvis.core.types import Message, Role

        engine_mod.configure_engine(
            lambda pid: "bad", {}, lambda *a, **k: FakeResponse({}, 401))
        motor = engine_mod.AuraCloudEngine()
        with self.assertRaises(Exception) as ctx:
            motor.generate([Message(role=Role.USER, content="hola")],
                           model="openai/gpt-oss-120b")
        self.assertIn("clave", str(ctx.exception).lower())

    def test_no_key_reports_clearly(self):
        from aura.jarvis import engine as engine_mod
        from openjarvis.core.types import Message, Role

        engine_mod.configure_engine(lambda pid: None, {}, None)
        motor = engine_mod.AuraCloudEngine()
        with self.assertRaises(Exception) as ctx:
            motor.generate([Message(role=Role.USER, content="hola")],
                           model="openai/gpt-oss-120b")
        self.assertIn("clave", str(ctx.exception).lower())


@unittest.skipUnless(HAS_VENDOR, "falta vendor/openjarvis")
class BridgeTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        config.set_data_dir_for_tests(Path(self._tmp.name))
        self.calls = []
        self._bridges = []

    def tearDown(self):
        for bridge in self._bridges:
            try:
                bridge.close()
            except Exception:
                pass
        config.set_data_dir_for_tests(None)
        self._tmp.cleanup()

    def _bridge(self, replies, keys=None, settings=None):
        from aura.jarvis.bridge import JarvisBridge

        queue = list(replies)

        def transport(url, headers=None, json=None, timeout=None):
            self.calls.append(json)
            if queue:
                return queue.pop(0)
            return completion(content="fin")

        bridge = JarvisBridge(
            settings=settings or {"grants": {}},
            secrets=FakeSecrets(keys),
            transport=transport,
        )
        self._bridges.append(bridge)
        return bridge

    def test_status_and_catalogs(self):
        bridge = self._bridge([completion(content="hola")])
        info = bridge.status()
        self.assertTrue(info["available"], info["error"])
        self.assertGreaterEqual(info["skills"], 10)
        self.assertGreaterEqual(info["tools"], 10)
        self.assertIn("groq", info["providers"])
        self.assertTrue(bridge.list_agents())
        self.assertIn("orchestrator",
                      [a["name"] for a in bridge.list_agents()])
        self.assertIn("Skills disponibles", bridge.describe_skills())
        self.assertIn("Agentes", bridge.describe_agents())
        self.assertIn("Estado de Jarvis", bridge.describe_status())

    def test_agent_run_returns_content(self):
        bridge = self._bridge([completion(content="Listo, hecho.")])
        run = bridge.run_agent("haz algo", "orchestrator")
        self.assertTrue(run.ok, run.error)
        self.assertEqual(run.content, "Listo, hecho.")
        self.assertEqual(self.calls[0]["model"], "openai/gpt-oss-120b")

    def test_agent_uses_native_tool_and_reports_it(self):
        bridge = self._bridge([
            completion(tool_calls=[("call_1", "aura_system", "{}")],
                       finish_reason="tool_calls"),
            completion(content="Son las 10:30."),
        ])
        run = bridge.run_agent("qué hora es", "orchestrator")
        self.assertTrue(run.ok, run.error)
        self.assertIn("aura_system", run.tools_used)
        # el resultado real del tool viajó al modelo
        tool_messages = [m for m in self.calls[1]["messages"]
                         if m.get("role") == "tool"]
        self.assertTrue(tool_messages)
        self.assertIn("Fecha local", tool_messages[0]["content"])

    def test_research_and_alternate_agents(self):
        bridge = self._bridge([
            completion(content="informe con fuentes"),
            completion(content="react ok"),
            completion(content="research ok"),
        ])
        for agent in ("deep_research", "native_react"):
            run = bridge.run_agent("tema de prueba", agent)
            self.assertTrue(run.ok, run.error)
        run = bridge.research("baterías de sodio")
        self.assertTrue(run.ok, run.error)
        # el pedido de research incluye instrucción de fuentes verificables
        sent = " ".join(
            str(m.get("content") or "")
            for m in self.calls[-1]["messages"]
            if isinstance(m, dict)
        )
        self.assertIn("fuentes verificables", sent)

    def test_agent_without_key_is_honest(self):
        from tests.support import without_env_keys

        bridge = self._bridge([], keys={})
        with without_env_keys():
            run = bridge.run_agent("haz algo", "orchestrator")
        self.assertFalse(run.ok)
        self.assertIn("clave", run.error.lower())

    def test_permissions_gate_tools(self):
        bridge = self._bridge([completion(content="ok")],
                              settings={"grants": {}})
        names = bridge._tool_names()
        self.assertNotIn("shell_exec", names)
        self.assertNotIn("file_write", names)

        bridge._settings = {
            "grants": {"jarvis_shell": True, "jarvis_files": True}}
        names = bridge._tool_names()
        self.assertIn("shell_exec", names)
        self.assertIn("file_write", names)

    def test_skill_catalog_and_execution(self):
        bridge = self._bridge([completion(content="ok")])
        names = [s["name"] for s in bridge.list_skills()]
        self.assertIn("web-summarize", names)
        # email-draft usa solo 'think' (no red, no modelo): ejecuta offline.
        run = bridge.run_skill(
            "email-draft",
            {"intent": "pedir vacaciones", "recipient": "jefe",
             "context": "una semana"},
        )
        self.assertTrue(run.ok, run.error)
        self.assertIn("vacaciones", run.content)
        self.assertIn("think", run.tools_used)

    def test_unknown_skill_is_honest(self):
        bridge = self._bridge([completion(content="ok")])
        run = bridge.run_skill("no-existe", {})
        self.assertFalse(run.ok)
        self.assertTrue(run.error)

    def test_index_missing_path_is_honest(self):
        bridge = self._bridge([completion(content="ok")])
        run = bridge.index_path("D:\\ruta\\que\\no\\existe\\aura-test")
        self.assertFalse(run.ok)
        self.assertIn("No existe", run.error)


class VendorMissingTests(unittest.TestCase):
    def test_missing_vendor_explains_how_to_fix(self):
        from aura.jarvis.bridge import JarvisBridge

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            config.set_data_dir_for_tests(Path(tmp))
            bridge = JarvisBridge(
                settings={"grants": {}},
                secrets=FakeSecrets(),
                vendor=Path(tmp) / "nope",
            )
            self.assertFalse(bridge.ensure())
            self.assertIn("vendor", bridge._error.lower())
            self.assertFalse(bridge.status()["available"])
            config.set_data_dir_for_tests(None)


if __name__ == "__main__":
    unittest.main()
