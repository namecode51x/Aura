import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from aura.db import Database
from aura.reminders import ReminderScheduler


class ReminderSchedulerTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.db = Database(Path(self._tmp.name) / "reminders.db")
        self.addCleanup(self.db.close)

    def scheduler(self, *, clock=lambda: 1_000.0, timer_factory=None,
                  can_speak=None, speak=None):
        return ReminderScheduler(
            self.db,
            speak=speak or Mock(return_value=True),
            notify=Mock(return_value=True),
            can_speak=can_speak or Mock(return_value=True),
            clock=clock,
            timer_factory=timer_factory or Mock())

    def test_cancel_without_id_cancels_only_latest_timer(self):
        now = [1_000.0]
        timer_factory = Mock()
        scheduler = self.scheduler(
            clock=lambda: now[0], timer_factory=timer_factory)
        scheduler.start()
        first = scheduler.schedule(60, "primero")
        now[0] = 1_001.0
        second = scheduler.schedule(120, "segundo")

        self.assertEqual(scheduler.cancel(), 1)
        self.assertEqual(timer_factory.call_count, 3)
        timer_factory.return_value.cancel.assert_called()
        self.assertEqual(scheduler.cancel(first), 1)
        self.assertEqual(scheduler.cancel(second), 0)

    def test_schedule_rejects_out_of_range_delay(self):
        scheduler = self.scheduler()
        for value in (0, 2_592_001):
            with self.subTest(value=value), self.assertRaises(ValueError):
                scheduler.schedule(value, "invalid")

    def test_start_recovers_due_reminder_once(self):
        now = [1_000.0]
        speak = Mock(return_value=True)
        scheduler = self.scheduler(clock=lambda: now[0], speak=speak)
        reminder_id = scheduler.schedule(1, "tomar agua")
        now[0] = 1_002.0

        scheduler.start()
        scheduler.start()

        speak.assert_called_once()
        row = self.db.query_one(
            "SELECT notified_at FROM reminders WHERE id=?", (reminder_id,))
        self.assertIsNotNone(row["notified_at"])

    def test_restarting_does_not_deliver_an_acknowledged_reminder_twice(self):
        now = 1_000.0
        first_speak = Mock(return_value=True)
        first = self.scheduler(clock=lambda: now, speak=first_speak)
        reminder_id = first.create_task_reminder(
            41, "Enviar el informe", "1970-01-01T00:16:39Z", "")
        first.start()
        first.close()

        second_speak = Mock(return_value=True)
        second = self.scheduler(clock=lambda: now, speak=second_speak)
        second.start()

        first_speak.assert_called_once()
        second_speak.assert_not_called()
        self.assertIsNotNone(self.db.query_one(
            "SELECT notified_at FROM reminders WHERE id=?",
            (reminder_id,))["notified_at"])
        second.close()

    def test_fullscreen_gate_uses_silent_notification_without_losing_reminder(self):
        speak = Mock(return_value=True)
        notify = Mock(return_value=True)
        scheduler = ReminderScheduler(
            self.db, speak=speak, notify=notify,
            can_speak=Mock(return_value=False), clock=lambda: 1_000.0,
            timer_factory=Mock())
        reminder_id = scheduler.create_task_reminder(
            42, "Revisar documento", "1970-01-01T00:16:39Z", "")

        scheduler.start()

        speak.assert_not_called()
        notify.assert_called_once()
        row = self.db.query_one(
            "SELECT state, notified_at FROM reminders WHERE id=?",
            (reminder_id,))
        self.assertEqual(row["state"], "pending")
        self.assertIsNotNone(row["notified_at"])
        scheduler.close()

    def test_failed_notification_keeps_due_item_pending_for_retry(self):
        notify = Mock(return_value=False)
        scheduler = ReminderScheduler(
            self.db, speak=Mock(return_value=True), notify=notify,
            can_speak=Mock(return_value=False), clock=lambda: 1_000.0,
            timer_factory=Mock())
        reminder_id = scheduler.create_task_reminder(
            43, "Pagar servicio", "1970-01-01T00:16:39Z", "")

        scheduler.start()

        row = self.db.query_one(
            "SELECT state, notified_at, retry_after, retry_count "
            "FROM reminders WHERE id=?", (reminder_id,))
        self.assertEqual(row["state"], "pending")
        self.assertIsNone(row["notified_at"])
        self.assertEqual(row["retry_after"], 1_030.0)
        self.assertEqual(row["retry_count"], 1)
        self.assertEqual(len(scheduler.list_pending()), 1)
        scheduler.close()

    def test_reminder_actions_list_snooze_complete_and_cancel(self):
        scheduler = self.scheduler(clock=lambda: 1_000.0)
        due_id = scheduler.create_task_reminder(
            44, "Estudiar", "1970-01-01T00:16:39Z", "")
        self.assertEqual(len(scheduler.list_pending()), 1)

        snoozed = scheduler.snooze(10)
        self.assertEqual(snoozed["id"], due_id)
        self.assertEqual(snoozed["snooze_minutes"], 10)
        self.assertEqual(
            self.db.query_one("SELECT due_utc FROM reminders WHERE id=?",
                              (due_id,))["due_utc"],
            "1970-01-01T00:26:40Z")
        self.assertTrue(scheduler.cancel_task_number(1))

        completed_id = scheduler.create_task_reminder(
            45, "Llamar a Ana", "1970-01-01T00:16:39Z", "")
        self.assertTrue(scheduler.complete_task_number(1))
        self.assertEqual(self.db.query_one(
            "SELECT state FROM reminders WHERE id=?",
            (completed_id,))["state"], "done")
        self.assertEqual(scheduler.list_pending(), [])
        scheduler.close()


if __name__ == "__main__":
    unittest.main()
