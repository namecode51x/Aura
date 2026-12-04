"""Tests for continuous 4-layer memory, rolling session state, and model routing."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from aura import config, memory
from aura.app import AuraApp
from aura.brain import Brain
from aura.conversation import ConversationMemory
from aura.db import Database
from aura.llm import LLMClient, LLMError, PROVIDERS
from aura.secrets import SecretStore


class FakeKeyring:
    def __init__(self, store=None):
        self.store = dict(store or {})

    def get_password(self, _service, user):
        return self.store.get(user)

    def set_password(self, _service, user, value):
        self.store[user] = value

    def delete_password(self, _service, user):
        self.store.pop(user, None)


class FakeSettings:
    def __init__(self, values=None):
        self.values = dict(values or {})

    def get(self, key, default=None):
        return self.values.get(key, default)


class ConversationContinuityTests(unittest.TestCase):
    def test_preserves_multiline_updates_assistant_and_tracks_eviction(self):
        conv = ConversationMemory(max_turns=2, max_message_chars=500,
                                  max_history_chars=2000)
        conv.add_exchange("uno", "primera\nlinea dos")
        self.assertTrue(conv.update_last_assistant("linea 1\nlinea 2"))
        self.assertEqual(conv.messages()[-1]["content"], "linea 1\nlinea 2")
        conv.add_exchange("dos", "resp dos")
        conv.add_exchange("tres", "resp tres")
        evicted = conv.pop_evicted()
        self.assertEqual(len(evicted), 2)
        self.assertEqual(evicted[0]["content"], "uno")
        self.assertEqual(conv.pop_evicted(), [])

        conv.configure(max_turns=1)
        self.assertEqual(len(conv), 2)
        self.assertEqual(len(conv.pop_evicted()), 2)


class ModelSelectionTests(unittest.TestCase):
    def test_honors_llm_settings_provider_and_per_provider_models(self):
        calls = []

        class OKResp:
            status_code = 200

            def json(self):
                return {"choices": [{"message": {"content": "ok"}}]}

        def transport(url, headers=None, json=None, timeout=None):
            calls.append((url, json))
            return OKResp()

        ring = FakeKeyring({"groq": "gsk_123456", "openrouter": "or_123456"})
        settings = FakeSettings({
            "llm": {
                "provider": "openrouter",
                "groq_model": "llama-3.3-70b-versatile",
                "openrouter_model": "qwen/qwen-2.5-72b-instruct",
            }
        })
        client = LLMClient(SecretStore(service="AURA", backend=ring),
                           settings=settings, transport=transport)
        self.assertEqual(client.configured_providers(), ["openrouter", "groq"])
        text, meta = client.chat([{"role": "user", "content": "hola"}])
        self.assertEqual(text, "ok")
        self.assertEqual(meta["provider"], "openrouter")
        self.assertEqual(calls[0][1]["model"], "qwen/qwen-2.5-72b-instruct")
        self.assertEqual(client.active_model("groq"), "llama-3.3-70b-versatile")

    def test_browser_search_automatically_uses_groq_search_model(self):
        payloads = []

        class SseResp:
            status_code = 200

            def iter_lines(self, decode_unicode=False):
                yield b'data: {"choices":[{"delta":{"content":"resultado"}}]}'
                yield b"data: [DONE]"

            def close(self):
                pass

        def transport(url, headers=None, json=None, timeout=None, stream=False):
            payloads.append(json)
            return SseResp()

        ring = FakeKeyring({"groq": "gsk_123456"})
        settings = FakeSettings({
            "llm": {"provider": "groq", "groq_model": "llama-3.3-70b-versatile"}
        })
        client = LLMClient(SecretStore(service="AURA", backend=ring),
                           settings=settings, transport=transport)
        text = "".join(client.streamer(
            [{"role": "user", "content": "busca algo"}], browser_search=True))
        self.assertEqual(text, "resultado")
        self.assertEqual(payloads[0]["model"], PROVIDERS["groq"].search_model)
        self.assertEqual(payloads[0]["tools"], [{"type": "browser_search"}])


class RollingSessionMemoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        config.set_data_dir_for_tests(Path(self.tmp.name))
        self.db = Database(config.db_path())
        self.mem = memory.MemoryStore(self.db)

    def tearDown(self):
        self.db.close()
        config.set_data_dir_for_tests(None)
        self.tmp.cleanup()

    def test_daily_summary_preserves_initial_anchor_lines(self):
        self.db.add_message("user", "Tema inicial: arquitectura de pagos Stripe")
        self.db.add_message("aura", "Perfecto, revisemos Stripe y webhooks.")
        for idx in range(20):
            self.db.add_message("user", f"detalle intermedio extenso {idx} " + "x" * 120)
        summary = self.db.recent_conversation_summaries(limit=1)[0]["summary"]
        self.assertIn("Stripe", summary)

    def test_structured_facts_classify_decisions_and_followups(self):
        self.assertEqual(
            memory.infer_kind("Decidimos usar PostgreSQL en el backend"),
            "decision")
        self.assertEqual(
            memory.infer_kind("Quedó pendiente revisar las pruebas de OAuth"),
            "followup")
        saved = self.mem.add_inferred_facts([
            {"kind": "decision", "content": "Usarán FastAPI para la API"},
            {"kind": "followup", "content": "Pendiente migrar el esquema"},
        ], source="charla")
        self.assertEqual(saved, 2)
        decisions = self.mem.items(kind="decision")
        followups = self.mem.items(kind="followup")
        self.assertEqual(len(decisions), 1)
        self.assertEqual(len(followups), 1)

    def test_anaphoric_followup_expands_query_and_injects_session_state(self):
        self.db.add_message("user", "Estoy migrando la base de datos a PostgreSQL")
        self.db.add_message("aura", "Buena elección para consultas complejas.")
        for idx in range(25):
            self.db.add_message("user", f"mensaje de relleno {idx}")
            self.db.add_message("aura", f"respuesta de relleno {idx}")

        self.db.upsert_session_memory(
            "Migración a PostgreSQL",
            "El usuario está migrando de SQLite a PostgreSQL y evaluando índices.",
            self.db.latest_message_id(),
        )

        class FakeLLM:
            def __init__(self):
                self.chats = []

            def has_brain(self):
                return True

            def configured_providers(self):
                return ["groq"]

            def active_model(self, _pid=None):
                return "llama-3.3-70b-versatile"

            def chat(self, messages, **_kwargs):
                self.chats.append(messages)
                return '{"action": "chat", "reply": "Seguimos con PostgreSQL.", "confidence": 0.95}', {"provider": "groq"}

        fake_llm = FakeLLM()
        brain = Brain(fake_llm, memory_store=self.mem,
                      secret_store=SecretStore(service="AURA",
                                               backend=FakeKeyring()))
        brain.remember("y cómo hago las migraciones ahí?", "Con Alembic.")
        brain.handle_fallback("y eso cómo lo aplico?")
        system = fake_llm.chats[-1][0]["content"]
        self.assertIn("<estado_conversacion_actual>", system)
        self.assertIn("Migración a PostgreSQL", system)
        self.assertIn("PostgreSQL", system)

    def test_summarize_session_parses_redacts_and_has_offline_fallback(self):
        class SummaryLLM:
            def has_brain(self):
                return True

            def chat(self, _messages, **_kwargs):
                return (
                    '{"active_topic": "Proyecto Aura", '
                    '"summary": "Definimos memoria de 4 capas. Clave gsk_secret123456.", '
                    '"facts": [{"kind": "decision", "content": "Usar SQLite local"}, '
                    '{"kind": "preference", "content": "Su clave es gsk_secret123456"}]}',
                    {"provider": "groq"})

        brain = Brain(SummaryLLM(), memory_store=self.mem,
                      secret_store=SecretStore(service="AURA",
                                               backend=FakeKeyring()))
        outcome = brain.summarize_session("", "", [
            {"role": "user", "text": "Mejoremos la memoria con SQLite local"}])
        self.assertEqual(outcome["active_topic"], "Proyecto Aura")
        self.assertNotIn("gsk_secret123456", outcome["summary"])
        self.assertEqual(len(outcome["facts"]), 1)
        self.assertEqual(outcome["facts"][0]["kind"], "decision")

        class BrokenLLM:
            def has_brain(self):
                return True

            def chat(self, *_args, **_kwargs):
                raise LLMError("network", "offline", "groq")

        offline_brain = Brain(BrokenLLM(), memory_store=self.mem,
                              secret_store=SecretStore(service="AURA",
                                                       backend=FakeKeyring()))
        fallback = offline_brain.summarize_session(
            "Tema inicial", "Resumen previo",
            [{"role": "user", "text": "Seguimos con las pruebas"}])
        self.assertEqual(fallback["active_topic"], "Tema inicial")
        self.assertIn("Seguimos con las pruebas", fallback["summary"])


class UnifiedCaptureTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        config.set_data_dir_for_tests(Path(self.tmp.name))
        self.db = Database(config.db_path())
        self.mem = memory.MemoryStore(self.db)

    def tearDown(self):
        self.db.close()
        config.set_data_dir_for_tests(None)
        self.tmp.cleanup()

    def test_flexible_agent_receives_history_and_records_outcome(self):
        app = AuraApp.__new__(AuraApp)
        app.db = self.db
        app.memory = self.mem
        app.settings = FakeSettings({"memory": {"auto_facts": False}})
        app.log = Mock()
        app._chat_message = Mock()
        app._bar_thinking = Mock()
        app._audit = Mock()
        app._facts_running = False
        app._fact_turns = 0
        app.brain = Brain(
            SimpleNamespace(has_brain=lambda: False,
                            configured_providers=lambda: []),
            memory_store=self.mem,
            secret_store=SecretStore(service="AURA", backend=FakeKeyring()),
            settings=app.settings,
        )
        app.brain.remember("hablemos del servidor web", "Claro, dime.")
        captured = {}

        def fake_run_agent_task(task, *, voice=False):
            captured["history"] = app.brain._history_for_prompt()
            return "Revisé el servidor y está activo.", "Está activo."

        app._run_agent_task = fake_run_agent_task
        app._execute_flexible_request("revisa el estado", voice=False)
        self.assertTrue(any("servidor web" in item["content"]
                            for item in captured["history"]))
        contents = [item["content"] for item in app.brain.conversation.messages()]
        self.assertIn("revisa el estado", contents)
        self.assertIn("Revisé el servidor y está activo.", contents)


if __name__ == "__main__":
    unittest.main()
