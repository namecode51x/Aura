"""Local Microsoft Graph Calendar delta polling and change notifications."""

from __future__ import annotations

import json
import logging
import threading
from datetime import date, datetime, time, timedelta, timezone
from typing import Callable
from urllib.parse import urlencode, urlsplit

import requests

from aura.dates_es import get_zone
from aura.integrations import IntegrationError

GRAPH_ENDPOINT = "https://graph.microsoft.com/v1.0/me/calendarView/delta"
REQUEST_TIMEOUT = 12
PAGE_SIZE = 100
MAX_DELTA_PAGES = 20
MAX_DELTA_ITEMS = PAGE_SIZE * MAX_DELTA_PAGES
POLL_INTERVAL_SECONDS = 5 * 60
STATE_NAME = "calendar_delta_state"


class DeltaTokenExpired(IntegrationError):
    """Microsoft Graph no longer accepts the saved delta cursor."""


class PollCancelled(Exception):
    """A local sync stopped before committing its next delta cursor."""


def poll_calendar_changes(secret_store, *,
                          now: datetime | None = None,
                          timezone_name: str = "America/Santiago",
                          session: requests.Session | None = None,
                          cancel_event: threading.Event | None = None) -> bool:
    """Poll a bounded calendar view; persist only its opaque delta cursor.

    The first request for a time window is a baseline and does not alert. A
    later incremental response alerts once if any event was added, changed,
    removed, or moved out of the window. Event details are never persisted.
    """
    from aura.integration_oauth import refresh_if_expiring

    _raise_if_cancelled(cancel_event)
    token = refresh_if_expiring("microsoft_calendar", secret_store)
    if not token:
        raise IntegrationError(
            "Microsoft Calendar: vuelve a conectar la cuenta.")

    start, end, window_id = _calendar_window(now, timezone_name)
    saved = secret_store.get_integration_state(
        "microsoft_calendar", STATE_NAME)
    delta_link = None
    if saved:
        try:
            state = json.loads(saved)
        except (TypeError, ValueError) as exc:
            raise IntegrationError(
                "Microsoft Calendar: el cursor local está dañado; "
                "desconecta y vuelve a conectar la cuenta.") from exc
        if not isinstance(state, dict):
            raise IntegrationError(
                "Microsoft Calendar: el cursor local no es válido.")
        if state.get("window") == window_id:
            delta_link = _validate_graph_link(state.get("delta_link"))

    http = session or requests.Session()
    initial_url = _initial_delta_url(start, end)
    is_baseline = delta_link is None
    request_url = delta_link or initial_url
    try:
        changed, new_delta_link = _collect_delta(
            http, token, request_url, is_incremental=not is_baseline,
            cancel_event=cancel_event)
    except DeltaTokenExpired:
        if is_baseline:
            raise
        changed, new_delta_link = _collect_delta(
            http, token, initial_url, is_incremental=False,
            cancel_event=cancel_event)
        changed = True

    state_value = json.dumps(
        {"window": window_id, "delta_link": new_delta_link},
        separators=(",", ":"), ensure_ascii=True)
    _raise_if_cancelled(cancel_event)
    secret_store.set_integration_state(
        "microsoft_calendar", STATE_NAME, state_value)
    return False if is_baseline else changed


def _calendar_window(now: datetime | None,
                     timezone_name: str) -> tuple[datetime, datetime, str]:
    zone = get_zone(timezone_name)
    local_now = now or datetime.now(zone)
    if local_now.tzinfo is None:
        local_now = local_now.replace(tzinfo=zone)
    else:
        local_now = local_now.astimezone(zone)
    start_day = local_now.date()
    end_day = start_day + timedelta(days=7)
    start = datetime.combine(start_day, time.min, tzinfo=zone)
    end = datetime.combine(end_day, time.min, tzinfo=zone)
    window_id = (
        f"{timezone_name}:{start_day.isoformat()}:{end_day.isoformat()}")
    return (start.astimezone(timezone.utc),
            end.astimezone(timezone.utc), window_id)


def _initial_delta_url(start: datetime, end: datetime) -> str:
    query = urlencode({
        "startDateTime": start.isoformat().replace("+00:00", "Z"),
        "endDateTime": end.isoformat().replace("+00:00", "Z"),
    })
    return f"{GRAPH_ENDPOINT}?{query}"


def _collect_delta(session: requests.Session, token: str, url: str, *,
                   is_incremental: bool,
                   cancel_event: threading.Event | None = None
                   ) -> tuple[bool, str]:
    changed = False
    item_count = 0
    next_url = url
    seen_urls: set[str] = set()
    for _page in range(MAX_DELTA_PAGES):
        _raise_if_cancelled(cancel_event)
        next_url = _validate_graph_link(next_url)
        if next_url in seen_urls:
            raise IntegrationError(
                "Microsoft Calendar devolvió una paginación repetida.")
        seen_urls.add(next_url)
        try:
            response = session.get(
                next_url,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Accept": "application/json",
                    "Prefer": f"odata.maxpagesize={PAGE_SIZE}",
                },
                timeout=REQUEST_TIMEOUT,
                allow_redirects=False)
        except requests.RequestException:
            raise IntegrationError(
                "Microsoft Calendar: no se pudo conectar; revisa internet."
            ) from None
        _raise_if_cancelled(cancel_event)
        if response.status_code == 410:
            raise DeltaTokenExpired(
                "Microsoft Calendar: el cursor de sincronización venció.")
        if not response.ok:
            if response.status_code in (401, 403):
                message = "la autorización venció o no tiene permisos de lectura."
            elif response.status_code == 429:
                message = "Microsoft limitó temporalmente las solicitudes."
            else:
                message = f"Microsoft respondió HTTP {response.status_code}."
            raise IntegrationError(f"Microsoft Calendar: {message}")
        try:
            data = response.json()
        except (TypeError, ValueError) as exc:
            raise IntegrationError(
                "Microsoft Calendar devolvió una respuesta inválida.") from exc
        if not isinstance(data, dict):
            raise IntegrationError(
                "Microsoft Calendar devolvió una respuesta inválida.")
        events = data.get("value")
        if not isinstance(events, list):
            raise IntegrationError(
                "Microsoft Calendar devolvió una lista de cambios inválida.")
        item_count += len(events)
        if item_count > MAX_DELTA_ITEMS:
            raise IntegrationError(
                "Microsoft Calendar superó el límite local de cambios por "
                "consulta; no guardé un cursor parcial.")
        changed = changed or (is_incremental and bool(events))

        page_link = data.get("@odata.nextLink")
        if page_link:
            next_url = _validate_graph_link(page_link)
            continue
        delta_link = _validate_graph_link(data.get("@odata.deltaLink"))
        return changed, delta_link
    raise IntegrationError(
        "Microsoft Calendar excedió el límite de páginas; "
        "no guardé un cursor parcial.")


def _raise_if_cancelled(cancel_event: threading.Event | None) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise PollCancelled()


def _validate_graph_link(value: object) -> str:
    if not isinstance(value, str) or not value or len(value) > 16_000:
        raise IntegrationError(
            "Microsoft Calendar devolvió un enlace de sincronización inválido.")
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError as exc:
        raise IntegrationError(
            "Microsoft Calendar devolvió un enlace de sincronización inválido."
        ) from exc
    if (parsed.scheme != "https"
            or parsed.hostname != "graph.microsoft.com"
            or (port is not None and port != 443)
            or parsed.username or parsed.password or parsed.fragment
            or parsed.path != "/v1.0/me/calendarView/delta"):
        raise IntegrationError(
            "Microsoft Calendar devolvió un enlace de sincronización inválido.")
    return value


class GraphCalendarChangeMonitor:
    """Run local delta polling and report changes without exposing event data."""

    def __init__(self, poll: Callable[[threading.Event], bool],
                 notify_change: Callable[[], None],
                 notify_error: Callable[[Exception], None], *,
                 interval_seconds: int = POLL_INTERVAL_SECONDS,
                 log: logging.Logger | None = None) -> None:
        if type(interval_seconds) is not int or interval_seconds < 1:
            raise ValueError("El intervalo de sondeo debe ser positivo.")
        self._poll = poll
        self._notify_change = notify_change
        self._notify_error = notify_error
        self._interval = interval_seconds
        self._log = log or logging.getLogger(__name__)
        self._stop_event = threading.Event()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None

    def is_alive(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def start(self) -> None:
        with self._lock:
            if self.is_alive():
                return
            self._stop_event.clear()
            self._thread = threading.Thread(
                target=self._run, name="microsoft-calendar-delta",
                daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2)

    def _run(self) -> None:
        error_notified = False
        while not self._stop_event.is_set():
            try:
                changed = self._poll(self._stop_event)
            except PollCancelled:
                break
            except Exception as exc:
                self._log.warning(
                    "Microsoft Calendar delta poll failed", exc_info=True)
                if not error_notified:
                    try:
                        self._notify_error(exc)
                    except Exception:
                        self._log.exception(
                            "Microsoft Calendar error notification failed")
                error_notified = True
            else:
                error_notified = False
                if changed:
                    try:
                        self._notify_change()
                    except Exception:
                        self._log.exception(
                            "Microsoft Calendar change notification failed")
            if self._stop_event.wait(self._interval):
                break
