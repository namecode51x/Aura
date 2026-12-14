import unittest

from aura.secrets import PROVIDER_IDS, FailingKeyring, SecretStore


class DictKeyring:
    """Minimal keyring stand-in mirroring the real API surface."""

    def __init__(self, store=None):
        self.store = store or {}

    def get_password(self, service, user):
        return self.store.get(f"{service}:{user}")

    def set_password(self, service, user, value):
        self.store[f"{service}:{user}"] = value

    def delete_password(self, service, user):
        self.store.pop(f"{service}:{user}", None)


class SecretStoreTests(unittest.TestCase):
    def setUp(self):
        self.store = {}
        self.backend = DictKeyring(self.store)
        self.secrets = SecretStore(service="AURA", backend=self.backend)

    def test_set_get_delete_roundtrip(self):
        self.secrets.set_key("groq", " gsk_abc123  ")
        self.assertEqual(self.secrets.get_key("groq"), "gsk_abc123")
        self.assertTrue(self.secrets.delete_key("groq"))
        self.assertIsNone(self.secrets.get_key("groq"))
        self.assertFalse(self.secrets.delete_key("groq"))   # already gone

    def test_get_none_for_missing_or_blank(self):
        self.assertIsNone(self.secrets.get_key("groq"))
        # blank can get into the vault externally; it must read as None
        self.backend.store["AURA:groq"] = "   "
        self.assertIsNone(self.secrets.get_key("groq"))

    def test_set_empty_key_rejected(self):
        with self.assertRaises(ValueError):
            self.secrets.set_key("groq", "   ")

    def test_unknown_provider_rejected_everywhere(self):
        for call in (
            lambda: self.secrets.get_key("anthropic"),
            lambda: self.secrets.set_key("anthropic", "sk-x"),
            lambda: self.secrets.delete_key("anthropic"),
        ):
            with self.assertRaises(ValueError):
                call()

    def test_status_reports_only_booleans(self):
        status = self.secrets.status()
        self.assertEqual(sorted(status.keys()), sorted(PROVIDER_IDS))
        self.assertFalse(status["groq"])
        self.assertFalse(status["openrouter"])
        self.secrets.set_key("openrouter", "or-key")
        self.assertTrue(self.secrets.status()["openrouter"])

    def test_service_namespacing(self):
        # the same fake backend used under another service must stay isolated
        other = SecretStore(service="OTHER", backend=self.backend)
        self.secrets.set_key("groq", "sk-aura")
        self.assertIsNone(other.get_key("groq"))
        other.set_key("groq", "sk-other")
        self.assertEqual(self.secrets.get_key("groq"), "sk-aura")

    def test_integration_secrets_are_separate_from_provider_status(self):
        self.secrets.set_integration_secret("notion", "secret_notion")
        self.secrets.set_integration_secret("ticktick", "ticktick-token")
        self.assertEqual(
            self.secrets.get_integration_secret("notion"), "secret_notion")
        self.assertEqual(
            self.secrets.get_integration_secret("ticktick"), "ticktick-token")
        self.assertEqual(sorted(self.secrets.status()), sorted(PROVIDER_IDS))
        self.assertTrue(self.secrets.delete_integration_secret("notion"))
        self.assertIsNone(self.secrets.get_integration_secret("notion"))
        self.assertFalse(self.secrets.delete_integration_secret("notion"))

    def test_unknown_integration_rejected(self):
        for call in (
            lambda: self.secrets.get_integration_secret("unsupported"),
            lambda: self.secrets.set_integration_secret("unsupported", "token"),
            lambda: self.secrets.delete_integration_secret("unsupported"),
            lambda: self.secrets.get_integration_oauth_client("unsupported"),
        ):
            with self.assertRaises(ValueError):
                call()

    def test_oauth_configuration_and_tokens_stay_in_keyring(self):
        self.secrets.set_integration_oauth_client(
            "notion", "client-id", "client-secret-long")
        self.assertEqual(
            self.secrets.get_integration_oauth_client("notion"),
            ("client-id", "client-secret-long"))
        self.secrets.set_integration_oauth_tokens(
            "notion", "access-token", "refresh-token", 3600)
        self.assertEqual(
            self.secrets.get_integration_secret("notion"), "access-token")
        self.assertEqual(
            self.secrets.get_integration_oauth_refresh("notion"),
            "refresh-token")
        self.assertIsInstance(
            self.secrets.get_integration_oauth_expiry("notion"), int)
        self.secrets.delete_integration_secret("notion")
        self.assertIsNone(self.secrets.get_integration_secret("notion"))
        self.assertIsNone(self.secrets.get_integration_oauth_refresh("notion"))
        self.assertIsNone(self.secrets.get_integration_oauth_expiry("notion"))
        self.assertEqual(
            self.secrets.get_integration_oauth_client("notion"),
            ("client-id", "client-secret-long"))

    def test_desktop_google_oauth_client_can_use_pkce_without_a_secret(self):
        self.secrets.set_integration_oauth_client("gmail", "google-client-id", "")
        self.assertEqual(
            self.secrets.get_integration_oauth_client("gmail"),
            ("google-client-id", ""))
        self.assertNotIn("AURA:integration:gmail:client_secret", self.backend.store)

    def test_microsoft_delta_cursor_is_only_stored_in_credential_manager(self):
        state = '{"window":"next-week","delta_link":"https://graph.microsoft.com"}'
        self.secrets.set_integration_state(
            "microsoft_calendar", "calendar_delta_state", state)

        self.assertEqual(
            self.secrets.get_integration_state(
                "microsoft_calendar", "calendar_delta_state"),
            state)
        self.assertTrue(
            self.secrets.delete_integration_secret("microsoft_calendar"))
        self.assertIsNone(self.secrets.get_integration_state(
            "microsoft_calendar", "calendar_delta_state"))

    def test_integration_state_is_allowlisted_and_bounded(self):
        with self.assertRaises(ValueError):
            self.secrets.set_integration_state(
                "gmail", "calendar_delta_state", "state")
        with self.assertRaises(ValueError):
            self.secrets.set_integration_state(
                "microsoft_calendar", "unknown", "state")
        with self.assertRaises(ValueError):
            self.secrets.set_integration_state(
                "microsoft_calendar", "calendar_delta_state",
                "x" * 16_385)

    def test_oauth_broker_key_stays_in_keyring_and_validates_length(self):
        key = "a" * 43
        self.secrets.set_oauth_broker_key("ticktick", key)
        self.assertEqual(self.secrets.get_oauth_broker_key("ticktick"), key)
        self.assertEqual(
            self.backend.store["AURA:oauth-broker:ticktick:api-key"], key)
        with self.assertRaises(ValueError):
            self.secrets.set_oauth_broker_key("ticktick", "short")
        with self.assertRaises(ValueError):
            self.secrets.get_oauth_broker_key("notion")
        self.assertTrue(self.secrets.delete_oauth_broker_key("ticktick"))
        self.assertIsNone(self.secrets.get_oauth_broker_key("ticktick"))
        self.assertFalse(self.secrets.delete_oauth_broker_key("ticktick"))

    def test_youtube_twitch_and_kick_credentials_stay_in_keyring(self):
        self.secrets.set_key("youtube", "youtube-api-key")
        self.assertEqual(self.secrets.get_key("youtube"), "youtube-api-key")
        self.secrets.set_twitch_app_client("twitch-id", "twitch-secret-value")
        self.assertEqual(
            self.secrets.get_twitch_app_client(),
            ("twitch-id", "twitch-secret-value"))
        self.assertTrue(self.secrets.delete_twitch_app_client())
        self.assertIsNone(self.secrets.get_twitch_app_client())
        self.secrets.set_kick_app_client("kick-id", "kick-secret-value")
        self.assertEqual(
            self.secrets.get_kick_app_client(),
            ("kick-id", "kick-secret-value"))
        with self.assertRaises(ValueError):
            self.secrets.set_kick_app_client("kick-id", "short")
        self.assertTrue(self.secrets.delete_kick_app_client())
        self.assertIsNone(self.secrets.get_kick_app_client())

    def test_failing_keyring_raises_honest_errors(self):
        secrets = SecretStore(service="AURA", backend=FailingKeyring())
        with self.assertRaises(RuntimeError):
            _ = secrets.get_key("groq")


if __name__ == "__main__":
    unittest.main()
