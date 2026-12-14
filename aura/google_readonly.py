"""Minimal, read-only Google data used by Aura's local briefing.

Only Gmail headers (sender, subject, date) and Calendar event title/times are
read. Message bodies, descriptions, attendees and attachments are never
requested. The module returns transient data and never writes it to Aura DB.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote

import requests

from aura.dates_es import get_zone
from aura.integrations import IntegrationError

GOOGLE_API = "https://www.googleapis.com"
REQUEST_TIMEOUT = 12
MAX_EVENTS = 8
MAX_PLANNER_EVENTS = 100
MAX_EMAILS = 8


def _api_json(session: requests.Session, service: str, url: str,
              *, params: dict[str, Any] | None = None) -> dict[str, Any]:
    try:
        response = session.get(url, params=params, timeout=REQUEST_TIMEOUT)
    except requests.RequestException as exc:
        raise IntegrationError(
            f"{service}: no se pudo conectar; revisa internet e inténtalo de nuevo."
        ) from exc
    if not response.ok:
        if response.status_code in (401, 403):
            message = "la autorización venció o no tiene permisos de lectura."
        elif response.status_code == 404:
            message = "la cuenta no encontró ese recurso."
        elif response.status_code == 429:
            message = "Google limitó temporalmente las solicitudes."
        else:
            message = f"Google respondió HTTP {response.status_code}."
        raise IntegrationError(f"{service}: {message}")
    try:
        data = response.json()
    except (ValueError, TypeError) as exc:
        raise IntegrationError(f"{service}: respuesta inválida de Google.") from exc
    if not isinstance(data, dict):
        raise IntegrationError(f"{service}: respuesta inválida de Google.")
    return data


def _session(token: str, provided: requests.Session | None = None
             ) -> requests.Session:
    session = provided or requests.Session()
    session.headers.update({"Authorization": f"Bearer {token.strip()}"})
    return session


class GoogleReadOnlyClient:
    """Google REST adapter with narrow, metadata-only read methods."""

    def __init__(self, token: str,
                 session: requests.Session | None = None) -> None:
        if not isinstance(token, str) or not token.strip():
            raise ValueError("Falta la autorización de Google.")
        self.session = _session(token, session)

    def unread_mail(self, limit: int = MAX_EMAILS) -> tuple[int, list[dict[str, str]]]:
        limit = max(1, min(int(limit), MAX_EMAILS))
        listing = _api_json(
            self.session, "Gmail",
            f"{GOOGLE_API}/gmail/v1/users/me/messages",
            # gmail.metadata can't use the Gmail search `q` parameter. The
            # UNREAD label keeps access narrow without requesting bodies.
            params={"maxResults": limit, "labelIds": ["UNREAD"]})
        messages = listing.get("messages")
        messages = messages if isinstance(messages, list) else []
        result: list[dict[str, str]] = []
        for item in messages[:limit]:
            if not isinstance(item, dict) or not isinstance(item.get("id"), str):
                continue
            message_id = quote(item["id"], safe="")
            # Request headers only. Never ask Gmail for format=full or raw data.
            detail = _api_json(
                self.session, "Gmail",
                f"{GOOGLE_API}/gmail/v1/users/me/messages/{message_id}",
                params={"format": "metadata", "metadataHeaders": [
                    "From", "Subject", "Date"]})
            headers = (detail.get("payload") or {}).get("headers", [])
            by_name = {}
            if isinstance(headers, list):
                by_name = {
                    str(header.get("name", "")).lower():
                    str(header.get("value", ""))[:240]
                    for header in headers if isinstance(header, dict)
                }
            result.append({
                "sender": by_name.get("from", "Remitente desconocido"),
                "subject": by_name.get("subject", "Sin asunto"),
                "date": by_name.get("date", ""),
            })
        count = listing.get("resultSizeEstimate", len(messages))
        try:
            total = max(len(result), int(count))
        except (TypeError, ValueError):
            total = len(result)
        return total, result

    def upcoming_events(self, *, start: datetime, end: datetime,
                        limit: int = MAX_EVENTS) -> list[dict[str, str]]:
        limit = max(1, min(int(limit), MAX_PLANNER_EVENTS))
        paginated = limit > MAX_EVENTS
        params = {
            "timeMin": start.astimezone(timezone.utc).isoformat(),
            "timeMax": end.astimezone(timezone.utc).isoformat(),
            "singleEvents": "true", "orderBy": "startTime",
            "maxResults": limit,
            # Explicit allowlist excludes descriptions, guests and links.
            "fields": ("nextPageToken,items(summary,start,end,status)"
                       if paginated else "items(summary,start,end,status)"),
        }
        result: list[dict[str, str]] = []
        seen_tokens: set[str] = set()
        while len(result) < limit:
            data = _api_json(
                self.session, "Google Calendar",
                f"{GOOGLE_API}/calendar/v3/calendars/primary/events",
                params=params)
            items = data.get("items")
            for item in items if isinstance(items, list) else []:
                if not isinstance(item, dict) or item.get("status") == "cancelled":
                    continue
                event_start = item.get("start")
                event_end = item.get("end")
                if not isinstance(event_start, dict) \
                        or not isinstance(event_end, dict):
                    continue
                result.append({
                    "title": str(item.get("summary") or "Evento sin título")[:240],
                    "start": str(event_start.get("dateTime")
                                 or event_start.get("date") or ""),
                    "end": str(event_end.get("dateTime")
                               or event_end.get("date") or ""),
                })
                if len(result) >= limit:
                    break
            token = data.get("nextPageToken") if paginated else None
            if not isinstance(token, str) or not token \
                    or token in seen_tokens or len(result) >= limit:
                break
            seen_tokens.add(token)
            params["pageToken"] = token
        return result[:limit]


def fetch_personal_briefing(secret_store, integration_settings: dict[str, Any],
                            *, now: datetime | None = None,
                            timezone_name: str = "America/Santiago"
                            ) -> dict[str, Any]:
    """Fetch enabled Google sources; return safe errors without logging data."""
    from aura.integration_oauth import refresh_if_expiring

    local_now = now or datetime.now(get_zone(timezone_name))
    if local_now.tzinfo is None:
        local_now = local_now.replace(tzinfo=get_zone(timezone_name))
    start = local_now.astimezone(timezone.utc)
    end = start + timedelta(hours=24)
    result: dict[str, Any] = {
        "events": [], "emails": [], "unread_count": 0, "errors": []}

    if integration_settings.get("google_calendar"):
        try:
            token = refresh_if_expiring("google_calendar", secret_store)
            result["events"] = GoogleReadOnlyClient(token).upcoming_events(
                start=start, end=end)
        except Exception as exc:
            result["errors"].append(str(exc) if isinstance(exc, IntegrationError)
                                   else "Google Calendar: vuelve a conectar la cuenta.")
    if integration_settings.get("gmail"):
        try:
            token = refresh_if_expiring("gmail", secret_store)
            result["unread_count"], result["emails"] = \
                GoogleReadOnlyClient(token).unread_mail()
        except Exception as exc:
            result["errors"].append(str(exc) if isinstance(exc, IntegrationError)
                                   else "Gmail: vuelve a conectar la cuenta.")
    return result


def fetch_calendar_events(secret_store, *, now: datetime | None = None,
                          timezone_name: str = "America/Santiago"
                          ) -> list[dict[str, str]]:
    """Fetch only Calendar titles/times for the planner's target workday."""
    from aura.day_planner import target_date
    from aura.integration_oauth import refresh_if_expiring

    zone = get_zone(timezone_name)
    local_now = now or datetime.now(zone)
    if local_now.tzinfo is None:
        local_now = local_now.replace(tzinfo=zone)
    else:
        local_now = local_now.astimezone(zone)
    target_day = target_date(local_now, timezone_name)
    day_start = datetime.combine(target_day, datetime.min.time(), tzinfo=zone)
    day_end = day_start + timedelta(days=1)
    start = max(local_now, day_start) if target_day == local_now.date() \
        else day_start

    token = refresh_if_expiring("google_calendar", secret_store)
    if not token:
        raise IntegrationError(
            "Google Calendar: falta una autorización de solo lectura.")
    return GoogleReadOnlyClient(token).upcoming_events(
        start=start, end=day_end, limit=MAX_PLANNER_EVENTS)
