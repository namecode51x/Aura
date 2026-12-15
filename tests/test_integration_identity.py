"""Pruebas de la comprobación de conexión sin credenciales en la salida."""

from unittest.mock import patch

from aura import integration_identity
from aura.integration_identity import check_integration
from aura.integrations import IntegrationError


class FakeSettings:
    def __init__(self, services=("notion", "ticktick", "gmail", "google_calendar",
                                 "microsoft_calendar", "github")):
        self.integrations = {service: True for service in services}

    def get(self, key, default=None):
        if key == "integrations":
            return dict(self.integrations)
        return default


class FakeSecrets:
    def __init__(self, values=None):
        self.values = dict(values or {})

    def get_integration_secret(self, integration):
        return self.values.get(integration)


def test_disconnected_service_is_rejected_without_calling_provider():
    result = check_integration("github", FakeSettings(services=()), FakeSecrets())
    assert result["ok"] is False
    assert "no está conectada" in result["error"]


def test_unknown_service_is_rejected():
    result = check_integration("otra", FakeSettings(), FakeSecrets())
    assert result["ok"] is False
    assert result["identity"] == ""
    assert result["error"]


def test_github_returns_login_and_name_without_token():
    token = "ghp_1234567890abcdefghijklmnopqrstuvwx"
    secrets = FakeSecrets({"github": token})
    with patch.object(integration_identity, "GitHubClient") as client_class:
        client_class.return_value.validate.return_value = {
            "login": "octocat", "name": "Octo Cat", "html_url": "",
        }
        result = check_integration("github", FakeSettings(), secrets)
    assert result["ok"] is True
    assert result["identity"] == "@octocat · Octo Cat"
    assert "verificada" in result["detail"]
    assert token not in str(result)


def test_github_missing_token_asks_to_reconnect():
    result = check_integration("github", FakeSettings(), FakeSecrets())
    assert result["ok"] is False
    assert "Vuelve a conectar" in result["error"]


def test_error_messages_mask_stored_token():
    token = "ghp_secretvalue1234567890abcdefghijkl"
    secrets = FakeSecrets({"github": token})
    with patch.object(integration_identity, "GitHubClient") as client_class:
        client_class.return_value.validate.side_effect = IntegrationError(
            f"GitHub: token rechazado ({token}).")
        result = check_integration("github", FakeSettings(), secrets)
    assert result["ok"] is False
    assert token not in str(result)
    assert "••••" in result["error"]


def test_notion_reports_workspace_and_resource_counts():
    secrets = FakeSecrets({"notion": "secret_notion_token_1234567890"})
    with (
        patch.object(integration_identity, "search_notion_pages", return_value=[{"id": "p"}]),
        patch.object(integration_identity, "list_notion_data_sources", return_value=[{"id": "d"}]),
        patch.object(integration_identity, "_notion_workspace", return_value="Mi espacio"),
    ):
        result = check_integration("notion", FakeSettings(), secrets)
    assert result["ok"] is True
    assert result["identity"] == "Notion · Mi espacio"
    assert "1 página(s)" in result["detail"]
    assert "1 base(s)" in result["detail"]


def test_ticktick_refreshes_token_and_counts_lists():
    secrets = FakeSecrets({"ticktick": "access-ticktick-123456"})
    with (
        patch.object(integration_identity, "refresh_if_expiring", return_value="access-ticktick-123456"),
        patch.object(integration_identity, "list_ticktick_projects",
                     return_value=[{"id": "1", "name": "Inbox", "kind": "TASK"},
                                   {"id": "2", "name": "Trabajo", "kind": "TASK"}]),
    ):
        result = check_integration("ticktick", FakeSettings(), secrets)
    assert result["ok"] is True
    assert result["identity"] == "Cuenta de TickTick"
    assert "2 lista(s)" in result["detail"]


def test_gmail_reports_unread_estimate():
    secrets = FakeSecrets({"gmail": "access-gmail-123456"})
    with (
        patch.object(integration_identity, "refresh_if_expiring", return_value="access-gmail-123456"),
        patch.object(integration_identity, "GoogleReadOnlyClient") as client_class,
    ):
        client_class.return_value.unread_mail.return_value = (3, [])
        result = check_integration("gmail", FakeSettings(), secrets)
    assert result["ok"] is True
    assert result["identity"] == "Cuenta de Google · Gmail"
    assert "3 correo(s)" in result["detail"]
    assert "Solo lectura" in result["detail"]


def test_google_calendar_reports_events_window():
    secrets = FakeSecrets({"google_calendar": "access-calendar-123456"})
    with (
        patch.object(integration_identity, "refresh_if_expiring", return_value="access-calendar-123456"),
        patch.object(integration_identity, "GoogleReadOnlyClient") as client_class,
    ):
        client_class.return_value.upcoming_events.return_value = []
        result = check_integration("google_calendar", FakeSettings(), secrets)
    assert result["ok"] is True
    assert result["identity"] == "Cuenta de Google · Calendar"
    assert "sin eventos" in result["detail"]
    arguments = client_class.return_value.upcoming_events.call_args.kwargs
    assert arguments["limit"] == 1
    assert (arguments["end"] - arguments["start"]).total_seconds() == 86400


def test_microsoft_calendar_checks_saved_authorization_only():
    secrets = FakeSecrets({"microsoft_calendar": "access-ms-123456"})
    with patch.object(integration_identity, "refresh_if_expiring",
                      return_value="access-ms-123456") as refresh:
        result = check_integration("microsoft_calendar", FakeSettings(), secrets)
    refresh.assert_called_once()
    assert result["ok"] is True
    assert result["identity"] == "Cuenta de Microsoft · Calendar"
    assert "sin consulta remota" in result["detail"]


def test_provider_error_is_returned_cleanly():
    secrets = FakeSecrets({"notion": "secret_notion_token_1234567890"})
    with patch.object(integration_identity, "search_notion_pages",
                      side_effect=IntegrationError("Notion: autorización rechazada (HTTP 401).")):
        result = check_integration("notion", FakeSettings(), secrets)
    assert result["ok"] is False
    assert "HTTP 401" in result["error"]
    assert "secret_notion_token" not in str(result)
