import tempfile
import unittest
from pathlib import Path

from aura.automation_api import dispatch_routine_action
from aura.db import Database
from aura.skill_registry import SkillRegistry
from aura.work_queue import AutonomousWorkQueue


class _Settings:
    def get(self, _key, default=None):
        return default


class _Executor:
    def __init__(self):
        self.registry = SkillRegistry()
        self.registry.discover()

    def reset_stop(self):
        pass

    def emergency_stop(self):
        pass


class RoutineApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Database(Path(self.temp.name) / "aura.db")
        self.addCleanup(self.db.close)
        self.queue = AutonomousWorkQueue(
            self.db, _Executor(), settings=_Settings())
        self.addCleanup(self.queue.shutdown)

    def test_preview_is_read_only_and_returns_allowlisted_details(self):
        response = dispatch_routine_action(
            self.queue, "preview", {
                "name": "revisa equipo",
                "skill_id": "system_info",
                "arguments": {},
                "repeat_seconds": 3600,
            })

        self.assertEqual(response["preview"]["skill_id"], "system_info")
        self.assertEqual(response["preview"]["network_domains"], ())
        self.assertEqual(self.queue.list_routines(), [])

    def test_create_and_pause_use_backend_validated_routine(self):
        dispatch_routine_action(self.queue, "create", {
            "name": "revisa equipo",
            "skill_id": "system_info",
            "arguments": {},
            "repeat_seconds": 3600,
        })
        job_id = self.queue.list_routines()[0].job_id

        snapshot = dispatch_routine_action(
            self.queue, "pause", {"job_id": job_id})["snapshot"]

        self.assertEqual(snapshot["routines"][0]["status"], "paused")

    def test_rejects_non_allowlisted_skill_and_malformed_identifiers(self):
        with self.assertRaisesRegex(ValueError, "no está aprobada"):
            dispatch_routine_action(self.queue, "preview", {
                "name": "abre editor",
                "skill_id": "open_installed_app",
                "arguments": {"app_name": "notepad"},
                "repeat_seconds": 3600,
            })
        with self.assertRaisesRegex(TypeError, "identificador"):
            dispatch_routine_action(
                self.queue, "delete", {"job_id": True})

    def test_global_pause_roundtrips_through_desktop_api(self):
        paused = dispatch_routine_action(
            self.queue, "pause_all")["snapshot"]
        resumed = dispatch_routine_action(
            self.queue, "resume_all")["snapshot"]

        self.assertTrue(paused["paused"])
        self.assertFalse(resumed["paused"])


if __name__ == "__main__":
    unittest.main()
