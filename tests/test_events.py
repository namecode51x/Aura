import json
import tempfile
import threading
import unittest
from pathlib import Path

from aura import events
from aura.skill_registry import SkillExecutor, SkillRegistry


MANIFEST = {
    "name": "Demo",
    "description": "Demo skill for progress events.",
    "aliases": {"es": ["demo"], "en": ["demo"]},
    "parameters": {"type": "object", "properties": {}, "required": [],
                   "additionalProperties": False},
    "risk_level": 0,
    "required_permissions": [],
    "confirmation_required": False,
    "timeout_seconds": 5,
    "network_domains": [],
}


class EventBusTests(unittest.TestCase):
    def test_emit_fans_out_and_survives_a_broken_subscriber(self):
        bus = events.EventBus()
        seen = []
        bus.subscribe(lambda event: (_ for _ in ()).throw(RuntimeError("boom")))
        bus.subscribe(seen.append)
        bus.emit_kind(events.TASK_STARTED, "t1", skill="demo")
        self.assertEqual([event.kind for event in seen], ["task_started"])

    def test_thread_safe_emission_from_many_threads(self):
        bus = events.EventBus()
        seen = []
        lock = threading.Lock()

        def collect(event):
            with lock:
                seen.append(event)

        bus.subscribe(collect)
        threads = [
            threading.Thread(target=lambda: [
                bus.emit_kind(events.MILESTONE, f"t{index}", detail=str(step))
                for step in range(50)
            ])
            for index in range(8)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(len(seen), 400)

    def test_active_task_and_bounded_recent_ring(self):
        bus = events.EventBus()
        bus.emit_kind(events.TASK_STARTED, "t1", detail="hola")
        self.assertEqual([event.task_id for event in bus.active_tasks()], ["t1"])
        bus.emit_kind(events.TASK_DONE, "t1", verified=True)
        self.assertEqual(bus.active_tasks(), [])
        for index in range(80):
            bus.emit_kind(events.MILESTONE, "x", detail=str(index))
        self.assertEqual(len(bus.recent(100)), 40)

    def test_unsubscribe_stops_delivery(self):
        bus = events.EventBus()
        seen = []
        token = bus.subscribe(seen.append)
        bus.emit_kind(events.TASK_STARTED, "a")
        bus.unsubscribe(token)
        bus.emit_kind(events.TASK_DONE, "a")
        self.assertEqual(len(seen), 1)


class SkillProgressEventTests(unittest.TestCase):
    def _registry(self, folder: Path) -> SkillRegistry:
        (folder / "demo.skill.json").write_text(json.dumps(MANIFEST))
        (folder / "demo.py").write_text(
            "from aura.skill_registry import SkillResult\n"
            "def execute(arguments, context):\n"
            "    context.progress('milestone', 'leyendo datos')\n"
            "    context.progress('finding', 'dos notas', verified=True)\n"
            "    return SkillResult(True, ['demo-ok'], 'hecho', verified=True)\n")
        return SkillRegistry([folder])

    def test_pending_confirmation_status_exposes_only_safe_skill_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "demo.skill.json").write_text(
                json.dumps(dict(MANIFEST, risk_level=2)))
            (folder / "demo.py").write_text(
                "from aura.skill_registry import SkillResult\n"
                "def execute(arguments, context):\n"
                "    return SkillResult(True, ['demo-ok'], 'hecho', "
                "verified=True)\n")
            executor = SkillExecutor(SkillRegistry([folder]))

            outcome = executor.request("demo", {})

            self.assertEqual(outcome.status, "confirmation_required")
            status = executor.pending_status()
            self.assertEqual(status["skill_id"], "demo")
            self.assertEqual(status["skill_name"], "Demo")
            self.assertEqual(status["risk_level"], 2)
            self.assertNotIn("arguments", status)
            executor.confirm_latest("no")
            self.assertIsNone(executor.pending_status())

    def test_single_request_emits_start_milestones_and_verified_final(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = self._registry(Path(tmp))
            bus = events.EventBus()
            seen = []
            bus.subscribe(seen.append)
            executor = SkillExecutor(registry, event_bus=bus)
            outcome = executor.request("demo", {})
            self.assertEqual(outcome.status, "completed")
            kinds = [event.kind for event in seen]
            self.assertEqual(kinds[0], events.TASK_STARTED)
            self.assertIn(events.MILESTONE, kinds)
            self.assertIn(events.FINDING, kinds)
            self.assertEqual(kinds[-1], events.TASK_DONE)
            self.assertTrue(seen[-1].verified)
            self.assertEqual({event.task_id for event in seen},
                             {seen[0].task_id})

    def test_plan_emits_one_start_and_step_events(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = self._registry(Path(tmp))
            bus = events.EventBus()
            seen = []
            bus.subscribe(seen.append)
            executor = SkillExecutor(registry, event_bus=bus)
            plan = {"steps": [{"skill": "demo", "arguments": {}}]}
            outcomes = executor.execute_plan(plan, expected_seconds=10)
            self.assertEqual(outcomes[0].status, "completed")
            kinds = [event.kind for event in seen]
            self.assertEqual(kinds.count(events.TASK_STARTED), 1)
            self.assertIn(events.STEP_DONE, kinds)
            self.assertEqual(kinds[-1], events.TASK_DONE)
            self.assertTrue(seen[-1].verified)
            self.assertEqual(seen[0].expected_seconds, 10)

    def test_failed_skill_emits_failed_final_not_verified(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "demo.skill.json").write_text(json.dumps(MANIFEST))
            (folder / "demo.py").write_text(
                "from aura.skill_registry import SkillResult\n"
                "def execute(arguments, context):\n"
                "    return SkillResult(False, [], 'no salió', error='nope')\n")
            bus = events.EventBus()
            seen = []
            bus.subscribe(seen.append)
            executor = SkillExecutor(SkillRegistry([folder]), event_bus=bus)
            executor.request("demo", {})
            self.assertEqual(seen[-1].kind, events.TASK_FAILED)
            self.assertFalse(seen[-1].verified)

    def test_plan_waiting_for_confirmation_is_not_a_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            manifest = dict(MANIFEST, risk_level=2)
            (folder / "demo.skill.json").write_text(json.dumps(manifest))
            (folder / "demo.py").write_text(
                "from aura.skill_registry import SkillResult\n"
                "def execute(arguments, context):\n"
                "    return SkillResult(True, ['ok'], 'hecho', verified=True)\n")
            bus = events.EventBus()
            seen = []
            bus.subscribe(seen.append)
            executor = SkillExecutor(SkillRegistry([folder]), event_bus=bus)
            plan = {"steps": [{"skill": "demo", "arguments": {}}]}
            outcomes = executor.execute_plan(plan, expected_seconds=10)
            self.assertEqual(outcomes[-1].status, "confirmation_required")
            kinds = [event.kind for event in seen]
            self.assertIn(events.WAITING, kinds)
            self.assertNotIn(events.STEP_FAILED, kinds)
            self.assertNotIn(events.TASK_FAILED, kinds)


if __name__ == "__main__":
    unittest.main()
