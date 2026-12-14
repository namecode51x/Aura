import json
import threading
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from aura import microsoft_calendar
from aura.dates_es import get_zone
from aura.integrations import IntegrationError


class Response:
    def __init__(self, data, status=200):
        self.data = data
        self.status_code = status
        self.ok = status < 400

    def json(self):
        return self.data


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return self.responses.pop(0)


class FakeSecretStore:
    def __init__(self, state=None):
        self.state = state

    def get_integration_state(self, service, name):
        self.assert_state_key(service, name)
        return self.state

    def set_integration_state(self, service, name, value):
        self.assert_state_key(service, name)
        self.state = value

    def delete_integration_state(self, service, name):
        self.assert_state_key(service, name)
        self.state = None

    @staticmethod
    def assert_state_key(service, name):
        if (service, name) != (
                "microsoft_calendar", "calendar_delta_state"):
            raise AssertionError("unexpected state key")


class MicrosoftCalendarTests(unittest.TestCase):
    def setUp(self):
        self.zone = get_zone("America/Santiago")
        self.now = datetime(2026, 12, 8, 12, 0, tzinfo=self.zone)

    @staticmethod
    def delta_link(token):
        return (microsoft_calendar.GRAPH_ENDPOINT
                + "?%24deltatoken=" + token)

    @staticmethod
    def page_link(token):
        return (microsoft_calendar.GRAPH_ENDPOINT
                + "?%24skiptoken=" + token)

    def test_initial_delta_pages_are_baseline_and_only_cursor_is_saved(self):
        secrets = FakeSecretStore()
        session = FakeSession([
            Response({
                "value": [{"subject": "Private meeting"}],
                "@odata.nextLink": self.page_link("next"),
            }),
            Response({
                "value": [],
                "@odata.deltaLink": self.delta_link("cursor-one"),
            }),
        ])

        with patch("aura.integration_oauth.refresh_if_expiring",
                   return_value="access-token"):
            changed = microsoft_calendar.poll_calendar_changes(
                secrets, now=self.now, session=session)

        self.assertFalse(changed)
        self.assertEqual(len(session.calls), 2)
        saved = json.loads(secrets.state)
        self.assertEqual(saved["delta_link"], self.delta_link("cursor-one"))
        self.assertNotIn("Private meeting", secrets.state)
        self.assertEqual(
            session.calls[0][1]["headers"]["Authorization"],
            "Bearer access-token")
        self.assertEqual(
            session.calls[0][1]["headers"]["Prefer"], "odata.maxpagesize=100")
        self.assertFalse(session.calls[0][1]["allow_redirects"])

    def test_incremental_delta_pages_return_one_generic_change_signal(self):
        start, end, window_id = microsoft_calendar._calendar_window(
            self.now, "America/Santiago")
        del start, end
        secrets = FakeSecretStore(json.dumps({
            "window": window_id,
            "delta_link": self.delta_link("old"),
        }))
        session = FakeSession([
            Response({
                "value": [{"subject": "Private meeting changed"}],
                "@odata.nextLink": self.page_link("incremental-next"),
            }),
            Response({
                "value": [{"id": "removed-id", "@removed": {"reason": "deleted"}}],
                "@odata.deltaLink": self.delta_link("new"),
            }),
        ])

        with patch("aura.integration_oauth.refresh_if_expiring",
                   return_value="access-token"):
            changed = microsoft_calendar.poll_calendar_changes(
                secrets, now=self.now, session=session)

        self.assertTrue(changed)
        self.assertEqual(len(session.calls), 2)
        self.assertEqual(
            session.calls[0][0], self.delta_link("old"))
        self.assertNotIn("Private meeting", secrets.state)
        self.assertIn(self.delta_link("new"), secrets.state)

    def test_changed_window_resets_to_baseline_without_a_false_alert(self):
        secrets = FakeSecretStore(json.dumps({
            "window": "America/Santiago:2026-12-07:2026-12-14",
            "delta_link": self.delta_link("old"),
        }))
        session = FakeSession([Response({
            "value": [{"subject": "Existing event"}],
            "@odata.deltaLink": self.delta_link("new"),
        })])

        with patch("aura.integration_oauth.refresh_if_expiring",
                   return_value="access-token"):
            changed = microsoft_calendar.poll_calendar_changes(
                secrets, now=self.now, session=session)

        self.assertFalse(changed)
        self.assertTrue(session.calls[0][0].startswith(
            microsoft_calendar.GRAPH_ENDPOINT + "?"))

    def test_untrusted_delta_link_is_rejected_before_authorized_request(self):
        start, end, window_id = microsoft_calendar._calendar_window(
            self.now, "America/Santiago")
        del start, end
        secrets = FakeSecretStore(json.dumps({
            "window": window_id,
            "delta_link": "https://attacker.example/v1.0/me/calendarView/delta",
        }))
        session = FakeSession([])

        with patch("aura.integration_oauth.refresh_if_expiring",
                   return_value="access-token"):
            with self.assertRaises(IntegrationError):
                microsoft_calendar.poll_calendar_changes(
                    secrets, now=self.now, session=session)

        self.assertEqual(session.calls, [])

    def test_expired_cursor_is_rebuilt_and_reports_possible_missed_changes(self):
        start, end, window_id = microsoft_calendar._calendar_window(
            self.now, "America/Santiago")
        del start, end
        secrets = FakeSecretStore(json.dumps({
            "window": window_id,
            "delta_link": self.delta_link("expired"),
        }))
        session = FakeSession([
            Response({}, status=410),
            Response({
                "value": [{"subject": "Existing event"}],
                "@odata.deltaLink": self.delta_link("rebuilt"),
            }),
        ])

        with patch("aura.integration_oauth.refresh_if_expiring",
                   return_value="access-token"):
            changed = microsoft_calendar.poll_calendar_changes(
                secrets, now=self.now, session=session)

        self.assertTrue(changed)
        self.assertIn(self.delta_link("rebuilt"), secrets.state)
        self.assertEqual(len(session.calls), 2)

    def test_cancelled_poll_does_not_commit_delta_state(self):
        secrets = FakeSecretStore()
        cancel_event = threading.Event()

        class CancelingSession(FakeSession):
            def get(self, url, **kwargs):
                result = super().get(url, **kwargs)
                cancel_event.set()
                return result

        session = CancelingSession([Response({
            "value": [],
            "@odata.deltaLink": self.delta_link("should-not-save"),
        })])
        with patch("aura.integration_oauth.refresh_if_expiring",
                   return_value="access-token"):
            with self.assertRaises(microsoft_calendar.PollCancelled):
                microsoft_calendar.poll_calendar_changes(
                    secrets, now=self.now, session=session,
                    cancel_event=cancel_event)

        self.assertIsNone(secrets.state)

    def test_monitor_reports_changes_then_stops(self):
        notified = threading.Event()
        monitor = microsoft_calendar.GraphCalendarChangeMonitor(
            poll=lambda _cancel_event: True, notify_change=notified.set,
            notify_error=lambda _error: None, interval_seconds=60)

        monitor.start()
        self.assertTrue(notified.wait(1))
        monitor.stop()

        self.assertFalse(monitor.is_alive())

    def test_graph_link_validation_requires_the_delta_endpoint(self):
        for value in (
                "http://graph.microsoft.com/v1.0/me/calendarView/delta?x",
                "https://attacker.example/v1.0/me/calendarView/delta?x",
                "https://graph.microsoft.com/v1.0/me/events?x"):
            with self.subTest(value=value):
                with self.assertRaises(IntegrationError):
                    microsoft_calendar._validate_graph_link(value)

    def test_initial_query_uses_a_bounded_seven_day_window(self):
        start, end, _window = microsoft_calendar._calendar_window(
            self.now, "America/Santiago")
        url = microsoft_calendar._initial_delta_url(start, end)
        query = parse_qs(urlsplit(url).query)

        self.assertEqual(urlsplit(url).netloc, "graph.microsoft.com")
        self.assertEqual(urlsplit(url).path,
                         "/v1.0/me/calendarView/delta")
        self.assertTrue(query["startDateTime"][0].endswith("Z"))
        self.assertTrue(query["endDateTime"][0].endswith("Z"))
        self.assertEqual(
            datetime.fromisoformat(
                query["endDateTime"][0].replace("Z", "+00:00"))
            - datetime.fromisoformat(
                query["startDateTime"][0].replace("Z", "+00:00")),
            timedelta(days=7))


if __name__ == "__main__":
    unittest.main()
