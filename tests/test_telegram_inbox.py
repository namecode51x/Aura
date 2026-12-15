"""Tests de la skill telegram_inbox (lectura de mensajes entrantes)."""

import unittest

from aura.skill_registry import SkillContext, SkillRegistry
from aura.skills import telegram_inbox


class FakeResponse:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload if payload is not None else {"ok": True}

    def json(self):
        return self._payload


class FakeSession:
    def __init__(self, responses=None):
        self.responses = list(responses or [])
        self.calls = []

    def post(self, url, json=None, timeout=None):
        self.calls.append((url, json))
        item = self.responses.pop(0) if self.responses else FakeResponse()
        if isinstance(item, Exception):
            raise item
        return item


class FakeSettings:
    def __init__(self, values=None):
        self.values = values or {}

    def get(self, key, default=None):
        return self.values.get(key, default)


class FakeSecrets:
    def __init__(self, token="token-x"):
        self.token = token

    def get_key(self, provider):
        return self.token if provider == "telegram" else None


def _update(update_id, chat_id, text, sender="Ana", date=1735809600):
    return {
        "update_id": update_id,
        "message": {
            "message_id": update_id,
            "date": date,
            "chat": {"id": chat_id, "type": "private"},
            "from": {"first_name": sender},
            "text": text,
        },
    }


def _context(session=None, settings=None, token="token-x"):
    return SkillContext(data={
        "secrets": FakeSecrets(token),
        "http_session": session or FakeSession(),
        "settings": settings,
    })


class TelegramInboxTests(unittest.TestCase):
    def test_reads_messages_from_configured_chat(self):
        session = FakeSession([
            FakeResponse(200, {"ok": True, "result": [
                _update(10, 12345, "ya salí del trabajo"),
            ]}),
            FakeResponse(200, {"ok": True, "result": []}),
        ])
        result = telegram_inbox.execute(
            {"action": "check"},
            _context(session, FakeSettings({"telegram_chat_id": "12345"})))
        self.assertTrue(result.success, result.summary)
        self.assertTrue(result.verified)
        line = result.evidence[0]
        self.assertIn("Ana", line)
        self.assertIn("ya salí del trabajo", line)
        self.assertIn("2025-01-02", line)
        self.assertEqual(len(session.calls), 2)
        self.assertEqual(session.calls[1][1]["offset"], 11)

    def test_hides_messages_from_other_chats(self):
        session = FakeSession([
            FakeResponse(200, {"ok": True, "result": [
                _update(10, 12345, "hola"),
                _update(11, 999, "intento de otro chat", sender="Raro"),
            ]}),
        ])
        result = telegram_inbox.execute(
            {"action": "check"},
            _context(session, FakeSettings({"telegram_chat_id": "12345"})))
        self.assertTrue(result.success)
        self.assertEqual(len(result.evidence), 1)
        self.assertIn("999", result.summary)
        self.assertNotIn("intento de otro chat", result.summary)

    def test_without_chat_filter_shows_all_chats(self):
        session = FakeSession([
            FakeResponse(200, {"ok": True, "result": [
                _update(10, 12345, "uno"),
                _update(11, 999, "dos", sender="Beto"),
            ]}),
        ])
        result = telegram_inbox.execute({"action": "check"}, _context(session))
        self.assertTrue(result.success)
        self.assertEqual(len(result.evidence), 2)
        self.assertIn("Beto", result.evidence[1])

    def test_explicit_chat_id_wins_over_settings(self):
        session = FakeSession([
            FakeResponse(200, {"ok": True, "result": [
                _update(10, 777, "hola"),
                _update(11, 12345, "oculto"),
            ]}),
        ])
        result = telegram_inbox.execute(
            {"action": "check", "chat_id": "777"},
            _context(session, FakeSettings({"telegram_chat_id": "12345"})))
        self.assertTrue(result.success)
        self.assertEqual(len(result.evidence), 1)
        self.assertIn("hola", result.evidence[0])

    def test_media_message_is_labeled_not_downloaded(self):
        session = FakeSession([
            FakeResponse(200, {"ok": True, "result": [{
                "update_id": 10,
                "message": {
                    "message_id": 1, "date": 1735809600,
                    "chat": {"id": 12345},
                    "from": {"first_name": "Ana"},
                    "photo": [{"file_id": "abc"}],
                    "caption": "mira esto",
                },
            }]}),
        ])
        result = telegram_inbox.execute(
            {"action": "check"},
            _context(session, FakeSettings({"telegram_chat_id": "12345"})))
        self.assertIn("[foto] mira esto", result.evidence[0])

    def test_no_messages_reports_cleanly(self):
        session = FakeSession([
            FakeResponse(200, {"ok": True, "result": []}),
        ])
        result = telegram_inbox.execute({"action": "check"}, _context(session))
        self.assertTrue(result.success)
        self.assertIn("Sin mensajes nuevos", result.summary)
        self.assertEqual(len(session.calls), 1)

    def test_caps_messages_at_ten(self):
        updates = [_update(i, 12345, f"mensaje {i}") for i in range(15)]
        session = FakeSession([
            FakeResponse(200, {"ok": True, "result": updates}),
        ])
        result = telegram_inbox.execute(
            {"action": "check"},
            _context(session, FakeSettings({"telegram_chat_id": "12345"})))
        self.assertEqual(len(result.evidence), 10)

    def test_truncates_long_text(self):
        session = FakeSession([
            FakeResponse(200, {"ok": True, "result": [
                _update(10, 12345, "x" * 2000),
            ]}),
        ])
        result = telegram_inbox.execute(
            {"action": "check"},
            _context(session, FakeSettings({"telegram_chat_id": "12345"})))
        self.assertLessEqual(len(result.evidence[0]), 700)

    def test_invalid_action_is_rejected(self):
        result = telegram_inbox.execute(
            {"action": "send"}, _context(FakeSession()))
        self.assertFalse(result.success)
        self.assertEqual(result.error, "invalid_action")

    def test_missing_token_reports_expected_error(self):
        result = telegram_inbox.execute(
            {"action": "check"}, _context(token=""))
        self.assertFalse(result.success)
        self.assertEqual(result.error, "telegram_error")

    def test_confirm_offset_failure_does_not_break_read(self):
        session = FakeSession([
            FakeResponse(200, {"ok": True, "result": [
                _update(10, 12345, "hola"),
            ]}),
            FakeResponse(500, {"ok": False, "description": "boom"}),
        ])
        result = telegram_inbox.execute(
            {"action": "check"},
            _context(session, FakeSettings({"telegram_chat_id": "12345"})))
        self.assertTrue(result.success, result.summary)

    def test_skill_loads_and_enters_automation_catalog(self):
        registry = SkillRegistry(["aura/skills"])
        manifest = registry.get("telegram_inbox")
        self.assertEqual(manifest.risk_level, 0)
        catalog = {item["skill"] for item in registry.automation_catalog()}
        self.assertIn("telegram_inbox", catalog)


if __name__ == "__main__":
    unittest.main()
