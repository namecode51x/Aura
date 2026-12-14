from __future__ import annotations

import unittest
from datetime import datetime
from unittest.mock import Mock, patch

from aura.google_readonly import (
    GoogleReadOnlyClient, fetch_calendar_events, fetch_personal_briefing,
)
from aura.dates_es import get_zone


class Response:
    def __init__(self, data, status=200):
        self._data = data
        self.status_code = status
        self.ok = status < 400

    def json(self):
        return self._data


class GoogleReadOnlyTests(unittest.TestCase):
    def test_gmail_fetches_only_headers_and_never_requests_message_body(self):
        session = Mock()
        session.get.side_effect = [
            Response({"resultSizeEstimate": 1, "messages": [{"id": "m1"}]}),
            Response({"payload": {"headers": [
                {"name": "From", "value": "ana@example.com"},
                {"name": "Subject", "value": "Plan"},
                {"name": "Date", "value": "Fri, 4 Dec 2026 10:00:00 +0000"},
            ]}}),
        ]
        client = GoogleReadOnlyClient("token", session=session)
        count, messages = client.unread_mail()
        self.assertEqual(count, 1)
        self.assertEqual(messages[0]["subject"], "Plan")
        detail_params = session.get.call_args_list[1].kwargs["params"]
        list_params = session.get.call_args_list[0].kwargs["params"]
        self.assertEqual(list_params["labelIds"], ["UNREAD"])
        self.assertNotIn("q", list_params)
        self.assertEqual(detail_params["format"], "metadata")
        self.assertNotIn("full", repr(session.get.call_args_list).lower())
        self.assertNotIn("body", repr(session.get.call_args_list).lower())

    def test_calendar_requests_only_title_and_times(self):
        session = Mock()
        session.get.return_value = Response({"items": [{
            "summary": "Reunión", "start": {"dateTime": "2026-12-04T10:00:00Z"},
            "end": {"dateTime": "2026-12-04T10:30:00Z"}, "status": "confirmed",
        }]})
        client = GoogleReadOnlyClient("token", session=session)
        from datetime import datetime, timezone
        events = client.upcoming_events(
            start=datetime(2026, 12, 4, tzinfo=timezone.utc),
            end=datetime(2026, 12, 5, tzinfo=timezone.utc))
        self.assertEqual(events[0]["title"], "Reunión")
        params = session.get.call_args.kwargs["params"]
        self.assertEqual(params["fields"], "items(summary,start,end,status)")

    def test_calendar_planner_follows_read_only_event_pages(self):
        session = Mock()
        session.get.side_effect = [
            Response({
                "items": [{
                    "summary": "Uno",
                    "start": {"dateTime": "2026-12-04T10:00:00Z"},
                    "end": {"dateTime": "2026-12-04T10:30:00Z"},
                }],
                "nextPageToken": "next-page",
            }),
            Response({"items": [{
                "summary": "Dos",
                "start": {"dateTime": "2026-12-04T11:00:00Z"},
                "end": {"dateTime": "2026-12-04T11:30:00Z"},
            }]}),
        ]
        client = GoogleReadOnlyClient("token", session=session)

        events = client.upcoming_events(
            start=datetime(2026, 12, 4, tzinfo=get_zone("UTC")),
            end=datetime(2026, 12, 5, tzinfo=get_zone("UTC")), limit=20)

        self.assertEqual([event["title"] for event in events], ["Uno", "Dos"])
        first_params = session.get.call_args_list[0].kwargs["params"]
        second_params = session.get.call_args_list[1].kwargs["params"]
        self.assertEqual(
            first_params["fields"], "nextPageToken,items(summary,start,end,status)")
        self.assertEqual(second_params["pageToken"], "next-page")
        self.assertNotIn("description", repr(session.get.call_args_list).lower())
        self.assertNotIn("attendees", repr(session.get.call_args_list).lower())

    def test_personal_fetch_does_not_call_disconnected_services(self):
        store = Mock()
        data = fetch_personal_briefing(store, {})
        self.assertEqual(data["events"], [])
        self.assertEqual(data["emails"], [])
        store.get_integration_secret.assert_not_called()

    def test_each_google_source_fails_independently(self):
        store = Mock()
        with patch("aura.integration_oauth.refresh_if_expiring",
                   side_effect=RuntimeError("expired")):
            data = fetch_personal_briefing(
                store, {"gmail": True, "google_calendar": True})
        self.assertEqual(len(data["errors"]), 2)
        self.assertEqual(data["events"], [])
        self.assertEqual(data["emails"], [])

    def test_planner_fetches_calendar_only_for_the_remaining_workday(self):
        zone = get_zone("America/Santiago")
        now = datetime(2026, 12, 4, 12, 0, tzinfo=zone)
        store = Mock()
        with patch("aura.integration_oauth.refresh_if_expiring",
                   return_value="token") as refresh, patch(
                       "aura.google_readonly.GoogleReadOnlyClient") as factory:
            factory.return_value.upcoming_events.return_value = [
                {"title": "Reunión", "start": "2026-12-04T15:00:00-03:00",
                 "end": "2026-12-04T15:30:00-03:00"}]
            events = fetch_calendar_events(
                store, now=now, timezone_name="America/Santiago")

        refresh.assert_called_once_with("google_calendar", store)
        factory.return_value.upcoming_events.assert_called_once()
        start = factory.return_value.upcoming_events.call_args.kwargs["start"]
        end = factory.return_value.upcoming_events.call_args.kwargs["end"]
        limit = factory.return_value.upcoming_events.call_args.kwargs["limit"]
        self.assertEqual(start, now)
        self.assertEqual((end.date().isoformat(), end.hour),
                         ("2026-12-05", 0))
        self.assertEqual(limit, 100)
        factory.return_value.unread_mail.assert_not_called()
        self.assertEqual(len(events), 1)


if __name__ == "__main__":
    unittest.main()
