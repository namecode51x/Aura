"""Tests de las skills telegram y email_send (comunicación externa)."""

import unittest
from unittest.mock import MagicMock, patch

from aura.skill_registry import SkillContext
from aura.skills import email_send, telegram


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
        return self.token if provider in ("telegram", "smtp") else None


def _tg_context(session=None, settings=None, token="token-x"):
    return SkillContext(data={
        "secrets": FakeSecrets(token),
        "http_session": session or FakeSession(),
        "settings": settings,
    })


class TelegramSkillTests(unittest.TestCase):
    def test_send_uses_configured_chat_and_reports_id(self):
        session = FakeSession([FakeResponse(200, {
            "ok": True, "result": {"message_id": 42}})])
        result = telegram.execute(
            {"action": "send", "text": "ya salí del trabajo"},
            _tg_context(
                session=session,
                settings=FakeSettings({"telegram_chat_id": "12345"})))
        self.assertTrue(result.success, result.summary)
        self.assertTrue(result.verified)
        url, payload = session.calls[0]
        self.assertIn("/bottoken-x/sendMessage", url)
        self.assertEqual(payload["chat_id"], "12345")
        self.assertIn("42", "\n".join(result.evidence))

    def test_explicit_chat_id_wins_over_settings(self):
        session = FakeSession()
        telegram.execute(
            {"action": "send", "text": "hola", "chat_id": "777"},
            _tg_context(session=session,
                        settings=FakeSettings({"telegram_chat_id": "123"})))
        self.assertEqual(session.calls[0][1]["chat_id"], "777")

    def test_me_validates_the_bot(self):
        session = FakeSession([FakeResponse(200, {
            "ok": True, "result": {"username": "mi_aura_bot"}})])
        result = telegram.execute({"action": "me"}, _tg_context(session))
        self.assertTrue(result.success)
        self.assertIn("@mi_aura_bot", result.summary)

    def test_missing_token_is_honest(self):
        result = telegram.execute(
            {"action": "send", "text": "hola"},
            _tg_context(token=None))
        self.assertFalse(result.success)
        self.assertIn("guarda la clave", result.summary)

    def test_missing_chat_id_is_honest(self):
        result = telegram.execute(
            {"action": "send", "text": "hola"}, _tg_context())
        self.assertFalse(result.success)
        self.assertIn("telegram_chat_id", result.summary)

    def test_forbidden_chat_is_honest(self):
        session = FakeSession([FakeResponse(403, {"ok": False,
                                                  "description": "blocked"})])
        result = telegram.execute(
            {"action": "send", "text": "hola"},
            _tg_context(session=session,
                        settings=FakeSettings({"telegram_chat_id": "1"})))
        self.assertFalse(result.success)
        self.assertIn("no puede escribirle", result.summary)

    def test_bad_token_is_honest(self):
        session = FakeSession([FakeResponse(401, {"ok": False})])
        result = telegram.execute(
            {"action": "send", "text": "hola"},
            _tg_context(session=session,
                        settings=FakeSettings({"telegram_chat_id": "1"})))
        self.assertFalse(result.success)
        self.assertIn("no es válido", result.summary)

    def test_long_text_rejected(self):
        result = telegram.execute(
            {"action": "send", "text": "x" * 4001},
            _tg_context(settings=FakeSettings({"telegram_chat_id": "1"})))
        self.assertFalse(result.success)
        self.assertEqual(result.error, "text_too_long")

    def test_unknown_action_rejected(self):
        result = telegram.execute({"action": "read"}, _tg_context())
        self.assertEqual(result.error, "invalid_action")

    def test_cancelled(self):
        context = _tg_context()
        context.cancel_event.set()
        result = telegram.execute({"action": "me"}, context)
        self.assertEqual(result.error, "cancelled")


def _mail_context(settings=None, token="app-pass"):
    return SkillContext(data={
        "settings": settings if settings is not None else FakeSettings({
            "smtp_user": "yo@gmail.com"}),
        "secrets": FakeSecrets(token),
    })


class FakeSMTPServer:
    def __init__(self, fail_login=False):
        self.sent = []
        self.fail_login = fail_login

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def starttls(self, context=None):
        pass

    def login(self, user, password):
        if self.fail_login:
            import smtplib
            raise smtplib.SMTPAuthenticationError(535, b"bad password")

    def send_message(self, message):
        self.sent.append(message)


class EmailSendSkillTests(unittest.TestCase):
    def test_sends_with_gmail_defaults(self):
        server = FakeSMTPServer()
        with patch.object(email_send.smtplib, "SMTP",
                          return_value=server) as smtp_cls:
            result = email_send.execute(
                {"recipient": "amigo@ejemplo.com", "subject": "Hola",
                 "body": "Este es el cuerpo."},
                _mail_context())
        self.assertTrue(result.success, result.summary)
        self.assertTrue(result.verified)
        smtp_cls.assert_called_once()
        self.assertEqual(smtp_cls.call_args.args[:2],
                         ("smtp.gmail.com", 587))
        message = server.sent[0]
        self.assertEqual(message["To"], "amigo@ejemplo.com")
        self.assertEqual(message["From"], "yo@gmail.com")
        self.assertIn("Este es el cuerpo.", message.get_content())

    def test_port_465_uses_ssl(self):
        server = FakeSMTPServer()
        with patch.object(email_send.smtplib, "SMTP_SSL",
                          return_value=server) as ssl_cls:
            result = email_send.execute(
                {"recipient": "a@b.com", "subject": "s", "body": "b"},
                _mail_context(settings=FakeSettings({
                    "smtp_user": "a@b.com", "smtp_host": "mail.b.com",
                    "smtp_port": "465"})))
        self.assertTrue(result.success)
        self.assertEqual(ssl_cls.call_args.args[:2], ("mail.b.com", 465))

    def test_bad_recipient_rejected(self):
        for recipient in ("sin-arroba", "a@b", "", "x@y.com, mal@"):
            result = email_send.execute(
                {"recipient": recipient, "subject": "s", "body": "b"},
                _mail_context())
            self.assertFalse(result.success, recipient)

    def test_more_than_five_recipients_rejected(self):
        result = email_send.execute(
            {"recipient": ",".join(f"a{i}@b.com" for i in range(6)),
             "subject": "s", "body": "b"}, _mail_context())
        self.assertFalse(result.success)
        self.assertIn("Máximo 5", result.summary)

    def test_missing_fields_are_honest(self):
        for args in ({"subject": "s", "body": "b"},
                     {"recipient": "a@b.com", "body": "b"},
                     {"recipient": "a@b.com", "subject": "s"}):
            result = email_send.execute(args, _mail_context())
            self.assertFalse(result.success, args)

    def test_missing_password_is_honest(self):
        result = email_send.execute(
            {"recipient": "a@b.com", "subject": "s", "body": "b"},
            _mail_context(token=None))
        self.assertFalse(result.success)
        self.assertIn("guarda la clave de smtp", result.summary)

    def test_missing_user_is_honest(self):
        result = email_send.execute(
            {"recipient": "a@b.com", "subject": "s", "body": "b"},
            _mail_context(settings=FakeSettings({})))
        self.assertFalse(result.success)
        self.assertIn("smtp_user", result.summary)

    def test_auth_failure_suggests_app_password(self):
        server = FakeSMTPServer(fail_login=True)
        with patch.object(email_send.smtplib, "SMTP",
                          return_value=server):
            result = email_send.execute(
                {"recipient": "a@b.com", "subject": "s", "body": "b"},
                _mail_context())
        self.assertFalse(result.success)
        self.assertIn("contraseña de aplicación", result.summary)

    def test_cancelled(self):
        context = _mail_context()
        context.cancel_event.set()
        result = email_send.execute(
            {"recipient": "a@b.com", "subject": "s", "body": "b"}, context)
        self.assertEqual(result.error, "cancelled")

    def test_both_skills_load_from_registry(self):
        from aura.skill_registry import SkillRegistry

        registry = SkillRegistry(["aura/skills"])
        for skill_id, risk in (("telegram", 2), ("email_send", 2)):
            manifest = registry.manifests.get(skill_id)
            self.assertIsNotNone(manifest, skill_id)
            self.assertEqual(manifest.risk_level, risk, skill_id)


if __name__ == "__main__":
    unittest.main()
