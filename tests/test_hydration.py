import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from aura import router
from aura.db import Database
from aura.hydration import HydrationCoach, validate_config


class Settings:
    def __init__(self, values=None):
        self.values = {
            "timezone": "America/Santiago",
            "hydration": {
                "enabled": True,
                "wake_time": "08:00",
                "sleep_time": "22:00",
                "prompts_per_day": 4,
            },
        }
        if values:
            self.values.update(values)

    def get(self, key, default=None):
        return self.values.get(key, default)

    def set(self, key, value):
        self.values[key] = value


class Clock:
    def __init__(self, value):
        self.value = value

    def __call__(self):
        return self.value


class Timer:
    def __init__(self, delay, callback):
        self.delay = delay
        self.callback = callback
        self.cancelled = False

    def start(self):
        pass

    def cancel(self):
        self.cancelled = True


class HydrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.temp.name) / "aura.db")
        self.zone = ZoneInfo("America/Santiago")
        self.day = datetime(2026, 3, 10, tzinfo=self.zone).date()
        self.clock = Clock(datetime(
            2026, 3, 10, 7, 0, tzinfo=self.zone).timestamp())
        self.settings = Settings()
        self.timers = []
        self.notifications = []
        self.coach = HydrationCoach(
            self.db,
            self.settings,
            notify=lambda text: self.notifications.append(text) or True,
            can_notify=lambda: True,
            clock=self.clock,
            timer_factory=lambda delay, callback: self._timer(delay, callback),
        )

    def tearDown(self):
        self.coach.close()
        self.db.close()
        self.temp.cleanup()

    def _timer(self, delay, callback):
        timer = Timer(delay, callback)
        self.timers.append(timer)
        return timer

    def test_checkpoints_are_distributed_within_configured_day(self):
        config = validate_config(self.settings.get("hydration"))
        checkpoints = self.coach._checkpoint_times(self.day, config)
        wake = datetime(2026, 3, 10, 8, 45, tzinfo=self.zone).timestamp()
        sleep = datetime(2026, 3, 10, 21, 0, tzinfo=self.zone).timestamp()
        self.assertEqual(len(checkpoints), 4)
        self.assertEqual(checkpoints[0], wake)
        self.assertEqual(checkpoints[-1], sleep)
        gaps = [right - left for left, right in zip(checkpoints, checkpoints[1:])]
        self.assertTrue(all(gap == gaps[0] for gap in gaps))

    def test_intake_suppresses_due_prompt_and_counts_check_ins(self):
        checkpoint = self.coach._checkpoint_times(
            self.day, validate_config(self.settings.get("hydration")))[0]
        self.clock.value = checkpoint - 600
        self.coach.record_intake()
        self.clock.value = checkpoint
        self.coach._deliver_checkpoint(self.day.isoformat(), 0, checkpoint)
        self.assertEqual(self.notifications, [])
        row = self.db.query_one(
            "SELECT event_type FROM hydration_events "
            "WHERE checkpoint=0")
        self.assertEqual(row["event_type"], "skipped_recent")
        self.assertEqual(self.coach.snapshot()["checkInsToday"], 1)

    def test_due_prompt_delivers_once_and_idle_checkpoint_is_skipped(self):
        checkpoint = self.coach._checkpoint_times(
            self.day, validate_config(self.settings.get("hydration")))[0]
        self.clock.value = checkpoint
        self.coach._deliver_checkpoint(self.day.isoformat(), 0, checkpoint)
        self.coach._deliver_checkpoint(self.day.isoformat(), 0, checkpoint)
        self.assertEqual(len(self.notifications), 1)

        idle_coach = HydrationCoach(
            self.db, self.settings, notify=lambda _text: True,
            can_notify=lambda: False, clock=self.clock)
        idle_coach._deliver_checkpoint(self.day.isoformat(), 1, checkpoint)
        idle_coach.close()
        row = self.db.query_one(
            "SELECT event_type FROM hydration_events "
            "WHERE checkpoint=1")
        self.assertEqual(row["event_type"], "skipped_idle")

    def test_scheduler_arms_one_timer_and_cancels_on_close(self):
        self.coach.start()
        self.assertEqual(len(self.timers), 1)
        self.assertAlmostEqual(self.timers[0].delay, 105 * 60)
        self.coach.close()
        self.assertTrue(self.timers[0].cancelled)

    def test_missed_checkpoint_is_not_replayed_as_catch_up(self):
        checkpoint = self.coach._checkpoint_times(
            self.day, validate_config(self.settings.get("hydration")))[0]
        self.clock.value = checkpoint + 21 * 60
        self.coach._deliver_checkpoint(self.day.isoformat(), 0, checkpoint)
        self.assertEqual(self.notifications, [])
        row = self.db.query_one(
            "SELECT event_type FROM hydration_events WHERE checkpoint=0")
        self.assertEqual(row["event_type"], "skipped_stale")

    def test_configuration_rejects_invalid_hours_and_prompt_counts(self):
        with self.assertRaises(ValueError):
            validate_config({
                "enabled": True, "wake_time": "21:00", "sleep_time": "08:00",
                "prompts_per_day": 4,
            })
        with self.assertRaises(ValueError):
            validate_config({
                "enabled": True, "wake_time": "08:00", "sleep_time": "22:00",
                "prompts_per_day": 2,
            })

    def test_router_recognizes_hydration_controls(self):
        self.assertEqual(router.route("activa los recordatorios de agua").intent,
                         "hydration_enable")
        self.assertEqual(router.route("tomé agua").intent, "hydration_intake")
        self.assertEqual(router.route("acabo de beber un vaso de agua").intent,
                         "hydration_intake")
        self.assertEqual(router.route("estado de mi hidratación").intent,
                         "hydration_status")
        schedule = router.route("cambia mi horario de hidratación de 07:30 a 21:30")
        self.assertEqual(schedule.intent, "hydration_schedule")
        self.assertEqual(schedule.slots, {
            "wake_time": "07:30",
            "sleep_time": "21:30",
        })


if __name__ == "__main__":
    unittest.main()
