"""Upload a local video to YouTube via the official Data API v3 using OAuth.

The skill only acts after the user has configured a Google Cloud OAuth client in
Credential Manager and explicitly confirms the action. It never writes secrets to
settings.json or SQLite. External results are treated as untrusted data.
"""

from __future__ import annotations

import json
import mimetypes
import os
import time
from pathlib import Path

import requests

from aura.integration_oauth import authorization_url, exchange_code, refresh_if_expiring
from aura.secrets import SecretStore
from aura.skill_registry import SkillContext, SkillResult

YOUTUBE_UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos"


def _known_dirs() -> list[Path]:
    home = Path.home()
    roots: list[Path] = [
        home / "Desktop",
        home / "Documents",
        home / "Downloads",
        home / "Videos",
        home / "OneDrive",
    ]
    seen: set[Path] = set()
    ordered: list[Path] = []
    for candidate in roots:
        resolved = candidate.expanduser()
        if resolved not in seen and resolved.exists():
            seen.add(resolved)
            ordered.append(resolved)
    return ordered


def _valid_local_video(file_path: str) -> Path:
    raw = (file_path or "").strip()
    if not raw:
        raise ValueError("Falta la ruta del archivo de video.")
    candidate = Path(raw).expanduser()
    if not candidate.is_file():
        raise ValueError(f"No encontré ese archivo: {candidate}")
    if not candidate.suffix.lower():
        raise ValueError("Solo acepto archivos de video con extensión conocida.")
    allowed = _known_dirs()
    if not allowed:
        return candidate
    resolved = candidate.resolve(strict=False)
    if not any(resolved.is_relative_to(root.resolve(strict=False)) for root in allowed if root.exists()):
        raise ValueError("Solo puedo subir videos desde carpetas conocidas del usuario.")
    return candidate


def _oauth_client() -> tuple[str, str]:
    store = SecretStore()
    client = store.get_integration_oauth_client("youtube")
    if not client:
        raise ValueError(
            "Falta la app OAuth de Google para YouTube en Credential Manager. "
            "Configura client_id/client_secret para 'youtube'."
        )
    return client


def _token() -> str:
    store = SecretStore()
    client = store.get_integration_oauth_client("youtube")
    if client is None:
        raise ValueError("La app OAuth de YouTube aún no está configurada.")
    token = store.get_integration_secret("youtube")
    if token:
        return refresh_if_expiring("youtube", store)
    raise ValueError(
        "Falta el token OAuth de YouTube. Primero genera el enlace de autorización en el navegador."
    )


def _auth_url() -> str:
    client_id, _ = _oauth_client()
    return authorization_url(
        "youtube",
        client_id,
        "http://localhost:8000/oauth/youtube/callback",
        f"aura-youtube-{int(time.time())}",
    )


def _save_exchange(code: str, redirect_uri: str) -> dict[str, str | int]:
    client_id, client_secret = _oauth_client()
    tokens = exchange_code("youtube", client_id, client_secret, code, redirect_uri)
    store = SecretStore()
    store.set_integration_oauth_tokens(
        "youtube",
        tokens["access_token"],
        tokens.get("refresh_token", ""),
        tokens.get("expires_in"),
    )
    return tokens


def _upload_video(file_path: str, title: str, description: str, tags: list[str], visibility: str) -> dict[str, object]:
    path = _valid_local_video(file_path)
    file_size = path.stat().st_size
    mime_type, _ = mimetypes.guess_type(path.name)
    mime_type = mime_type or "application/octet-stream"
    metadata = {
        "snippet": {
            "title": title,
            "description": description or "",
            "tags": [tag.strip() for tag in tags if tag and tag.strip()][:50],
            "categoryId": "22",
        },
        "status": {"privacyStatus": visibility if visibility in {"public", "private", "unlisted"} else "private"},
    }

    headers = {
        "Authorization": f"Bearer {_token()}",
        "X-Upload-Content-Length": str(file_size),
        "X-Upload-Content-Type": mime_type,
        "Content-Type": "application/json; charset=UTF-8",
    }
    with path.open("rb") as handle:
        payload = handle.read()

    init = requests.post(
        YOUTUBE_UPLOAD_URL + "?part=snippet,status",
        data=json.dumps(metadata, ensure_ascii=False).encode("utf-8"),
        headers=headers,
        timeout=60,
    )
    if init.status_code not in {200, 201}:
        raise ValueError(f"YouTube rechazó el inicio de la subida (HTTP {init.status_code}): {init.text[:400]}")
    location = init.headers.get("Location")
    if not location:
        raise ValueError("YouTube no devolvió el enlace de subida resumible.")

    upload = requests.put(
        location,
        data=payload,
        headers={
            "Authorization": f"Bearer {_token()}",
            "Content-Type": mime_type,
            "Content-Length": str(len(payload)),
        },
        timeout=180,
    )
    if upload.status_code not in {200, 201}:
        raise ValueError(f"La subida falló en YouTube (HTTP {upload.status_code}): {upload.text[:400]}")
    try:
        body = upload.json()
    except ValueError:
        body = {"raw": upload.text[:500]}
    return body


def execute(arguments: dict, context: SkillContext) -> SkillResult:
    if context.cancel_event.is_set():
        return SkillResult(False, [], "Acción cancelada.", "cancelled")
    action = str(arguments.get("action") or "status").strip().lower()

    if action == "status":
        store = SecretStore()
        client = store.get_integration_oauth_client("youtube")
        token = store.get_integration_secret("youtube")
        return SkillResult(
            True,
            [f"oauth_configured={bool(client)}", f"token_present={bool(token)}"],
            "La integración de YouTube está preparada para subir videos con OAuth en el navegador; sin proyecto OAuth verificado no se puede prometer subida en vivo.",
            verified=bool(client and token),
        )

    if action == "auth_url":
        try:
            url = _auth_url()
        except ValueError as exc:
            return SkillResult(False, [], str(exc), "youtube_oauth_missing")
        return SkillResult(
            True,
            [url],
            "Abre esta URL en tu navegador para autorizar la subida de videos a tu canal de YouTube:\n" + url,
            verified=False,
        )

    if action == "exchange_code":
        code = str(arguments.get("code") or "").strip()
        redirect_uri = str(arguments.get("redirect_uri") or "http://localhost:8000/oauth/youtube/callback").strip()
        if not code:
            return SkillResult(False, [], "Falta el código OAuth devuelto por Google.", "missing_oauth_code")
        try:
            tokens = _save_exchange(code, redirect_uri)
        except ValueError as exc:
            return SkillResult(False, [], str(exc), "youtube_oauth_exchange_failed")
        return SkillResult(
            True,
            [json.dumps({"access_token_present": bool(tokens.get("access_token")), "expires_in": tokens.get("expires_in")}, ensure_ascii=False)],
            "Autorización de YouTube guardada en Credential Manager. Ya puedes subir videos con OAuth.",
            verified=True,
        )

    if action == "upload":
        file_path = str(arguments.get("file_path") or "").strip()
        title = str(arguments.get("title") or "").strip()
        description = str(arguments.get("description") or "").strip()
        tags = arguments.get("tags") or []
        visibility = str(arguments.get("visibility") or "private").strip().lower()
        if not title:
            return SkillResult(False, [], "Falta el título del video que quieres subir.", "missing_title")
        if not file_path:
            return SkillResult(False, [], "Falta la ruta del archivo de video.", "missing_file")
        try:
            result = _upload_video(file_path, title, description, tags if isinstance(tags, list) else [str(tags)], visibility)
        except (ValueError, requests.RequestException) as exc:
            return SkillResult(False, [], str(exc), "youtube_upload_failed")
        return SkillResult(
            True,
            [json.dumps(result, ensure_ascii=False)],
            f"Subida de YouTube de '{title}' enviada con visibilidad {visibility}. La API respondió con metadatos del video; verifica el canal para confirmar que quedó publicado.",
            verified=False,
        )

    return SkillResult(False, [], "Acción no soportada: usa status, auth_url, exchange_code o upload.", "unsupported_action")
