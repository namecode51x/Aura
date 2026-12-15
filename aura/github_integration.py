"""GitHub account integration with a personal access token.

The token lives only in Windows Credential Manager (``integration:github``).
Aura talks to the REST API v3 over HTTPS with a fixed host and exposes read
helpers plus issue creation for the explicit skills. The token is never
logged, echoed, or included in error messages.
"""

from __future__ import annotations

import re
from typing import Any

import requests

from aura.integrations import IntegrationError, _request

GITHUB_API = "https://api.github.com"
REQUEST_TIMEOUT = 15
_TOKEN_RE = re.compile(r"^[A-Za-z0-9_]{20,512}$")
_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")
_REPO_URL_RE = re.compile(
    r"^https?://(?:www\.)?github\.com/([^/\s]+)/([^/\s#?]+?)(?:\.git)?/?$",
    re.IGNORECASE)


class GitHubError(IntegrationError):
    """A GitHub call failed without exposing the token."""


def github_token_format_ok(token: str) -> bool:
    raw = str(token or "").strip()
    return bool(_TOKEN_RE.match(raw)) and not any(
        char in str(token or "") for char in "\r\n\0")


def normalize_repo(value: str) -> str:
    """Return owner/name from a repo name, SSH address, or GitHub URL."""
    raw = str(value or "").strip().rstrip("/")
    raw = re.sub(r"^git@github\.com:", "", raw, flags=re.IGNORECASE)
    raw = re.sub(r"\.git$", "", raw, flags=re.IGNORECASE)
    match = _REPO_URL_RE.match(raw)
    if match:
        raw = f"{match.group(1)}/{match.group(2)}"
    if not _REPO_RE.match(raw):
        raise GitHubError(
            "GitHub: el repositorio debe tener el formato propietario/nombre.")
    owner, name = raw.split("/", 1)
    if owner in {".", ".."} or name in {".", ".."} or name.startswith("."):
        raise GitHubError("GitHub: el repositorio no es válido.")
    return f"{owner}/{name}"


def _decode_repo(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "full_name": str(item.get("full_name") or ""),
        "private": bool(item.get("private")),
        "description": str(item.get("description") or ""),
        "language": str(item.get("language") or ""),
        "html_url": str(item.get("html_url") or ""),
        "updated_at": str(item.get("updated_at") or ""),
        "open_issues": int(item.get("open_issues_count") or 0),
    }


def _decode_issue(item: dict[str, Any]) -> dict[str, Any]:
    repository = str((item.get("repository") or {}).get("full_name") or "")
    if not repository:
        repo_url = str(item.get("repository_url") or "")
        marker = "/repos/"
        if marker in repo_url:
            repository = repo_url.split(marker, 1)[1]
    return {
        "number": int(item.get("number") or 0),
        "title": str(item.get("title") or ""),
        "state": str(item.get("state") or ""),
        "html_url": str(item.get("html_url") or ""),
        "repository": repository,
        "is_pull_request": item.get("pull_request") is not None,
        "author": str((item.get("user") or {}).get("login") or ""),
        "updated_at": str(item.get("updated_at") or ""),
    }


class GitHubClient:
    def __init__(self, token: str,
                 session: requests.Session | None = None) -> None:
        token = str(token or "").strip()
        if not github_token_format_ok(token):
            raise GitHubError("GitHub: el token no tiene un formato válido.")
        self.session = session or requests.Session()
        self.session.headers.update({
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "Aura-Desktop",
        })

    def _call(self, method: str, path: str, *, allow_list: bool = False,
              **kwargs: Any) -> Any:
        return _request(
            self.session, "GitHub", method, GITHUB_API + path,
            retryable=method == "GET", allow_list=allow_list, **kwargs)

    def validate(self) -> dict[str, Any]:
        data = self._call("GET", "/user")
        if not isinstance(data, dict) or not data.get("login"):
            raise GitHubError("GitHub: respuesta inesperada del servicio.")
        return {
            "login": str(data.get("login") or ""),
            "name": str(data.get("name") or ""),
            "html_url": str(data.get("html_url") or ""),
        }

    def repos(self, limit: int = 20) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 100))
        data = self._call(
            "GET", "/user/repos",
            params={"sort": "updated", "direction": "desc",
                    "per_page": limit,
                    "affiliation": "owner,collaborator,organization_member"},
            allow_list=True)
        if not isinstance(data, list):
            raise GitHubError("GitHub: respuesta inesperada del servicio.")
        return [_decode_repo(item) for item in data
                if isinstance(item, dict) and item.get("full_name")][:limit]

    def notifications(self, *, all_items: bool = False,
                      limit: int = 20) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 50))
        data = self._call(
            "GET", "/notifications",
            params={"all": "true" if all_items else "false",
                    "per_page": limit},
            allow_list=True)
        if not isinstance(data, list):
            raise GitHubError("GitHub: respuesta inesperada del servicio.")
        items: list[dict[str, Any]] = []
        for item in data:
            if not isinstance(item, dict):
                continue
            subject = item.get("subject") or {}
            repository = str(
                (item.get("repository") or {}).get("full_name") or "")
            items.append({
                "id": str(item.get("id") or ""),
                "repository": repository,
                "title": str(subject.get("title") or ""),
                "type": str(subject.get("type") or ""),
                "reason": str(item.get("reason") or ""),
                "unread": bool(item.get("unread")),
                "updated_at": str(item.get("updated_at") or ""),
            })
        return items[:limit]

    def issues(self, *, repo: str = "", limit: int = 20,
               state: str = "open") -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 50))
        if state not in {"open", "closed", "all"}:
            state = "open"
        if repo:
            full_name = normalize_repo(repo)
            data = self._call(
                "GET", f"/repos/{full_name}/issues",
                params={"state": state, "per_page": limit,
                        "sort": "updated", "direction": "desc"},
                allow_list=True)
        else:
            data = self._call(
                "GET", "/issues",
                params={"filter": "assigned", "state": state,
                        "per_page": limit, "sort": "updated",
                        "direction": "desc"},
                allow_list=True)
        if not isinstance(data, list):
            raise GitHubError("GitHub: respuesta inesperada del servicio.")
        return [_decode_issue(item) for item in data
                if isinstance(item, dict) and item.get("number")][:limit]

    def create_issue(self, repo: str, title: str,
                     body: str = "") -> dict[str, Any]:
        full_name = normalize_repo(repo)
        clean_title = " ".join(str(title or "").split())[:256]
        if not clean_title:
            raise GitHubError("GitHub: el issue necesita un título.")
        payload: dict[str, Any] = {"title": clean_title}
        if (body or "").strip():
            payload["body"] = str(body).strip()[:65000]
        data = self._call(
            "POST", f"/repos/{full_name}/issues", json=payload)
        if not isinstance(data, dict) or not data.get("html_url"):
            raise GitHubError("GitHub: no pude verificar el issue creado.")
        return {
            "number": int(data.get("number") or 0),
            "title": str(data.get("title") or clean_title),
            "html_url": str(data.get("html_url") or ""),
            "repository": full_name,
        }
