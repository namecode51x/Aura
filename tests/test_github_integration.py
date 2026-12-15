import unittest
from types import SimpleNamespace
from unittest.mock import patch

from aura import github_integration
from aura.github_integration import (
    GitHubClient,
    GitHubError,
    github_token_format_ok,
    normalize_repo,
)
from aura.secrets import SecretStore
from aura.skill_registry import SkillContext
from aura.skills import github_create_issue, github_overview


class FakeResponse:
    def __init__(self, data, status=200):
        self.data = data
        self.status_code = status
        self.ok = status < 400
        self.headers = {}

    def json(self):
        return self.data


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.headers = {}
        self.calls = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


class DictKeyring:
    def __init__(self):
        self.store = {}

    def get_password(self, service, user):
        return self.store.get(f"{service}:{user}")

    def set_password(self, service, user, value):
        self.store[f"{service}:{user}"] = value

    def delete_password(self, service, user):
        self.store.pop(f"{service}:{user}", None)


TOKEN = "ghp_" + "a1b2c3d4e5" * 4


class TokenAndRepoFormatTests(unittest.TestCase):
    def test_token_format(self):
        self.assertTrue(github_token_format_ok(TOKEN))
        self.assertTrue(github_token_format_ok("github_pat_" + "x" * 30))
        self.assertFalse(github_token_format_ok("short"))
        self.assertFalse(github_token_format_ok(TOKEN + "\n"))
        self.assertFalse(github_token_format_ok("token with space " * 3))

    def test_normalize_repo_accepts_web_and_ssh_forms(self):
        self.assertEqual(normalize_repo("owner/repo"), "owner/repo")
        self.assertEqual(
            normalize_repo("https://github.com/owner/repo.git"), "owner/repo")
        self.assertEqual(
            normalize_repo("git@github.com:owner/repo.git"), "owner/repo")
        with self.assertRaises(GitHubError):
            normalize_repo("owner")

    def test_integration_secret_is_allowed_and_not_a_provider_key(self):
        secrets = SecretStore(service="AURA", backend=DictKeyring())
        secrets.set_integration_oauth_tokens("github", TOKEN, "", None)
        self.assertEqual(secrets.get_integration_secret("github"), TOKEN)
        self.assertFalse(secrets.status()["github"])
        self.assertIsNone(secrets.get_key("github"))


class ClientTests(unittest.TestCase):
    def test_validate_repos_issues_and_create_issue(self):
        session = FakeSession([
            FakeResponse({"login": "octo", "name": "Octo Cat"}),
            FakeResponse([
                {"full_name": "octo/aura", "private": True,
                 "language": "Python", "open_issues_count": 3},
                {"full_name": "octo/web", "private": False},
            ]),
            FakeResponse([
                {"number": 7, "title": "Arreglar build",
                 "state": "open", "html_url": "https://github.com/o/r/7",
                 "repository_url": "https://api.github.com/repos/octo/aura",
                 "user": {"login": "octo"}},
            ]),
            FakeResponse({"number": 12, "title": "Nuevo issue",
                          "html_url": "https://github.com/octo/aura/issues/12"}),
        ])
        client = GitHubClient(TOKEN, session=session)
        self.assertEqual(client.validate()["login"], "octo")
        repos = client.repos(limit=5)
        self.assertEqual([repo["full_name"] for repo in repos],
                         ["octo/aura", "octo/web"])
        self.assertTrue(repos[0]["private"])
        issues = client.issues(limit=5)
        self.assertEqual(issues[0]["repository"], "octo/aura")
        self.assertEqual(issues[0]["number"], 7)
        created = client.create_issue("octo/aura", "Nuevo issue", "detalle")
        self.assertEqual(created["number"], 12)
        self.assertEqual(session.calls[0][1],
                         "https://api.github.com/user")
        self.assertEqual(session.calls[-1][0], "POST")
        self.assertEqual(session.calls[-1][1],
                         "https://api.github.com/repos/octo/aura/issues")


class SkillTests(unittest.TestCase):
    def _context(self, client):
        app = SimpleNamespace(_github_client=lambda: client)
        return SkillContext(data={"app": app})

    def test_overview_requires_connection(self):
        result = github_overview.execute({}, self._context(None))
        self.assertFalse(result.success)
        self.assertEqual(result.error, "github_not_connected")

    def test_overview_formats_repos_issues_and_notifications(self):
        session = FakeSession([
            FakeResponse([{"full_name": "octo/aura", "language": "Python"}]),
            FakeResponse([{"id": "1", "repository": {"full_name": "octo/aura"},
                           "subject": {"title": "Revisar PR", "type": "PullRequest"},
                           "unread": True}]),
            FakeResponse([{"number": 7, "title": "Arreglar build",
                           "html_url": "https://github.com/o/r/7",
                           "repository_url": "https://api.github.com/repos/octo/aura",
                           "pull_request": {}}]),
        ])
        result = github_overview.execute(
            {"section": "todo", "limit": 3},
            self._context(GitHubClient(TOKEN, session=session)))
        self.assertTrue(result.success)
        self.assertIn("octo/aura (público · Python)", result.summary)
        self.assertIn("[PullRequest] octo/aura: Revisar PR", result.summary)
        self.assertIn("PR #7 · octo/aura: Arreglar build", result.summary)

    def test_create_issue_skill(self):
        session = FakeSession([
            FakeResponse({"number": 5, "title": "Bug",
                          "html_url": "https://github.com/octo/aura/issues/5"}),
        ])
        result = github_create_issue.execute(
            {"repo": "octo/aura", "title": "Bug", "body": "detalle"},
            self._context(GitHubClient(TOKEN, session=session)))
        self.assertTrue(result.success)
        self.assertIn("issues/5", result.summary)
        missing = github_create_issue.execute(
            {"repo": "octo/aura"}, self._context(None))
        self.assertFalse(missing.success)


class AppConnectTests(unittest.TestCase):
    def _fake_app(self):
        settings = {"integrations": {}}
        secrets = SecretStore(service="AURA", backend=DictKeyring())
        messages = []
        audits = []
        app = SimpleNamespace(
            settings=SimpleNamespace(
                get=lambda key, default=None: settings.get(key, default),
                set=lambda key, value: settings.__setitem__(key, value)),
            secrets=secrets,
            db=SimpleNamespace(audit=lambda *args: audits.append(args)),
            log=SimpleNamespace(warning=lambda *a, **k: None),
            _chat_message=lambda *args, **kwargs: messages.append(args),
            _github_connection_error="",
        )
        from aura.app import AuraApp
        app._github_token = lambda: AuraApp._github_token(app)
        app._github_client = lambda: AuraApp._github_client(app)
        return app, secrets, messages

    def test_connect_validates_and_stores_token(self):
        from aura.app import AuraApp
        app, secrets, messages = self._fake_app()
        with patch.object(github_integration.GitHubClient, "validate",
                          return_value={"login": "octo"}):
            ok = AuraApp._connect_github_token(app, TOKEN)
        self.assertTrue(ok)
        self.assertEqual(secrets.get_integration_secret("github"), TOKEN)
        self.assertTrue(app.settings.get("integrations")["github"])
        self.assertIn("octo", messages[-1][1])
        self.assertNotIn(TOKEN, messages[-1][1])
        self.assertIsNotNone(AuraApp._github_client(app))
        self.assertEqual(AuraApp._github_token(app), TOKEN)

    def test_connect_rejects_bad_token_without_saving(self):
        from aura.app import AuraApp
        app, secrets, messages = self._fake_app()
        ok = AuraApp._connect_github_token(app, "bad token")
        self.assertFalse(ok)
        self.assertIsNone(secrets.get_integration_secret("github"))
        self.assertIn("formato", messages[-1][1])


if __name__ == "__main__":
    unittest.main()
