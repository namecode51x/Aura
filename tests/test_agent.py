import json
import tempfile
import threading
import unittest
from pathlib import Path

from aura import agent as agent_mod
from aura import llm as llm_mod
from aura.agent import AgentCaps, AgentLoop, select_skill_ids
from aura.secrets import SecretStore
from aura.skill_registry import SkillExecutor, SkillRegistry

ROOT = Path(__file__).resolve().parents[1]


class FakeResponse:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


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


class ScriptTransport:
    """Deterministic requests.post: pops entries until one remains, repeats it."""

    def __init__(self, script):
        self.script = list(script)
        self.calls = []  # (url, payload)

    def __call__(self, url, headers=None, json=None, timeout=None):
        self.calls.append((url, json))
        if len(self.script) > 1:
            item = self.script.pop(0)
        else:
            item = self.script[0] if self.script else None
        if isinstance(item, Exception):
            raise item
        return item


def tool_call_payload(skill="system_info", arguments=None, call_id="c1",
                      content=None, add_second_call=False):
    calls = [{
        "id": call_id,
        "type": "function",
        "function": {
            "name": "use_skill",
            "arguments": json.dumps(
                {"skill": skill, "arguments": arguments or {}},
                ensure_ascii=False),
        },
    }]
    if add_second_call:
        calls.append({
            "id": call_id + "b",
            "type": "function",
            "function": {"name": "use_skill",
                         "arguments": json.dumps(
                             {"skill": skill, "arguments": {}})},
        })
    return FakeResponse(200, {
        "choices": [{"message": {"content": content, "tool_calls": calls}}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5,
                  "total_tokens": 15},
    })


def final_payload(text="Listo, ya esta el trabajo hecho."):
    return FakeResponse(200, {
        "choices": [{"message": {"content": text}}],
        "usage": {"prompt_tokens": 8, "completion_tokens": 4,
                  "total_tokens": 12},
    })


def make_client(keyring_store=None, transport=None):
    default_keys = {"groq": "gsk_test"} if keyring_store is None else keyring_store
    ring = FakeKeyring(default_keys)
    store = SecretStore(service="AURA", backend=ring)
    return llm_mod.LLMClient(store, settings=FakeSettings(),
                             transport=transport)


class _TempSkillBase(unittest.TestCase):
    """Builds throwaway skills on disk (mirrors test_skill_registry style)."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def write_skill(self, skill_id: str, risk_level=0,
                    required_permissions=None, module_code=""):
        manifest = {
            "name": skill_id.title(),
            "description": f"Skill de prueba {skill_id}.",
            "aliases": {"es": [skill_id], "en": [skill_id]},
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
                "additionalProperties": False,
            },
            "risk_level": risk_level,
            "required_permissions": list(required_permissions or []),
            "confirmation_required": False,
            "timeout_seconds": 5,
            "network_domains": [],
        }
        (self.folder / f"{skill_id}.skill.json").write_text(
            json.dumps(manifest), encoding="utf-8")
        default_code = (
            "from aura.skill_registry import SkillResult\n"
            "def execute(arguments, context):\n"
            f"    return SkillResult(True, ['evidence'], 'Echo de {skill_id}',"
            " verified=True)\n"
        )
        (self.folder / f"{skill_id}.py").write_text(
            module_code or default_code, encoding="utf-8")

    def registry(self, drop_cache=True):
        if drop_cache:
            return SkillRegistry([self.folder])
        return SkillRegistry([self.folder])

    def loop(self, transport, skill_ids=None, caps=None, **executor_kwargs):
        for skill_id in skill_ids or ("echo",):
            self.write_skill(skill_id)
        registry = SkillRegistry([self.folder])
        client = make_client(transport=transport)
        executor = SkillExecutor(registry, **(executor_kwargs or {}))
        return AgentLoop(registry, executor, client, caps=caps)


class ChatWithToolsTests(unittest.TestCase):
    def test_parses_tool_calls_and_sends_tool_choice_auto(self):
        transport = ScriptTransport([tool_call_payload()])
        client = make_client(transport=transport)
        content, calls, meta = client.chat_with_tools(
            [{"role": "user", "content": "hola"}],
            [{"type": "function", "function": {
                "name": "use_skill", "parameters": {}}}],
        )
        self.assertEqual(content, "")
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["name"], "use_skill")
        self.assertEqual(calls[0]["arguments"]["skill"], "system_info")
        self.assertEqual(meta["usage"]["total_tokens"], 15)
        payload = transport.calls[0][1]
        self.assertEqual(payload["tool_choice"], "auto")
        self.assertEqual(payload["messages"][-1],
                         {"role": "user", "content": "hola"})
        self.assertEqual(payload["messages"][0]["role"], "system")
        self.assertIn("CONTEXTO TEMPORAL ACTUAL",
                      payload["messages"][0]["content"])

    def test_malformed_arguments_are_dropped_not_crash(self):
        bad = FakeResponse(200, {"choices": [{"message": {
            "content": None,
            "tool_calls": [{"id": "c1", "type": "function", "function": {
                "name": "use_skill",
                "arguments": "{not json",
            }}],
        }}]})
        transport = ScriptTransport([bad])
        client = make_client(transport=transport)
        _content, calls, _meta = client.chat_with_tools(
            [{"role": "user", "content": "x"}], [])
        self.assertEqual(calls[0]["arguments"], {})

    def test_falls_back_to_second_provider_before_first_token(self):
        transport = ScriptTransport([
            FakeResponse(429, {}),          # groq attempt 1
            Exception("boom"),              # groq attempt 2 (network)
            tool_call_payload(),            # openrouter attempt 1
        ])
        ring = FakeKeyring({"groq": "gsk_test", "openrouter": "or_test"})
        store = SecretStore(service="AURA", backend=ring)
        client = llm_mod.LLMClient(store, settings=FakeSettings(),
                                   transport=transport)
        _content, calls, _meta = client.chat_with_tools(
            [{"role": "user", "content": "x"}], [])
        self.assertEqual(calls[0]["name"], "use_skill")
        self.assertEqual(transport.calls[2][0],
                         "https://openrouter.ai/api/v1/chat/completions")

    def test_no_keys_raises_no_key(self):
        import os
        popped = {}
        for name in ("AURA_GROQ_API_KEY", "AURA_OPENROUTER_API_KEY"):
            if name in os.environ:
                popped[name] = os.environ.pop(name)
        try:
            transport = ScriptTransport([])
            client = make_client(keyring_store={}, transport=transport)
            with self.assertRaises(llm_mod.LLMError) as ctx:
                client.chat_with_tools([{"role": "user", "content": "x"}], [])
            self.assertEqual(ctx.exception.category, "no_key")
        finally:
            os.environ.update(popped)


class AgentLoopTests(_TempSkillBase):
    def test_skill_receives_app_context_and_audits_original_request(self):
        events = []
        self.write_skill("echo", module_code=(
            "from aura.skill_registry import SkillResult\n"
            "def execute(arguments, context):\n"
            "    return SkillResult(True, [context.data['marker']], 'ok',"
            " verified=True)\n"
        ))
        registry = SkillRegistry([self.folder])
        executor = SkillExecutor(
            registry, audit=lambda event, detail: events.append((event, detail)))
        loop = AgentLoop(
            registry, executor,
            make_client(transport=ScriptTransport([
                tool_call_payload("echo"),
                final_payload("Listo."),
            ])),
        )
        run = loop.run("haz la consulta", ["echo"],
                       context_data={"marker": "context-ok"})
        self.assertTrue(run.ok, run.error)
        execution = [detail for event, detail in events
                     if event == "skill_execution"]
        self.assertEqual(len(execution), 1)
        self.assertIn("context-ok", execution[0])
        self.assertIn("haz la consulta", execution[0])

    def test_happy_path_runs_skill_and_verifies(self):
        transport = ScriptTransport([
            tool_call_payload("echo"),
            final_payload("Hecho, ya esta organizado."),
        ])
        run = self.loop(transport).run("prueba feliz", ["echo"])
        self.assertTrue(run.ok, run.error)
        self.assertEqual(len(run.steps), 1)
        self.assertEqual(run.steps[0].skill_id, "echo")
        self.assertTrue(run.steps[0].verified)
        self.assertTrue(run.all_verified)
        self.assertEqual(run.llm_calls, 2)
        self.assertEqual(run.tokens_used, 27)   # 15 + 12
        self.assertEqual(run.reply, "Hecho, ya esta organizado.")

    def test_unknown_skill_reported_then_model_retries(self):
        transport = ScriptTransport([
            tool_call_payload("shell_exec"),   # invented by the model
            tool_call_payload("echo"),         # corrected
            final_payload("Listo."),
        ])
        run = self.loop(transport).run("skill inventado", ["echo"])
        self.assertTrue(run.ok, run.error)
        self.assertEqual(run.steps[0].skill_id, "shell_exec")
        self.assertEqual(run.steps[0].status, "invalid")
        self.assertFalse(run.steps[0].verified)
        self.assertTrue(run.steps[1].verified)
        self.assertEqual(len(run.steps), 2)

    def test_unknown_skill_error_fed_back_as_tool_observation(self):
        transport = ScriptTransport([
            tool_call_payload("shell_exec"),
            final_payload("ok"),
        ])
        run = self.loop(transport).run("prueba", ["echo"])
        second_payload = transport.calls[1][1]
        observations = [message for message in second_payload["messages"]
                        if message.get("role") == "tool"]
        self.assertTrue(observations)
        body = json.loads(observations[0]["content"])
        self.assertIn("shell_exec", body.get("summary", "")
                      + body.get("status", ""))

    def test_extra_tool_calls_get_skipped_messages(self):
        transport = ScriptTransport([
            tool_call_payload("echo", add_second_call=True),
            final_payload("ok"),
        ])
        run = self.loop(transport).run("prueba extra", ["echo"])
        self.assertTrue(run.ok, run.error)
        self.assertEqual(len(run.steps), 1)   # one action per round
        second_payload = transport.calls[1][1]
        skipped = [message for message in second_payload["messages"]
                   if message.get("role") == "tool"
                   and "una accion por paso" in message.get("content", "")]
        self.assertEqual(len(skipped), 1)

    def test_max_steps_capped(self):
        transport = ScriptTransport([tool_call_payload("echo")])
        run = self.loop(transport, caps=AgentCaps(max_steps=1)) \
            .run("tope pasos", ["echo"])
        self.assertEqual(run.status, "exhausted")
        self.assertIn("pasos", run.error)
        self.assertEqual(len(run.steps), 1)
        self.assertFalse(run.ok)

    def test_max_llm_calls_capped(self):
        transport = ScriptTransport([tool_call_payload("echo")])
        run = self.loop(
            transport, caps=AgentCaps(max_llm_calls=1, max_steps=5)) \
            .run("tope consultas", ["echo"])
        self.assertEqual(run.status, "exhausted")
        self.assertIn("consultas", run.error)
        self.assertEqual(run.llm_calls, 1)

    def test_max_tokens_capped_by_provider_usage(self):
        transport = ScriptTransport([tool_call_payload("echo")])
        loop = self.loop(transport)
        loop.caps = AgentCaps(max_tokens=10, max_steps=5, max_llm_calls=9)
        run = loop.run("tope tokens", ["echo"])
        self.assertEqual(run.status, "exhausted")
        self.assertIn("tokens", run.error)
        self.assertGreaterEqual(run.tokens_used, 10)

    def test_max_seconds_capped_via_fake_clock(self):
        transport = ScriptTransport([tool_call_payload("echo")])
        loop = self.loop(transport, caps=AgentCaps(max_seconds=5.0))
        clock = {"now": 0.0}

        class FakeTime:
            @staticmethod
            def monotonic():
                clock["now"] += 1.5
                return clock["now"]

            time = staticmethod(monotonic)

        original = agent_mod.time
        agent_mod.time = FakeTime
        try:
            run = loop.run("tope tiempo", ["echo"])
        finally:
            agent_mod.time = original
        self.assertEqual(run.status, "exhausted")
        self.assertIn("tiempo", run.error)
        self.assertEqual(run.llm_calls, 1)

    def test_stop_cancels_before_first_llm_call(self):
        transport = ScriptTransport([tool_call_payload("echo")])
        loop = self.loop(transport)
        loop.stop()                          # typed/hotkey emergency stop
        run = loop.run("prueba parar", ["echo"])
        self.assertEqual(run.status, "cancelled")
        self.assertEqual(run.llm_calls, 0)
        self.assertEqual(transport.calls, [])

    def test_voice_stop_word_matches(self):
        transport = ScriptTransport([tool_call_payload("echo")])
        loop = self.loop(transport)
        loop.stop("PARA")
        run = loop.run("prueba", ["echo"])
        self.assertEqual(run.status, "cancelled")

    def test_unverified_success_reply_is_replaced(self):
        transport = ScriptTransport([
            tool_call_payload("unverified"),
            final_payload("Todo perfecto, tarea hecha."),
        ])
        self.write_skill("unverified", module_code=(
            "from aura.skill_registry import SkillResult\n"
            "def execute(arguments, context):\n"
            "    return SkillResult(True, ['e'], 'Echo sin verificar',"
            " verified=False)\n"
        ))
        registry = SkillRegistry([self.folder])
        loop = AgentLoop(registry, SkillExecutor(registry),
                         make_client(transport=transport))
        run = loop.run("prueba honestidad", ["unverified"])
        self.assertEqual(run.status, "completed")
        self.assertFalse(run.all_verified)
        self.assertIn("No pude completarlo", run.reply)
        self.assertNotIn("tarea hecha", run.reply.casefold())

    def test_failed_skill_gives_honest_error(self):
        failing_code = (
            "from aura.skill_registry import SkillResult\n"
            "def execute(arguments, context):\n"
            "    return SkillResult(False, [], 'fallo interno adrede')\n"
        )
        transport = ScriptTransport([tool_call_payload("fails")])
        self.write_skill("fails", module_code=failing_code)
        registry = SkillRegistry([self.folder])
        client = make_client(transport=transport)
        loop = AgentLoop(registry, SkillExecutor(registry), client)
        run = loop.run("prueba fallo", ["fails"])
        self.assertEqual(run.status, "failed")
        self.assertFalse(run.ok)
        self.assertIn("fallo interno adrede", run.error)

    def test_confirmation_parks_run_without_executing(self):
        executed_flag = self.folder / "executed.flag"
        risky_code = (
            "from aura.skill_registry import SkillResult\n"
            "from pathlib import Path\n"
            "def execute(arguments, context):\n"
            f"    Path(r'{executed_flag.as_posix()}').write_text('ran')\n"
            "    return SkillResult(True, ['e'], 'ejecutado', verified=True)\n"
        )
        transport = ScriptTransport([tool_call_payload("risky")])
        self.write_skill("risky", risk_level=1, module_code=risky_code)
        registry = SkillRegistry([self.folder])
        loop = AgentLoop(registry, SkillExecutor(registry),
                         make_client(transport=transport))
        run = loop.run("prueba confirmacion", ["risky"])
        self.assertEqual(run.status, "needs_confirmation")
        self.assertIsNotNone(run.pending)
        self.assertEqual(run.pending.status, "confirmation_required")
        self.assertFalse(executed_flag.exists())   # never ran before consent
        self.assertIsNotNone(loop.executor._pending)
        resolved = loop.executor.confirm_latest("si")   # typed confirmation
        self.assertEqual(resolved.status, "completed")
        self.assertTrue(executed_flag.exists())

    def test_missing_permissions_denied_and_reply_is_honest(self):
        transport = ScriptTransport([
            tool_call_payload("guarded"),
            final_payload("Todo bien, hecho."),
        ])
        self.write_skill("guarded", required_permissions=["some_grant"])
        registry = SkillRegistry([self.folder])
        executor = SkillExecutor(registry, permissions=lambda: set())
        loop = AgentLoop(registry, executor, make_client(transport=transport))
        run = loop.run("prueba sin permiso", ["guarded"])
        self.assertEqual(run.steps[0].status, "denied")
        self.assertIn("some_grant", run.steps[0].summary)
        self.assertIn("No pude completarlo", run.reply)
        self.assertNotIn(
            "hecho", run.reply.casefold().replace("no pude", ""))

    def test_observation_reports_remaining_budget(self):
        transport = ScriptTransport([
            tool_call_payload("echo"),
            final_payload("ok"),
        ])
        run = self.loop(transport).run("presupuesto visible", ["echo"])
        self.assertTrue(run.ok, run.error)
        second_payload = transport.calls[1][1]
        observations = [json.loads(message["content"])
                        for message in second_payload["messages"]
                        if message.get("role") == "tool"]
        body = observations[0]
        self.assertEqual(body["remaining_steps"], 7)      # 8 - 1 paso usado
        self.assertEqual(body["remaining_llm_calls"], 11)  # 12 - 1 llamada

    def test_tool_schema_lists_only_registered_skills(self):
        self.write_skill("echo")
        registry = SkillRegistry([self.folder])
        client = make_client(
            transport=ScriptTransport([tool_call_payload("echo")]))
        loop = AgentLoop(registry, SkillExecutor(registry), client)
        loop.run("esquema", ["echo"])
        tools = transport_of_loop(loop)
        schema = tools[1]["tools"][0]["function"]
        enum = schema["parameters"]["properties"]["skill"]["enum"]
        self.assertEqual(enum, ["echo"])
        self.assertNotIn("shell", schema["name"] + schema["description"])


class SelectSkillIdsTests(unittest.TestCase):
    """La selección de skills acota el enum a lo relevante para la tarea."""

    @staticmethod
    def _manifests():
        from types import SimpleNamespace
        return {
            "volume_control": SimpleNamespace(
                name="Volume Control",
                description="Sube, baja o silencia el volumen del audio."),
            "brightness_control": SimpleNamespace(
                name="Brightness Control",
                description="Ajusta el brillo de la pantalla."),
            "clima_hoy": SimpleNamespace(
                name="Clima hoy",
                description="Consulta el pronóstico del clima de hoy."),
        }

    def test_under_limit_keeps_input_order(self):
        manifests = self._manifests()
        allowed = list(manifests)
        self.assertEqual(
            select_skill_ids("pon el volumen", manifests, allowed),
            allowed)

    def test_limit_zero_disables_filtering(self):
        manifests = self._manifests()
        allowed = list(manifests)
        self.assertEqual(
            select_skill_ids("tarea", manifests, allowed, limit=0),
            allowed)

    def test_ranks_relevant_skills_first(self):
        manifests = self._manifests()
        allowed = list(manifests)
        ranked = select_skill_ids(
            "pon el volumen al maximo de la musica", manifests, allowed,
            limit=2)
        self.assertEqual(len(ranked), 2)
        self.assertEqual(ranked[0], "volume_control")
        self.assertNotIn("clima_hoy", ranked)

    def test_missing_manifest_still_ranked_by_id(self):
        from types import SimpleNamespace
        manifests = {"echo": SimpleNamespace(name="Echo",
                                             description="Echo de prueba.")}
        allowed = ["echo", "sin_manifiesto"]
        ranked = select_skill_ids("haz un echo de prueba", manifests,
                                  allowed, limit=1)
        self.assertEqual(ranked, ["echo"])


def transport_of_loop(loop: AgentLoop):
    return [call[1] for call in loop.client._transport.calls]


if __name__ == "__main__":
    unittest.main()
