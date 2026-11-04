import unittest
from unittest.mock import Mock, patch

from aura.reminders import ReminderScheduler


class ReminderSchedulerTests(unittest.TestCase):
    def test_cancel_without_id_cancels_only_latest_timer(self):
        with patch("aura.reminders.threading.Timer") as timer_type:
            scheduler = ReminderScheduler(Mock())
            first = scheduler.schedule(60, "primero")
            second = scheduler.schedule(120, "segundo")
        self.assertEqual(scheduler.cancel(), 1)
        self.assertEqual(timer_type.call_count, 2)
        timer_type.return_value.cancel.assert_called()
        self.assertEqual(scheduler.cancel(first), 1)
        self.assertEqual(scheduler.cancel(second), 0)

    def test_schedule_rejects_out_of_range_delay(self):
        scheduler = ReminderScheduler(Mock())
        for value in (0, 2_592_001):
            with self.subTest(value=value), self.assertRaises(ValueError):
                scheduler.schedule(value, "invalid")


if __name__ == "__main__":
    unittest.main()
