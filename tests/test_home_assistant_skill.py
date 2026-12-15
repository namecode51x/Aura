"""Tests de la skill home_assistant: REST local con guardas de dominio."""

import unittest
from unittest.mock import patch

from aura.skill_registry import SkillContext
from aura.skills import home_assistant


class FakeResponse:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


class FakeSession:
    def __init__(self, responses=None):
        self.responses = list(responses or [])
        self.calls = []

    def request(self, method, url, headers=None, json=None, timeout=None):
        self.calls.append((method, url, headers, json))
        if not self.responses:
            return FakeResponse(200, {})
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class FakeSettings:
    def __init__(self, values=None):
        self.values = values or {}

    def get(self, key, default=None):
        return self.values.get(key, default)


class FakeSecrets:
    def __init__(self, token="token-ha"):
        self.token = token

    def get_key(self, provider):
        return self.token if provider == "home_assistant" else None


class FakeSecretsBroken(FakeSecrets):
    def get_key(self, provider):
        raise RuntimeError("keyring roto")


STATES = [
    {"entity_id": "light.sala", "state": "on",
     "attributes": {"friendly_name": "Luz sala"}},
    {"entity_id": "lock.puerta", "state": "locked",
     "attributes": {"friendly_name": "Puerta"}},
    {"entity_id": "climate.sala", "state": "22",
     "attributes": {"friendly_name": "Termostato",
                    "unit_of_measurement": "°C"}},
]


def _context(settings=None, secrets=None, session=None):
    return SkillContext(data={
        "settings": settings or FakeSettings(
            {"home_assistant_url": "http://homeassistant.local:8123"}),
        "secrets": secrets if secrets is not None else FakeSecrets(),
        "http_session": session or FakeSession(),
    })


class HomeAssistantSkillTests(unittest.TestCase):
    def test_lists_only_allowed_domains(self):
        session = FakeSession([FakeResponse(200, STATES)])
        result = home_assistant.execute({"action": "states"}, _context(
            session=session))
        self.assertTrue(result.success)
        self.assertTrue(result.verified)
        joined = "\n".join(result.evidence)
        self.assertIn("light.sala", joined)
        self.assertIn("climate.sala", joined)
        self.assertNotIn("lock.puerta", joined)

    def test_state_reads_one_entity(self):
        session = FakeSession([FakeResponse(200, {
            "entity_id": "light.sala", "state": "on",
            "attributes": {"friendly_name": "Luz sala"}})])
        result = home_assistant.execute(
            {"action": "state", "entity_id": "light.sala"},
            _context(session=session))
        self.assertTrue(result.success)
        self.assertIn("Luz sala", result.summary)

    def test_call_runs_service_and_verifies_state(self):
        state_after = FakeResponse(200, {
            "entity_id": "light.sala", "state": "on",
            "attributes": {}})
        session = FakeSession([FakeResponse(200, {}), state_after])
        result = home_assistant.execute(
            {"action": "call", "service": "light.turn_on",
             "entity_id": "light.sala", "brightness_pct": 60},
            _context(session=session))
        self.assertTrue(result.success, result.summary)
        self.assertTrue(result.verified)
        method, url, headers, payload = session.calls[0]
        self.assertEqual((method, url),
                         ("POST", "http://homeassistant.local:8123"
                          "/api/services/light.turn_on"))
        self.assertEqual(headers["Authorization"], "Bearer token-ha")
        self.assertEqual(payload, {"entity_id": "light.sala",
                                   "brightness_pct": 60})

    def test_lock_service_rejected(self):
        result = home_assistant.execute(
            {"action": "call", "service": "lock.unlock",
             "entity_id": "lock.puerta"}, _context())
        self.assertFalse(result.success)
        self.assertIn("no permitido", result.summary)
        self.assertIn("lock", result.summary)

    def test_config_services_rejected(self):
        result = home_assistant.execute(
            {"action": "call", "service": "homeassistant.restart",
             "entity_id": "homeassistant"}, _context())
        self.assertFalse(result.success)

    def test_invalid_entity_rejected(self):
        result = home_assistant.execute(
            {"action": "state", "entity_id": "sin punto"}, _context())
        self.assertFalse(result.success)
        self.assertIn("entity_id", result.summary)

    def test_missing_url_is_honest(self):
        result = home_assistant.execute(
            {"action": "states"}, _context(settings=FakeSettings({})))
        self.assertFalse(result.success)
        self.assertIn("home_assistant_url", result.summary)

    def test_missing_token_is_honest(self):
        result = home_assistant.execute(
            {"action": "states"}, _context(secrets=FakeSecrets(token=None)))
        self.assertFalse(result.success)
        self.assertIn("guarda la clave", result.summary)

    def test_broken_keyring_is_honest(self):
        result = home_assistant.execute(
            {"action": "states"}, _context(secrets=FakeSecretsBroken()))
        self.assertFalse(result.success)
        self.assertIn("Credential Manager", result.summary)

    def test_connection_error_is_honest(self):
        session = FakeSession([ConnectionError("sin red")])
        result = home_assistant.execute(
            {"action": "states"}, _context(session=session))
        self.assertFalse(result.success)
        self.assertIn("No pude conectar", result.summary)

    def test_server_error_is_honest(self):
        session = FakeSession([FakeResponse(401, {})])
        result = home_assistant.execute(
            {"action": "states"}, _context(session=session))
        self.assertFalse(result.success)
        self.assertIn("401", result.summary)

    def test_unknown_action_rejected(self):
        result = home_assistant.execute({"action": "flash"}, _context())
        self.assertFalse(result.success)
        self.assertEqual(result.error, "invalid_action")

    def test_cancelled_before_anything(self):
        context = _context()
        context.cancel_event.set()
        result = home_assistant.execute({"action": "states"}, context)
        self.assertEqual(result.error, "cancelled")

    def test_empty_home_reports_honestly(self):
        session = FakeSession([FakeResponse(200, [
            {"entity_id": "lock.puerta", "state": "locked",
             "attributes": {}}])])
        result = home_assistant.execute(
            {"action": "states"}, _context(session=session))
        self.assertTrue(result.success)
        self.assertIn("no vi dispositivos", result.summary)

    def test_skill_loads_from_registry(self):
        from aura.skill_registry import SkillRegistry

        registry = SkillRegistry(["aura/skills"])
        manifest = registry.manifests.get("home_assistant")
        self.assertIsNotNone(manifest)
        self.assertEqual(manifest.risk_level, 1)
        self.assertTrue(manifest.confirmation_required)


if __name__ == "__main__":
    unittest.main()
