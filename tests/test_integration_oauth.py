import time
import unittest
from urllib.parse import parse_qs, urlsplit
from unittest import mock

from aura import integration_oauth
from aura.integration_oauth import OAuthError


class OAuthTests(unittest.TestCase):
    def test_broker_start_sends_private_api_key_and_validates_authorize_host(self):
        response = mock.Mock(ok=True, status_code=200)
        response.json.return_value = {
            "authorize_url":
                "https://ticktick.com/oauth/authorize?state=secure"}
        api_key = "private-broker-key-0123456789-abcdefgh"
        with mock.patch.object(
                integration_oauth.requests, "post",
                return_value=response) as post:
            url = integration_oauth.start_broker_flow(
                "https://aura.example.workers.dev", api_key,
                "a" * 64, "local-state-abcdefghijklmnopqrstuvwxyz012345",
                "http://localhost:8737/oauth/callback/ticktick")
        self.assertEqual(url, response.json.return_value["authorize_url"])
        self.assertEqual(post.call_args.args[0],
                         "https://aura.example.workers.dev/v1/start")
        authorization = post.call_args.kwargs["headers"]["Authorization"]
        self.assertTrue(authorization.startswith("Bearer "))
        self.assertEqual(authorization[7:], api_key)
        self.assertEqual(post.call_args.kwargs["json"]["flow_id"], "a" * 64)

    def test_broker_rejects_non_https_endpoint_and_non_ticktick_url(self):
        with self.assertRaises(OAuthError):
            integration_oauth.start_broker_flow(
                "http://aura.example.workers.dev", "private-key",
                "a" * 64, "local-state-abcdefghijklmnopqrstuvwxyz012345",
                "http://localhost:8737/oauth/callback/ticktick")

        response = mock.Mock(ok=True, status_code=200)
        response.json.return_value = {
            "authorize_url": "https://attacker.example/oauth"}
        with mock.patch.object(
                integration_oauth.requests, "post", return_value=response):
            with self.assertRaises(OAuthError):
                integration_oauth.start_broker_flow(
                    "https://aura.example.workers.dev", "private-key",
                    "a" * 64,
                    "local-state-abcdefghijklmnopqrstuvwxyz012345",
                    "http://localhost:8737/oauth/callback/ticktick")

    def test_provider_authorization_urls_include_state_and_callback(self):
        redirect_uri = "http://localhost:8737/oauth/callback/notion"
        for service in ("notion", "ticktick", "gmail", "google_calendar"):
            with self.subTest(service=service):
                url = integration_oauth.authorization_url(
                    service, "client id", redirect_uri, "random-state")
                parsed = urlsplit(url)
                query = parse_qs(parsed.query)
                self.assertEqual(query["state"], ["random-state"])
                self.assertEqual(query["redirect_uri"], [redirect_uri])
                self.assertEqual(query["client_id"], ["client id"])
                if service == "notion":
                    self.assertEqual(parsed.netloc, "api.notion.com")
                elif service == "ticktick":
                    self.assertEqual(parsed.netloc, "ticktick.com")
                    self.assertEqual(query["scope"], ["tasks:read tasks:write"])
                else:
                    self.assertEqual(parsed.netloc, "accounts.google.com")
                    expected_scope = (
                        "https://www.googleapis.com/auth/gmail.metadata"
                        if service == "gmail" else
                        "https://www.googleapis.com/auth/calendar.readonly")
                    self.assertEqual(query["scope"], [expected_scope])

    def test_token_exchange_uses_oauth_client_and_validates_response(self):
        response = mock.Mock(ok=True)
        response.json.return_value = {
            "access_token": "access", "refresh_token": "refresh",
            "expires_in": 3600,
        }
        with mock.patch.object(
                integration_oauth.requests, "post",
                return_value=response) as post:
            tokens = integration_oauth.exchange_code(
                "notion", "client", "client-secret", "auth-code",
                "http://localhost:8737/oauth/callback/notion")
        self.assertEqual(tokens["access_token"], "access")
        self.assertEqual(tokens["refresh_token"], "refresh")
        self.assertEqual(tokens["expires_in"], 3600)
        self.assertEqual(post.call_args.kwargs["auth"],
                         ("client", "client-secret"))
        self.assertEqual(
            post.call_args.kwargs["json"]["grant_type"], "authorization_code")

    def test_provider_failure_does_not_expose_response_body(self):
        response = mock.Mock(ok=False, status_code=401)
        response.text = "client-secret"
        with mock.patch.object(
                integration_oauth.requests, "post", return_value=response):
            with self.assertRaises(OAuthError) as caught:
                integration_oauth.exchange_code(
                    "ticktick", "client", "client-secret", "code",
                    "http://localhost:8737/oauth/callback/ticktick")
        self.assertNotIn("client-secret", str(caught.exception))
        self.assertIn("401", str(caught.exception))

    def test_expiring_credentials_are_refreshed_and_rotated(self):
        secrets = mock.Mock()
        secrets.get_integration_secret.return_value = "old-access"
        secrets.get_integration_oauth_expiry.return_value = int(time.time()) - 1
        secrets.get_integration_oauth_refresh.return_value = "old-refresh"
        secrets.get_integration_oauth_client.return_value = (
            "client-id", "client-secret")
        with mock.patch.object(
                integration_oauth, "refresh_access_token",
                return_value={"access_token": "new-access",
                              "refresh_token": "new-refresh",
                              "expires_in": 600}) as refresh:
            access_token = integration_oauth.refresh_if_expiring(
                "notion", secrets)
        self.assertEqual(access_token, "new-access")
        refresh.assert_called_once_with(
            "notion", "client-id", "client-secret", "old-refresh")
        secrets.set_integration_oauth_tokens.assert_called_once_with(
            "notion", "new-access", "new-refresh", 600)

    def test_google_refresh_uses_google_token_endpoint(self):
        response = mock.Mock(ok=True)
        response.json.return_value = {"access_token": "fresh-access"}
        with mock.patch.object(
                integration_oauth.requests, "post",
                return_value=response) as post:
            tokens = integration_oauth.refresh_access_token(
                "gmail", "client-id", "", "refresh")
        self.assertEqual(tokens["access_token"], "fresh-access")
        self.assertEqual(post.call_args.args[0], integration_oauth.YOUTUBE_TOKEN_URL)
        self.assertEqual(post.call_args.kwargs["data"]["grant_type"], "refresh_token")
        self.assertNotIn("client_secret", post.call_args.kwargs["data"])

    def test_microsoft_calendar_refresh_uses_public_client_form_without_secret(self):
        response = mock.Mock(ok=True)
        response.json.return_value = {
            "access_token": "fresh-access", "refresh_token": "rotated-refresh",
            "expires_in": 3600,
        }
        with mock.patch.object(
                integration_oauth.requests, "post",
                return_value=response) as post:
            tokens = integration_oauth.refresh_access_token(
                "microsoft_calendar", "public-client-id", "", "refresh")

        self.assertEqual(tokens["access_token"], "fresh-access")
        self.assertEqual(tokens["refresh_token"], "rotated-refresh")
        self.assertEqual(post.call_args.args[0],
                         integration_oauth.MICROSOFT_TOKEN_URL)
        self.assertEqual(post.call_args.kwargs["data"]["client_id"],
                         "public-client-id")
        self.assertEqual(
            post.call_args.kwargs["data"]["scope"],
            "offline_access Calendars.Read")
        self.assertNotIn("auth", post.call_args.kwargs)
        self.assertNotIn(
            "client_secret", post.call_args.kwargs["data"])


if __name__ == "__main__":
    unittest.main()
