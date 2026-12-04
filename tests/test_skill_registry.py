import json
import tempfile
import threading
import time
import unittest
from pathlib import Path

from aura.skill_registry import (
    SkillExecutor,
    SkillRegistry,
    SkillValidationError,
    redact,
    validate_plan,
)


ROOT = Path(__file__).resolve().parents[1]
BUILTIN_SKILLS = ROOT / "aura" / "skills"


class SkillRegistryTests(unittest.TestCase):
    def test_discovery_reads_manifests_without_importing_implementations(self):
        registry = SkillRegistry()
        skills = registry.discover()
        self.assertIn("system_info", skills)
        self.assertIn("powershell_run", skills)
        self.assertIn("memory_lookup", skills)
        self.assertIn("memory_manage", skills)
        self.assertIn("memory_forget", skills)
        self.assertIn("clima_hoy", skills)
        self.assertIn("ordenar_vista", skills)
        self.assertIn("ordenar_aplicar", skills)
        self.assertIn("ordenar_deshacer", skills)
        self.assertEqual(skills["powershell_run"].risk_level, 2)
        self.assertTrue(skills["powershell_run"].confirmation_locked)
        self.assertNotIn("template", skills)
        self.assertEqual(skills["system_info"].risk_level, 0)
        self.assertEqual(skills["ordenar_vista"].risk_level, 0)
        self.assertEqual(skills["ordenar_aplicar"].risk_level, 2)
        self.assertTrue(skills["ordenar_aplicar"].confirmation_required)
        self.assertTrue(skills["ordenar_deshacer"].confirmation_required)
        self.assertNotIn("_aura_skill_system_info", __import__("sys").modules)

    def test_power_and_close_skills_require_confirmation_and_shutdown_is_not_blocked(self):
        registry = SkillRegistry()
        skills = registry.discover()
        for skill_id, args in (
                ("power_control", {"action": "shutdown"}),
                ("close_app", {"name": "Discord"}),
                ("work_session_control", {"mode": "work"})):
            with self.subTest(skill=skill_id):
                manifest = skills[skill_id]
                self.assertEqual(manifest.risk_level, 2)
                self.assertTrue(manifest.confirmation_locked)
                executor = SkillExecutor(
                    registry, confirmation_enabled=lambda _skill: False)
                outcome = executor.request(skill_id, args)
                self.assertEqual(outcome.status, "confirmation_required")
                self.assertNotEqual(outcome.status, "blocked")

    def test_planner_gets_only_explicitly_relevant_manifests(self):
        registry = SkillRegistry()
        registry.discover()
        manifests = registry.planning_manifests(["system_info"])
        self.assertEqual([item["skill"] for item in manifests], ["system_info"])
        with self.assertRaises(SkillValidationError):
            registry.planning_manifests(["system_info", "invented"])

    def test_manifest_rejects_unknown_schema_constraints(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            data = json.loads((BUILTIN_SKILLS / "system_info.skill.json")
                              .read_text(encoding="utf-8"))
            data["parameters"]["unexpected"] = True
            (folder / "sample.skill.json").write_text(json.dumps(data), encoding="utf-8")
            (folder / "sample.py").write_text("def execute(arguments, context): pass",
                                              encoding="utf-8")
            with self.assertRaises(SkillValidationError):
                SkillRegistry([folder]).discover()

    def test_plan_rejects_unknown_skills_bad_arguments_and_too_many_steps(self):
        registry = SkillRegistry([BUILTIN_SKILLS])
        empty_step = {"skill": "system_info", "arguments": {}}
        self.assertEqual(len(validate_plan({"steps": [empty_step]}, registry)), 1)
        for plan in (
            {"steps": [{"skill": "invented", "arguments": {}}]},
            {"steps": [{"skill": "system_info", "arguments": {"extra": 1}}]},
            {"steps": [empty_step] * 7},
            {"steps": [empty_step], "execute_code": "bad"},
        ):
            with self.subTest(plan=plan), self.assertRaises(SkillValidationError):
                validate_plan(plan, registry, max_steps=6)

    def test_system_info_returns_evidence(self):
        executor = SkillExecutor(SkillRegistry([BUILTIN_SKILLS]))
        outcome = executor.request("system_info", {})
        self.assertEqual(outcome.status, "completed")
        self.assertTrue(outcome.result.verified)
        self.assertTrue(outcome.result.evidence)

    def test_confirmation_is_scoped_to_latest_action_and_expires(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = _registry_with_skill(Path(tmp), tier=1)
            calls = []
            registry._modules["sample"] = _fake_module(
                execute=lambda args, context: calls.append(args) or _success()
            )
            executor = SkillExecutor(registry)
            pending = executor.request("sample", {"value": "first"})
            self.assertEqual(pending.status, "confirmation_required")
            self.assertEqual(calls, [])
            done = executor.confirm_latest("sí")
            self.assertEqual(done.status, "completed")
            self.assertEqual(calls, [{"value": "first"}])

            expired = executor.request("sample", {"value": "second"})
            with executor._lock:
                executor._pending.expires_at = time.monotonic() - 1
            result = executor.confirm_latest("sí")
            self.assertEqual(expired.status, "confirmation_required")
            self.assertEqual(result.status, "expired")
            self.assertEqual(len(calls), 1)

    def test_risk_two_requires_confirmation_and_risk_three_is_blocked(self):
        for tier, expected in ((2, "confirmation_required"), (3, "blocked")):
            with self.subTest(tier=tier), tempfile.TemporaryDirectory() as tmp:
                registry = _registry_with_skill(Path(tmp), tier=tier)
                calls = []
                registry._modules["sample"] = _fake_module(
                    execute=lambda args, context:
                    calls.append(args) or _success()
                )
                outcome = SkillExecutor(registry).request(
                    "sample", {"value": "dangerous"})
                self.assertEqual(outcome.status, expected)
                self.assertEqual(calls, [])

    def test_risk_three_with_locked_phrase_requires_both_confirmation_steps(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = _registry_with_skill(
                Path(tmp), tier=3, confirmation_locked=True,
                confirmation_phrase_template="CONFIRMO BORRAR {value}")
            calls = []
            registry._modules["sample"] = _fake_module(
                execute=lambda args, context:
                calls.append(args) or _success())
            executor = SkillExecutor(
                registry, confirmation_enabled=lambda _skill: False)
            pending = executor.request("sample", {"value": "dato"})
            self.assertEqual(pending.status, "confirmation_required")
            self.assertEqual(pending.risk_level, 3)
            self.assertEqual(
                pending.confirmation_phrase, "CONFIRMO BORRAR dato")
            second_step = executor.confirm_latest("sí")
            self.assertEqual(second_step.status, "confirmation_required")
            self.assertEqual(calls, [])
            completed = executor.confirm_latest("CONFIRMO BORRAR dato")
            self.assertEqual(completed.status, "completed")
            self.assertEqual(calls, [{"value": "dato"}])

    def test_risk_one_always_confirms_unless_user_disables_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = _registry_with_skill(Path(tmp), tier=1)
            calls = []
            registry._modules["sample"] = _fake_module(
                execute=lambda args, context: calls.append(args) or _success()
            )
            executor = SkillExecutor(
                registry, confirmation_enabled=lambda _skill: False)
            outcome = executor.request("sample", {"value": "safe"})
            self.assertEqual(outcome.status, "completed")
            self.assertEqual(calls, [{"value": "safe"}])

    def test_locked_confirmation_cannot_be_disabled(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = _registry_with_skill(Path(tmp), tier=0,
                                            confirmation_locked=True)
            calls = []
            registry._modules["sample"] = _fake_module(
                execute=lambda args, context: calls.append(args) or _success()
            )
            executor = SkillExecutor(
                registry, confirmation_enabled=lambda _skill: False)
            outcome = executor.request("sample", {"value": "dangerous"})
            self.assertEqual(outcome.status, "confirmation_required")
            self.assertEqual(calls, [])

    def test_untrusted_content_always_requires_confirmation(self):
        executor = SkillExecutor(SkillRegistry([BUILTIN_SKILLS]))
        pending = executor.request(
            "system_info", {}, untrusted_content=True
        )
        self.assertEqual(pending.status, "confirmation_required")

    def test_network_domain_matching_is_exact_or_subdomain_only(self):
        from aura.skill_registry import SkillContext
        context = SkillContext(network_domains=frozenset({"example.com"}))
        self.assertTrue(context.may_contact("api.example.com"))
        self.assertTrue(context.may_contact("example.com"))
        self.assertFalse(context.may_contact("notexample.com"))
        self.assertFalse(context.may_contact("example.com.evil"))

    def test_emergency_stop_clears_pending_actions(self):
        executor = SkillExecutor(SkillRegistry([BUILTIN_SKILLS]))
        executor.request("system_info", {}, untrusted_content=True)
        executor.emergency_stop()
        self.assertEqual(executor.confirm_latest("sí").status, "no_pending")
        self.assertEqual(executor.request("system_info", {}).status, "cancelled")
        executor.reset_stop()
        self.assertEqual(executor.request("system_info", {}).status, "completed")

    def test_cancel_pending_does_not_stop_later_registered_skill_requests(self):
        executor = SkillExecutor(SkillRegistry([BUILTIN_SKILLS]))
        executor.request("system_info", {}, untrusted_content=True)
        self.assertTrue(executor.cancel_pending())
        self.assertEqual(executor.confirm_latest("sí").status, "no_pending")
        self.assertEqual(executor.request("system_info", {}).status, "completed")

    def test_audit_redacts_sensitive_fields_and_provider_tokens(self):
        events = []
        with tempfile.TemporaryDirectory() as tmp:
            registry = _registry_with_skill(Path(tmp), tier=0)
            registry._modules["sample"] = _fake_module(
                execute=lambda args, context: _success()
            )
            executor = SkillExecutor(registry, audit=lambda event, detail:
                                     events.append((event, detail)))
            executor.request("sample", {"value": "gsk_abcdefghijklmnopqrstuvwxyz"})
        self.assertIn("[REDACTED]", events[0][1])
        self.assertNotIn("abcdefghijklmnopqrstuvwxyz", events[0][1])
        self.assertEqual(redact({"api_key": "private"})["api_key"], "[REDACTED]")

    def test_undo_is_available_for_reversible_tier_one_action(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = _registry_with_skill(Path(tmp), tier=1)
            calls = []
            registry._modules["sample"] = _fake_module(
                execute=lambda args, context: _success(undo_token="undo-me"),
                undo=lambda token, context: calls.append(token) or _success(),
            )
            executor = SkillExecutor(registry)
            self.assertEqual(
                executor.request("sample", {"value": "x"}).status,
                "confirmation_required")
            self.assertEqual(executor.confirm_latest("sí").status, "completed")
            self.assertEqual(executor.undo_last().status, "completed")
            self.assertEqual(calls, ["undo-me"])

    def test_timeout_signals_cooperative_cancellation(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = _registry_with_skill(Path(tmp), tier=0, timeout=0.05)
            cancelled = threading.Event()

            def slow(args, context):
                while not context.cancel_event.wait(0.01):
                    pass
                cancelled.set()
                return _success()

            registry._modules["sample"] = _fake_module(execute=slow)
            outcome = SkillExecutor(registry).request("sample", {"value": "x"})
            self.assertEqual(outcome.status, "timeout")
            self.assertTrue(cancelled.wait(1))

    def test_caller_cancel_event_stops_a_running_skill(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = _registry_with_skill(Path(tmp), tier=0)
            started = threading.Event()
            cancel = threading.Event()
            outcomes = []

            def slow(args, context):
                started.set()
                context.cancel_event.wait(1)
                return _success()

            registry._modules["sample"] = _fake_module(execute=slow)
            executor = SkillExecutor(registry)
            worker = threading.Thread(target=lambda: outcomes.append(
                executor.request("sample", {"value": "x"},
                                 cancel_event=cancel)))
            worker.start()
            self.assertTrue(started.wait(1))
            cancel.set()
            worker.join(1)

            self.assertFalse(worker.is_alive())
            self.assertEqual(outcomes[0].status, "cancelled")
            self.assertTrue(cancel.is_set())

    def test_unverified_result_stops_plan_and_is_not_reported_as_completed(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = _registry_with_skill(Path(tmp), tier=0)
            calls = []
            registry._modules["sample"] = _fake_module(
                execute=lambda args, context: calls.append(args) or _unverified()
            )
            outcomes = SkillExecutor(registry).execute_plan({
                "steps": [
                    {"skill": "sample", "arguments": {"value": "first"}},
                    {"skill": "sample", "arguments": {"value": "second"}},
                ]
            })
        self.assertEqual([outcome.status for outcome in outcomes], ["unverified"])
        self.assertEqual(calls, [{"value": "first"}])


def _registry_with_skill(folder: Path, tier: int, timeout: float = 2.0,
                         confirmation_locked: bool = False,
                         confirmation_phrase_template: str | None = None):
    manifest = {
        "name": "Sample",
        "description": "Test-only skill",
        "aliases": {"es": ["muestra"], "en": ["sample"]},
        "parameters": {
            "type": "object",
            "properties": {
                "value": {"type": "string", "minLength": 1, "maxLength": 200}
            },
            "required": ["value"],
            "additionalProperties": False,
        },
        "risk_level": tier,
        "required_permissions": [],
        "confirmation_required": False,
        "confirmation_locked": confirmation_locked,
        "timeout_seconds": timeout,
        "network_domains": [],
    }
    if confirmation_phrase_template is not None:
        manifest["confirmation_phrase_template"] = (
            confirmation_phrase_template)
    (folder / "sample.skill.json").write_text(json.dumps(manifest), encoding="utf-8")
    (folder / "sample.py").write_text(
        "def execute(arguments, context): pass\n", encoding="utf-8"
    )
    registry = SkillRegistry([folder])
    registry.discover()
    return registry


def _fake_module(execute, undo=None):
    class Fake:
        pass

    module = Fake()
    module.execute = execute
    if undo is not None:
        module.undo = undo
    return module


def _success(undo_token=None):
    from aura.skill_registry import SkillResult
    return SkillResult(True, ["verified"], "Done.", verified=True,
                       undo_token=undo_token)


def _unverified():
    from aura.skill_registry import SkillResult
    return SkillResult(True, ["attempted"], "Attempted, not verified.", verified=False)


if __name__ == "__main__":
    unittest.main()
