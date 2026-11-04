import unittest
from unittest import mock

from aura.proactive import StreamerAlertMonitor


class FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload


class StreamerAlertMonitorTests(unittest.TestCase):
    def test_poll_alerts_once_per_live_transition(self):
        settings = {
            "streamer_alerts": {
                "enabled": True,
                "watchers": [
                    {"platform": "twitch", "username": "ibai"},
                    {"platform": "kick", "username": "pokimane"},
                    {"platform": "youtube", "username": "U123", "channel_id": "U123"},
                ],
                "last_alerted": {},
            }
        }
        events = []
        spoke = []

        def fake_request(url, **kwargs):
            if url.startswith("https://api.twitch.tv"):
                return FakeResponse({"data": [{"title": "Twitch live", "user_name": "ibai"}]})
            if url.startswith("https://api.kick.com"):
                return FakeResponse({"data": [{"username": "pokimane", "is_live": True, "livestream": {"title": "Kick live"}}]})
            if url.startswith("https://www.googleapis.com/youtube/v3/search"):
                return FakeResponse({"items": [{"snippet": {"title": "YT live"}, "id": {"videoId": "abc123"}}]})
            raise AssertionError(f"URL inesperada: {url}")

        with mock.patch.object(StreamerAlertMonitor, "_credential", side_effect=lambda key: {
            "twitch:client_id": "cid",
            "twitch:access_token": "token",
            "kick:client_id": "kid",
            "kick:access_token": "ktoken",
            "integration:youtube": "ytoken",
        }.get(key)):
            monitor = StreamerAlertMonitor(settings=settings, notify=events.append, speak=spoke.append, request_fn=fake_request)
            first = monitor.poll()
            second = monitor.poll()

        self.assertEqual(len(first), 3)
        self.assertEqual(len(second), 0)
        self.assertEqual(len(events), 3)
        self.assertEqual(len(spoke), 3)
        self.assertTrue(all("está en vivo" in msg for msg in events))

    def test_tiktok_is_explicitly_unsupported(self):
        monitor = StreamerAlertMonitor(settings={"streamer_alerts": {"watchers": [{"platform": "tiktok", "username": "user"}]}})
        status = monitor.check_watcher({"platform": "tiktok", "username": "user"})
        self.assertFalse(status.is_live)
        self.assertEqual(status.status, "unsupported")
        self.assertIn("API oficial", status.note)


if __name__ == "__main__":
    unittest.main()
