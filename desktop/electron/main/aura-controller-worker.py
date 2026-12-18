"""Adapt Aura's existing local controller to the Electron JSON IPC channel."""

from __future__ import annotations

import json
import logging
import queue
import re
import sqlite3
import sys
import threading
import time
import uuid
from pathlib import Path

if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
    repository = Path(sys._MEIPASS)
else:
    repository = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(repository))
sys.stdout = sys.stderr

from aura import access  # noqa: E402
from aura import brain as brain_module  # noqa: E402
from aura import github_integration  # noqa: E402
from aura.integration_identity import check_integration  # noqa: E402
from aura.automation_api import dispatch_routine_action  # noqa: E402
from aura.integrations import (  # noqa: E402
    integration_task_sources,
    list_ticktick_projects,
)
from aura.hydration import validate_config as validate_hydration_config  # noqa: E402
from aura import singleinstance  # noqa: E402
from aura.app import AuraApp  # noqa: E402

output = sys.__stdout__
if output is not None:
    output.reconfigure(encoding="utf-8")
output_lock = threading.Lock()
alarm_sound_lock = threading.Lock()
alarm_sound_events: dict[str, threading.Event] = {}


def emit(event: dict[str, object]) -> None:
    with output_lock:
        output.write(json.dumps(event, ensure_ascii=False) + "\n")
        output.flush()


class ElectronWindowBridge:
    """Implements the controller's window contract without starting a web server."""

    def __init__(self, _controller: AuraApp) -> None:
        self._actions: queue.Queue[object] = queue.Queue()
        self._stopped = threading.Event()
        self._notification_lock = threading.Lock()
        self._pending_notifications: dict[str, tuple[threading.Event, dict[str, bool]]] = {}
        self._dispatcher = threading.Thread(
            target=self._dispatch, name="aura-electron-events", daemon=True)
        self._dispatcher.start()

    def post(self, action) -> None:
        self._actions.put(action)

    def append(self, role: str, text: str) -> None:
        normalized_role = "assistant" if role == "aura" else (
            "system" if role in {"system", "error"} else "user")
        emit({"type": "message", "role": normalized_role, "text": text})
        if normalized_role in {"assistant", "system"}:
            emit({"type": "state", "state": "idle"})

    def notify(self, text: str) -> bool:
        emit({"type": "hydration-notification", "text": text[:240]})
        return True

    def notify_reminder(self, text: str) -> bool:
        request_id = uuid.uuid4().hex
        acknowledged = threading.Event()
        result = {"delivered": False}
        with self._notification_lock:
            self._pending_notifications[request_id] = (acknowledged, result)
        emit({"type": "reminder-notification", "requestId": request_id,
              "text": text[:240]})
        if not acknowledged.wait(8.5):
            with self._notification_lock:
                self._pending_notifications.pop(request_id, None)
            return False
        with self._notification_lock:
            self._pending_notifications.pop(request_id, None)
        return result["delivered"]

    def notify_alarm(self, alarm: dict, short_tone: bool = False) -> bool:
        alarm_id = str(alarm.get("id") or "")
        stop_alarm_tone(alarm_id)
        stop_event = threading.Event()
        with alarm_sound_lock:
            alarm_sound_events[alarm_id] = stop_event
        threading.Thread(
            target=play_alarm_tone,
            args=(alarm, short_tone, stop_event),
            name="aura-alarm-tone", daemon=True).start()
        emit({"type": "alarm-notification", "alarm": alarm,
              "shortTone": bool(short_tone)})
        return True

    def resolve_notification(self, request_id: str, delivered: bool) -> None:
        with self._notification_lock:
            pending = self._pending_notifications.get(request_id)
            if pending is None:
                return
            event, result = pending
            result["delivered"] = delivered is True
            event.set()

    def speaking(self, speaking: bool) -> None:
        emit({"type": "state", "state": "speaking" if speaking else "idle"})

    def show_tasks_hud(self, payload: dict) -> bool:
        """Pide a Electron abrir la ventana «Tareas de hoy» con estos datos."""
        emit({"type": "tasks-hud", "payload": payload})
        return True

    _SECTIONS = frozenset({
        "inicio", "chat", "lanzadera", "tareas", "automatizaciones",
        "pantalla", "mapa", "clima", "sistema", "configuracion",
        "personalizacion",
    })

    def event(self, name: str, *args, **_kwargs) -> None:
        if name in {"open_section", "navigate_section"} and args:
            section = str(args[0] or "").strip().lower()
            if section in self._SECTIONS:
                emit({"type": "navigate-section", "section": section})
            return
        if name == "voice_call_state" and args and args[0] in {
                "inactive", "waiting", "listening", "thinking", "speaking",
                "paused"}:
            emit({"type": "voice-call-state", "state": args[0]})

    def __getattr__(self, name: str):
        if name in {
            "activity", "event", "listening", "narration", "open_integrations",
            "open_or_wake", "set_status",
        }:
            return lambda *_args, **_kwargs: None
        raise AttributeError(name)

    def stop(self) -> None:
        self._stopped.set()
        with self._notification_lock:
            pending = list(self._pending_notifications.values())
            self._pending_notifications.clear()
        for event, result in pending:
            result["delivered"] = False
            event.set()
        self._actions.put(None)
        self._dispatcher.join(timeout=1)

    def _dispatch(self) -> None:
        while not self._stopped.is_set():
            action = self._actions.get()
            if action is None:
                return
            try:
                action()
            except Exception:
                logging.getLogger("aura.electron").exception(
                    "Electron event dispatch failed")


class ElectronSecretOverlay:
    """Keep desktop-provider keys in memory; OS credential entries stay fallback-safe."""

    PROVIDERS = frozenset({"groq", "openrouter"})

    def __init__(self, base):
        self._base = base
        self._values: dict[str, str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        if service == "AURA Desktop" and username in self.PROVIDERS:
            if username in self._values:
                return self._values[username] or None
        return self._base.get_password(service, username)

    def set_password(self, service: str, username: str, password: str) -> None:
        if service == "AURA Desktop" and username in self.PROVIDERS:
            self._values[username] = password
            return
        self._base.set_password(service, username, password)

    def delete_password(self, service: str, username: str) -> None:
        if service == "AURA Desktop" and username in self.PROVIDERS:
            self._values[username] = ""
            return
        self._base.delete_password(service, username)


def stream_spoken_sentences(original):
    def emit_sentences(reply, sentences):
        for sentence in original(reply, sentences):
            emit({"type": "delta", "text": sentence})
            yield sentence
    return emit_sentences


def integration_statuses(controller) -> dict[str, dict[str, bool]]:
    config = controller.settings.get("integrations", {}) or {}
    statuses = {}
    for service in (
            "notion", "ticktick", "gmail", "google_calendar",
            "microsoft_calendar", "github"):
        statuses[service] = {
            "connected": bool(controller.secrets.get_integration_secret(service)),
            "configured": bool(config.get(service)),
        }
    return statuses


def integration_task_snapshot(controller) -> dict[str, object]:
    tasks = []
    for row in controller.db.query(
            "SELECT * FROM tasks ORDER BY "
            "(due_utc IS NULL), due_utc, status, updated_at DESC"):
        mapping = controller.db.query_one(
            "SELECT * FROM task_mapping WHERE local_task_id=?",
            (row["id"],))
        notion_id = str(mapping["notion_page_id"] or "") if mapping else ""
        ticktick_id = str(mapping["ticktick_task_id"] or "") if mapping else ""
        sources = integration_task_sources(notion_id, ticktick_id)
        source = sources[0] if len(sources) == 1 else "aura"
        tasks.append({
            "id": int(row["id"]),
            "title": str(row["title"] or ""),
            "description": str(row["description"] or ""),
            "project": str(row["project"] or ""),
            "dueUtc": row["due_utc"],
            "dueDisplay": str(row["due_display"] or ""),
            "status": str(row["status"] or "pending"),
            "source": source,
            "sources": sources,
            "notionUrl": str(mapping["notion_url"] or "") if mapping else "",
            "tickTickTaskId": ticktick_id,
            "tickTickListId": str(mapping["ticktick_list_id"] or "") if mapping else "",
            "needsRetry": bool(mapping and mapping["needs_retry"]),
            "lastError": str(mapping["last_error"] or "") if mapping else "",
            "updatedAt": float(row["updated_at"] or 0),
        })
    sync_row = controller.db.query_one(
        "SELECT * FROM sync_state WHERE key=?", ("all",))
    sync = {
        "lastSuccess": float(sync_row["last_success"]) if sync_row and sync_row["last_success"] else None,
        "lastError": str(sync_row["last_error"] or "") if sync_row else "",
    }
    return {
        "tasks": tasks,
        "sync": sync,
        "integrations": integration_statuses(controller),
    }


def ticktick_lists_snapshot(controller, selected: str | None = None) -> dict[str, object]:
    """Snapshot de tareas + listas de TickTick para el selector de Ajustes."""
    snapshot = integration_task_snapshot(controller)
    lists: list[dict[str, str]] = []
    error = ""
    token = controller.secrets.get_integration_secret("ticktick")
    if token:
        try:
            for option in list_ticktick_projects(token):
                if option.get("kind") != "TASK":
                    continue
                lists.append({
                    "id": str(option.get("id") or ""),
                    "name": str(option.get("name") or "(sin nombre)"),
                })
        except Exception as exc:
            error = str(exc)[:300]
    config = controller.settings.get("integrations", {}) or {}
    snapshot["tickTickLists"] = lists
    snapshot["tickTickSelected"] = (
        selected if selected is not None
        else str(config.get("ticktick_project_id") or ""))
    snapshot["tickTickListsError"] = error
    return snapshot


def handle_integration_tasks_action(controller, request: dict) -> None:
    request_id = request.get("requestId")
    action = request.get("action")
    if not isinstance(request_id, str) or len(request_id) != 32:
        emit({"type": "integration-tasks-result",
              "requestId": str(request_id or ""),
              "snapshot": integration_task_snapshot(controller),
              "error": "Solicitud de tareas inválida."})
        return
    error = ""
    snapshot: dict[str, object] | None = None
    try:
        if action == "sync":
            if not controller._sync_integrations(False):
                sync_state = integration_task_snapshot(controller)["sync"]
                if controller.settings.get("sync_paused"):
                    error = "La sincronización está pausada."
                else:
                    error = str(sync_state["lastError"]) or (
                        "La sincronización no pudo completarse.")
        elif action == "complete":
            task_id = request.get("taskId")
            if type(task_id) is not int or task_id < 1:
                raise ValueError("Identificador de tarea inválido.")
            row = controller.db.query_one(
                "SELECT * FROM tasks WHERE id=?", (task_id,))
            if row is None:
                raise ValueError("La tarea ya no existe.")
            done = controller.tasks.complete(task_id)
            if done.status != "completed":
                raise RuntimeError("La tarea no quedó marcada como completada.")
            if controller.integration_sync.configured_adapters():
                controller.integration_sync.sync()
        elif action == "ticktick-lists":
            snapshot = ticktick_lists_snapshot(controller)
            if snapshot.get("tickTickListsError"):
                error = str(snapshot["tickTickListsError"])
        elif action == "ticktick-select":
            list_id = request.get("listId")
            if (not isinstance(list_id, str) or len(list_id) > 128
                    or any(char in list_id for char in "\r\n\0")):
                raise ValueError("La lista de TickTick no es válida.")
            token = controller.secrets.get_integration_secret("ticktick")
            if not token:
                raise RuntimeError("TickTick no está conectado.")
            if list_id:
                valid = {
                    str(option.get("id"))
                    for option in list_ticktick_projects(token)
                    if option.get("kind") == "TASK"
                }
                if list_id not in valid:
                    raise ValueError(
                        "Esa lista de TickTick ya no existe o no es accesible.")
            config = dict(controller.settings.get("integrations", {}) or {})
            config["ticktick_project_id"] = list_id
            config["ticktick"] = True
            controller.settings.set("integrations", config)
            controller.db.audit(
                "integration_target",
                "service=ticktick list=" + (list_id or "all"))
            snapshot = ticktick_lists_snapshot(controller, list_id)
        elif action != "snapshot":
            raise ValueError("Acción de tareas inválida.")
    except Exception as exc:
        logging.getLogger("aura.electron").exception(
            "Desktop integration task action failed")
        error = str(exc)[:500]
    emit({
        "type": "integration-tasks-result",
        "requestId": request_id,
        "snapshot": snapshot or integration_task_snapshot(controller),
        "error": error,
    })


def handle_hydration_action(controller, request: dict) -> None:
    request_id = request.get("requestId")
    action = request.get("action")
    error = ""
    try:
        if not isinstance(request_id, str) or len(request_id) != 32:
            raise ValueError("Solicitud de hidratación inválida.")
        if action == "snapshot":
            pass
        elif action == "configure":
            config = validate_hydration_config(request.get("config"))
            controller.settings.set("hydration", config)
            controller._reminder_scheduler().refresh()
            controller.db.audit(
                "hydration_settings",
                "enabled=" + str(config["enabled"]).lower())
        elif action == "intake":
            controller.hydration_coach.record_intake()
            controller._reminder_scheduler().refresh()
            controller.db.audit("hydration_intake", "source=settings")
        elif action == "pause":
            controller.hydration_coach.pause_for_two_hours()
            controller._reminder_scheduler().refresh()
            controller.db.audit("hydration_pause", "minutes=120 source=settings")
        else:
            raise ValueError("Acción de hidratación no válida.")
        snapshot = controller.hydration_coach.snapshot()
    except Exception as exc:
        logging.getLogger("aura.electron").exception(
            "Hydration action failed")
        error = str(exc)[:400]
        try:
            snapshot = controller.hydration_coach.snapshot()
        except Exception:
            logging.getLogger("aura.electron").warning(
                "Could not read hydration state after request failure",
                exc_info=True)
            snapshot = {}
    emit({
        "type": "hydration-result",
        "requestId": str(request_id or ""),
        "snapshot": snapshot,
        "error": error,
    })


def handle_alarm_ui_action(controller, request: dict) -> None:
    request_id = request.get("requestId")
    action = request.get("action")
    payload = request.get("payload", {})
    error = ""
    try:
        if not isinstance(request_id, str) or not re.fullmatch(r"[a-f0-9]{32}", request_id):
            raise ValueError("La solicitud de alarma no tiene un identificador válido.")
        if not isinstance(payload, dict):
            raise ValueError("Los datos de la alarma no son válidos.")
        service = controller._alarm_service()
        if action == "snapshot":
            pass
        elif action in {"create", "update"}:
            draft = payload.get("draft")
            if not isinstance(draft, dict):
                raise ValueError("Los datos de la alarma no son válidos.")
            args = {
                "name": draft.get("name"),
                "due_at": draft.get("dueAt"),
                "days": draft.get("days", []),
                "tone": draft.get("tone", "local"),
                "snooze_minutes": draft.get("snoozeMinutes", 5),
            }
            if action == "create":
                service.create(**args)
                controller.db.audit("alarm_create", str(args["name"])[:120])
            else:
                alarm_id = payload.get("alarmId")
                service.update(alarm_id, **args)
                controller.db.audit("alarm_update", str(alarm_id))
        elif action == "enable":
            service.set_enabled(payload.get("alarmId"), payload.get("enabled"))
            controller.db.audit("alarm_enable", str(payload.get("alarmId")))
        elif action == "delete":
            if not service.delete(payload.get("alarmId")):
                raise ValueError("No encontré esa alarma.")
            stop_alarm_tone(str(payload.get("alarmId")))
            controller.db.audit("alarm_delete", str(payload.get("alarmId")))
        elif action in {"stop", "snooze"}:
            alarm_id = payload.get("alarmId")
            stop_alarm_tone(str(alarm_id))
            alarm = service.stop(alarm_id) if action == "stop" else service.snooze(alarm_id)
            controller.db.audit("alarm_" + action, str(alarm_id))
            controller._chat_message(
                "aura",
                ("Apagué " if action == "stop" else "Pospuse ")
                + f"«{alarm['name']}».",
                speak=False,
            )
        else:
            raise ValueError("Acción de alarma no válida.")
        controller._reminder_scheduler().refresh()
        snapshot = {"alarms": service.list_all()}
    except Exception as exc:
        logging.getLogger("aura.electron").warning(
            "Alarm UI action failed: %s", exc)
        error = str(exc)[:400]
        try:
            snapshot = {"alarms": controller._alarm_service().list_all()}
        except Exception:
            snapshot = {"alarms": []}
    emit({
        "type": "alarm-ui-result",
        "requestId": str(request_id or ""),
        "snapshot": snapshot,
        "error": error,
    })


def stop_alarm_tone(alarm_id: str) -> None:
    with alarm_sound_lock:
        event = alarm_sound_events.pop(alarm_id, None)
    if event is not None:
        event.set()


def play_alarm_tone(alarm: dict, short_tone: bool,
                    stop_event: threading.Event) -> None:
    # winsound is bundled with Python on Windows and imported only when needed.
    try:
        import winsound
        frequency, length = {
            "gentle": (560, 300), "bright": (880, 220),
        }.get(str(alarm.get("tone") or "local"), (700, 250))
        deadline = time.monotonic() + (2.0 if short_tone else 300.0)
        while not stop_event.is_set() and time.monotonic() < deadline:
            winsound.Beep(frequency, length)
            if short_tone or stop_event.wait(0.8):
                break
    except (ImportError, RuntimeError, OSError):
        logging.getLogger("aura.electron").warning(
            "Local alarm tone is unavailable")
    finally:
        with alarm_sound_lock:
            for alarm_id, event in list(alarm_sound_events.items()):
                if event is stop_event:
                    alarm_sound_events.pop(alarm_id, None)


def handle_alarm_action(controller, request: dict) -> None:
    alarm_id = request.get("alarmId")
    action = request.get("action")
    if (not isinstance(alarm_id, str) or len(alarm_id) != 32
            or any(char not in "0123456789abcdef" for char in alarm_id)
            or action not in {"stop", "snooze"}):
        emit({"type": "error", "text": "La acción de alarma no es válida."})
        return
    stop_alarm_tone(alarm_id)
    try:
        if action == "snooze":
            alarm = controller._alarm_service().snooze(alarm_id)
            message = f"Pospuse «{alarm['name']}»."
        else:
            alarm = controller._alarm_service().stop(alarm_id)
            message = f"Apagué «{alarm['name']}»."
        controller._reminder_scheduler().refresh()
        controller._chat_message("aura", message, speak=False)
    except Exception as exc:
        logging.getLogger("aura.electron").warning(
            "Alarm action failed: %s", exc)


def handle_automation_action(controller, request: dict) -> None:
    request_id = request.get("requestId")
    action = request.get("action")
    if not isinstance(request_id, str) or not re.fullmatch(r"[a-f0-9]{32}", request_id):
        emit({"type": "automation-result", "requestId": "",
              "error": "La solicitud de automatización no tiene un identificador válido."})
        return
    result: dict[str, object] = {}
    error = ""
    try:
        result = dispatch_routine_action(
            controller.autonomous_work_queue,
            action,
            request.get("payload", {}),
        )
        snapshot = result.get("snapshot")
        if isinstance(snapshot, dict):
            presence = getattr(controller, "presence_controller", None)
            settings = controller.settings.get("autonomous_work") or {}
            snapshot["presence_mode"] = (
                presence.state.mode.value if presence is not None else "disabled")
            snapshot["enabled"] = settings.get("enabled", True) is not False
    except (ValueError, TypeError, RuntimeError, sqlite3.Error) as exc:
        error = str(exc)[:300]
    except Exception:
        logging.getLogger("aura.electron").exception(
            "Automation request failed")
        error = "No se pudo completar la operación de automatización."
    emit({
        "type": "automation-result",
        "requestId": request_id,
        "action": action,
        "snapshot": result.get("snapshot"),
        "preview": result.get("preview"),
        "error": error,
    })


def streaming_credential_status(controller) -> dict[str, bool]:
    return {
        "twitch": controller.secrets.get_twitch_app_client() is not None,
        "kick": controller.secrets.get_kick_app_client() is not None,
    }


def handle_streaming_credential_action(controller, request: dict) -> None:
    request_id = request.get("requestId")
    platform = request.get("platform")
    action = request.get("action")
    error = ""
    try:
        if (not isinstance(request_id, str)
                or len(request_id) != 32
                or any(char not in "0123456789abcdef" for char in request_id)
                or platform not in {"twitch", "kick"}
                or action not in {"save", "delete"}):
            raise ValueError("La solicitud de credenciales de streaming no es válida.")
        if action == "save":
            client_id = request.get("clientId")
            client_secret = request.get("clientSecret")
            if (not isinstance(client_id, str)
                    or not isinstance(client_secret, str)):
                raise ValueError("Las credenciales deben ser texto.")
            if platform == "twitch":
                if (not 3 <= len(client_id.strip()) <= 256
                        or not 8 <= len(client_secret.strip()) <= 512
                        or any(char in client_id + client_secret
                               for char in "\r\n\0")):
                    raise ValueError("Client ID o Client Secret de Twitch inválidos.")
                controller.secrets.set_twitch_app_client(
                    client_id, client_secret)
            else:
                controller.secrets.set_kick_app_client(
                    client_id, client_secret)
        elif platform == "twitch":
            controller.secrets.delete_twitch_app_client()
        else:
            controller.secrets.delete_kick_app_client()
        statuses = streaming_credential_status(controller)
    except Exception as exc:
        logging.getLogger("aura.electron").exception(
            "Streaming platform credentials could not be updated")
        try:
            statuses = streaming_credential_status(controller)
        except Exception:
            statuses = {"twitch": False, "kick": False}
        error = str(exc) if isinstance(exc, ValueError) else (
            "Windows no pudo guardar las credenciales de streaming en el "
            "Administrador de credenciales.")
    emit({
        "type": "streaming-credential-result",
        "requestId": request_id,
        "status": statuses,
        "error": error,
    })


INTEGRATION_ALLOWED_ACTIONS = {
    "notion": {"connect-notion", "disconnect", "test"},
    "ticktick": {"connect-ticktick", "disconnect", "test"},
    "gmail": {"connect-google", "disconnect", "test"},
    "google_calendar": {"connect-google", "disconnect", "test"},
    "microsoft_calendar": {"connect-microsoft", "disconnect", "test"},
    "github": {"connect-github", "disconnect", "test"},
}


def handle_integration_action(controller, request: dict) -> None:
    request_id = request.get("requestId")
    service = request.get("service")
    action = request.get("action")
    if (not isinstance(request_id, str) or len(request_id) != 32
            or not isinstance(service, str)
            or service not in INTEGRATION_ALLOWED_ACTIONS
            or not isinstance(action, str)
            or action not in INTEGRATION_ALLOWED_ACTIONS[service]):
        emit({"type": "error", "text": "La solicitud de integración no es válida."})
        return

    if action == "test":
        result = check_integration(
            service, controller.settings, controller.secrets)
        emit({
            "type": "integration-check-result",
            "requestId": request_id,
            "service": service,
            "ok": result.get("ok") is True,
            "identity": str(result.get("identity") or ""),
            "detail": str(result.get("detail") or ""),
            "error": str(result.get("error") or ""),
        })
        return

    error = ""
    try:
        if action == "connect-notion":
            token = request.get("token")
            if not isinstance(token, str) or not 20 <= len(token.strip()) <= 512:
                raise ValueError("El token de Notion no tiene un formato válido.")
            if not controller._connect_notion_token(token.strip()):
                error = (getattr(controller, "_notion_connection_error", "")
                         or "Notion no pudo validar o guardar el token.")
        elif action == "connect-github":
            token = request.get("token")
            if (not isinstance(token, str)
                    or not github_integration.github_token_format_ok(token)):
                raise ValueError("El token de GitHub no tiene un formato válido.")
            if not controller._connect_github_token(token.strip()):
                error = (getattr(controller, "_github_connection_error", "")
                         or "GitHub no pudo validar o guardar el token.")
        elif action == "connect-ticktick":
            client_id = request.get("clientId")
            client_secret = request.get("clientSecret")
            access_token = request.get("accessToken")
            refresh_token = request.get("refreshToken", "")
            expires_in = request.get("expiresIn")
            if (not isinstance(client_id, str) or len(client_id) < 8
                    or not isinstance(client_secret, str)
                    or len(client_secret) < 8
                    or not isinstance(access_token, str)
                    or len(access_token.strip()) < 8
                    or not isinstance(refresh_token, str)
                    or (expires_in is not None
                        and (type(expires_in) is not int or expires_in < 0))):
                raise ValueError("Las credenciales devueltas por TickTick no son válidas.")
            controller.secrets.set_integration_oauth_client(
                "ticktick", client_id, client_secret)
            controller.secrets.set_integration_oauth_tokens(
                "ticktick", access_token, refresh_token, expires_in)
            config = dict(controller.settings.get("integrations", {}) or {})
            config["ticktick"] = True
            controller.settings.set("integrations", config)
            controller.after_integration_oauth("ticktick")
        elif action == "connect-google":
            client_id = request.get("clientId")
            client_secret = request.get("clientSecret")
            access_token = request.get("accessToken")
            refresh_token = request.get("refreshToken", "")
            expires_in = request.get("expiresIn")
            if (not isinstance(client_id, str) or not 8 <= len(client_id) <= 256
                    or not isinstance(client_secret, str)
                    or len(client_secret) > 512
                    or not isinstance(access_token, str)
                    or len(access_token.strip()) < 8
                    or not isinstance(refresh_token, str)
                    or (expires_in is not None
                        and (type(expires_in) is not int or expires_in < 0))):
                raise ValueError("Las credenciales devueltas por Google no son válidas.")
            controller.secrets.set_integration_oauth_client(
                service, client_id, client_secret)
            controller.secrets.set_integration_oauth_tokens(
                service, access_token, refresh_token, expires_in)
            config = dict(controller.settings.get("integrations", {}) or {})
            config[service] = True
            controller.settings.set("integrations", config)
            controller._google_briefing_cache = None
            controller.db.audit("integration_oauth",
                                f"service={service} connected=true")
            controller._chat_message(
                "system", f"{controller._integration_display(service)} quedó conectado en modo de solo lectura.",
                speak=False)
        elif action == "connect-microsoft":
            client_id = request.get("clientId")
            access_token = request.get("accessToken")
            refresh_token = request.get("refreshToken", "")
            expires_in = request.get("expiresIn")
            if (not isinstance(client_id, str)
                    or not 8 <= len(client_id) <= 256
                    or any(char in client_id for char in "\r\n\0")
                    or not isinstance(access_token, str)
                    or len(access_token.strip()) < 8
                    or not isinstance(refresh_token, str)
                    or (expires_in is not None
                        and (type(expires_in) is not int or expires_in < 0))):
                raise ValueError(
                    "Las credenciales devueltas por Microsoft no son válidas.")
            controller.secrets.set_integration_oauth_client(
                service, client_id, "")
            controller.secrets.set_integration_oauth_tokens(
                service, access_token, refresh_token, expires_in)
            controller.secrets.delete_integration_state(
                service, "calendar_delta_state")
            config = dict(controller.settings.get("integrations", {}) or {})
            config[service] = True
            controller.settings.set("integrations", config)
            controller.db.audit(
                "integration_oauth", "service=microsoft_calendar connected=true")
            controller._start_microsoft_calendar_monitor()
            controller._chat_message(
                "system",
                "Microsoft Calendar conectado con permiso Calendars.Read. "
                "Aura revisará cambios cada 5 minutos desde este equipo.",
                speak=False)
        else:
            if service == "microsoft_calendar":
                controller._stop_microsoft_calendar_monitor()
            controller.secrets.delete_integration_secret(service)
            controller.secrets.delete_integration_oauth_client(service)
            config = dict(controller.settings.get("integrations", {}) or {})
            config[service] = False
            controller.settings.set("integrations", config)
            controller._google_briefing_cache = None
            controller._pending_integration_pick = None
            controller.db.audit("integration_oauth",
                                f"service={service} disconnected=true")
            display = controller._integration_display(service)
            controller._chat_message(
                "system", f"Listo, ya no estoy conectado a tu {display}.",
                speak=True)
    except Exception:
        logging.getLogger("aura.electron").exception(
            "Desktop integration action failed: %s", service)
        error = (
            "No se pudo completar la conexión con Notion. Comprueba el token "
            "y que la integración tenga acceso a tus páginas."
            if service == "notion"
            else ("No se pudo completar la conexión con TickTick. Comprueba sus "
                  "credenciales y vuelve a autorizarla."
                  if service == "ticktick" else
                  ("No se pudo completar la conexión con Microsoft Calendar. "
                   "Revisa la configuración OAuth de la aplicación y vuelve a autorizarla."
                   if service == "microsoft_calendar" else
                   ("No se pudo completar la conexión con GitHub. Comprueba "
                    "el token y que tenga acceso a tus repositorios."
                    if service == "github" else
                    f"No se pudo completar la conexión con {service}. Revisa la app OAuth de Google y vuelve a autorizarla.")))
        )

    statuses = integration_statuses(controller)
    emit({"type": "integration-status", "statuses": statuses})
    emit({
        "type": "integration-result",
        "requestId": request_id,
        "service": service,
        "status": statuses[service],
        "error": error,
    })


def launchpad_snapshot(controller) -> dict[str, object]:
    """Lista de destinos abribles: lista permitida + catalogo local."""
    apps: list[dict[str, str]] = []
    seen: set[str] = set()

    def add(name: str, source: str) -> None:
        if len(apps) >= 600:
            return
        if not isinstance(name, str):
            return
        key = name.strip().lower()
        if not key or len(key) > 200 or key in seen:
            return
        seen.add(key)
        apps.append({"id": name.strip(), "name": name.strip(), "source": source})

    try:
        for name in controller.apps.known_names():
            add(name, "allowlist")
    except Exception:
        logging.getLogger("aura.electron").warning(
            "Allowlist names could not be listed", exc_info=True)
    try:
        for item in controller._installed_apps().discover():
            kind = item.kind if item.kind in {"shortcut", "store", "steam"} else "shortcut"
            add(item.name, "installed" if kind == "shortcut" else kind)
    except Exception:
        logging.getLogger("aura.electron").warning(
            "Installed app catalog could not be listed", exc_info=True)
    open_apps_full = False
    try:
        open_apps_full = access.is_granted(
            controller._grants(), access.GRANT_OPEN_APPS_FULL)
    except Exception:
        open_apps_full = False
    return {"apps": apps, "openAppsFull": bool(open_apps_full)}


def handle_launchpad_request(controller, request: dict) -> None:
    request_id = request.get("requestId")
    if (not isinstance(request_id, str)
            or not re.fullmatch(r"[a-f0-9]{32}", request_id)):
        return
    action = request.get("action")
    error = ""
    payload: dict[str, object] = {}
    try:
        if action == "launch":
            name = request.get("name")
            if (not isinstance(name, str) or not name.strip()
                    or len(name) > 200
                    or any(char in name for char in "\r\n\0")):
                raise ValueError("La aplicación solicitada no es válida.")
            controller._open_app(name.strip())
        else:
            payload = launchpad_snapshot(controller)
    except Exception as exc:
        logging.getLogger("aura.electron").warning(
            "Launchpad request failed: %s", exc)
        error = str(exc)[:300] if isinstance(exc, ValueError) else (
            "No se pudo abrir esa aplicación. Revisa el registro de Aura.")
    emit({
        "type": "launchpad-result",
        "requestId": request_id,
        "apps": payload.get("apps"),
        "openAppsFull": payload.get("openAppsFull"),
        "error": error,
    })


def watch_presence(controller) -> None:
    """Publica el modo de presencia real del controlador (sin inventar datos)."""
    last = None
    while True:
        presence = getattr(controller, "presence_controller", None)
        if presence is None:
            state = "disabled"
        else:
            try:
                state = presence.state.mode.value
            except Exception:
                state = "disabled"
        if state != last:
            last = state
            emit({"type": "presence", "state": state})
        time.sleep(5)


def main() -> int:
    singleinstance.acquire = lambda: True
    brain_module.StreamReply._spoken_sentences = stream_spoken_sentences(
        brain_module.StreamReply._spoken_sentences)
    controller = AuraApp(window_factory=ElectronWindowBridge)
    controller.secrets._backend = ElectronSecretOverlay(controller.secrets._keyring())
    base_prompt = controller.settings.get("aura_x1200_base_prompt")
    if not isinstance(base_prompt, str) or not base_prompt.strip():
        from aura import config
        base_prompt = str(controller.settings.get("persona_prompt") or config.DEFAULT_PERSONA_PROMPT)
        controller.settings.set("aura_x1200_base_prompt", base_prompt)

    def apply_preferences(preferences: object) -> None:
        if not isinstance(preferences, dict):
            raise ValueError("Preferencias de Aura no válidas.")
        name = "Aura"
        personality = preferences.get("personality")
        system_prompt = preferences.get("systemPrompt")
        voice_engine = preferences.get("voiceEngine")
        voice_id = preferences.get("voiceId")
        speech_language = preferences.get("speechLanguage")
        speech_rate = preferences.get("speechRate")
        speech_volume = preferences.get("speechVolume")
        ai_provider = preferences.get("aiProvider")
        groq_model = preferences.get("groqModel")
        openrouter_model = preferences.get("openrouterModel")
        local_model_url = preferences.get("localModelUrl")
        local_model = preferences.get("localModel")
        reminder_notifier = preferences.get(
            "reminderNotifier", controller.settings.get("reminder_notifier", "existing"))
        if reminder_notifier not in {"existing", "aura", "ticktick"}:
            raise ValueError("El notificador de recordatorios no es válido.")
        voice_input_mode = preferences.get("voiceInputMode", "wake_word")
        if voice_input_mode not in {"wake_word", "push_to_talk"}:
            raise ValueError("El modo de entrada de voz no es válido.")
        wake_word = preferences.get("wakeWord", "Aura")
        if not isinstance(wake_word, str) or not 2 <= len(wake_word.strip()) <= 24:
            raise ValueError("La palabra de activación no es válida.")
        microphone_device = preferences.get("microphoneDevice", "")
        if not isinstance(microphone_device, str) or len(microphone_device) > 120:
            raise ValueError("El micrófono seleccionado no es válido.")
        if personality not in {"casual", "formal", "playful"}:
            raise ValueError("Personalidad de Aura no válida.")
        if not isinstance(system_prompt, str) or len(system_prompt) > 4000:
            raise ValueError("Prompt de Aura no válido.")
        if voice_engine not in {"edge", "kokoro", "sapi"} or not isinstance(voice_id, str):
            raise ValueError("Configuración de voz no válida.")
        if speech_language not in {"es", "en", "auto"}:
            raise ValueError("El idioma de transcripción no es válido.")
        if (type(speech_rate) not in {int, float} or not 0.5 <= speech_rate <= 2
                or type(speech_volume) not in {int, float}
                or not 0 <= speech_volume <= 1):
            raise ValueError("Velocidad o volumen de voz no válidos.")
        if ai_provider not in {"groq", "openrouter", "local"}:
            raise ValueError("El proveedor de IA no es válido.")
        if (not isinstance(groq_model, str) or len(groq_model) > 120
                or not isinstance(openrouter_model, str) or len(openrouter_model) > 120
                or not isinstance(local_model_url, str) or len(local_model_url) > 256
                or not isinstance(local_model, str) or len(local_model) > 120):
            raise ValueError("La configuración del modelo de IA no es válida.")
        llm_settings = dict(controller.settings.get("llm", {}) or {})
        llm_settings.update({
            "provider": ai_provider,
            "groq_model": groq_model.strip(),
            "openrouter_model": openrouter_model.strip(),
            "local_base_url": local_model_url.strip(),
            "local_model": local_model.strip(),
        })
        if ai_provider == "local":
            from aura.llm import _local_base_url
            if not _local_base_url({"get": lambda key, default=None:
                                     llm_settings if key == "llm" else default}):
                raise ValueError(
                    "El modelo local debe usar HTTP en localhost o 127.0.0.1 y la ruta /v1.")
            if not local_model.strip():
                raise ValueError("Indica el nombre de un modelo local instalado.")

        custom_prompt = system_prompt.strip()
        base = base_prompt.strip()
        if custom_prompt:
            base = f"{base}\n\nINSTRUCCIONES PERSONALIZADAS:\n{custom_prompt}"
        tone = {
            "casual": "Habla de forma casual, cercana y natural.",
            "formal": "Mantén un trato formal, claro y respetuoso.",
            "playful": "Usa un tono amistoso y algo juguetón, sin distraerte de la tarea.",
        }[personality]
        controller.settings.set(
            "persona_prompt",
            f"{base.strip()}\n\nTe llamas {name}. Tu nombre es fijo y siempre es Aura; "
            f"si te piden otro nombre, conserva Aura. {tone}",
        )
        controller.settings.set("voice_input_mode", voice_input_mode)
        controller.settings.set(
            "wake_word_enabled", voice_input_mode == "wake_word")
        controller.settings.set(
            "push_to_talk_enabled", voice_input_mode == "push_to_talk")
        controller.settings.set("wake_word", wake_word.strip())
        controller.settings.set("mic_device", microphone_device.strip())
        controller.settings.set("tts_engine", voice_engine)
        controller.settings.set("voice_id", None if voice_id == "default" else voice_id)
        controller.settings.set("edge_voice", voice_id if voice_engine == "edge" else "")
        controller.settings.set("kokoro_voice", voice_id if voice_engine == "kokoro" else "ef_dora")
        controller.settings.set("edge_speed", float(speech_rate))
        controller.settings.set("kokoro_speed", float(speech_rate))
        controller.settings.set("voice_rate", float(speech_rate))
        controller.settings.set("tts_volume", float(speech_volume))
        controller.settings.set("voice_volume", float(speech_volume))
        controller.stt.language = "" if speech_language == "auto" else speech_language
        controller.settings.set("stt_language", controller.stt.language)
        controller.settings.set("llm", llm_settings)
        previous_notifier = str(controller.settings.get(
            "reminder_notifier", "existing"))
        controller.settings.set("reminder_notifier", reminder_notifier)
        if reminder_notifier != previous_notifier:
            # La preferencia explícita debe retirar o activar los triggers
            # remotos; el valor heredado no altera el comportamiento anterior.
            controller._schedule_task_sync(services=("ticktick",))

    original_handle_user_text = controller.handle_user_text

    def handle_user_text(text: str, voice: bool = False) -> None:
        if controller._speaking:
            controller.tts.stop()
        emit({"type": "state", "state": "thinking"})
        original_handle_user_text(text, voice=voice)

    controller.handle_user_text = handle_user_text

    original_brain_step = controller._brain_step

    def brain_step(text: str, voice: bool = False) -> None:
        original_brain_step(text, voice=voice)
        if not controller._speaking:
            emit({"type": "state", "state": "idle"})

    controller._brain_step = brain_step
    history = [
        {
            "role": "assistant" if row["role"] == "aura" else (
                "system" if row["role"] == "system" else "user"),
            "text": row["text"],
        }
        for row in controller.db.recent_messages(60)
    ]
    emit({"type": "ready", "messages": history})
    emit({"type": "voice-call-state",
          "state": controller.voice_call.state.value})
    emit({"type": "integration-status",
          "statuses": integration_statuses(controller)})
    try:
        emit({"type": "streaming-credential-status",
              "status": streaming_credential_status(controller)})
    except Exception:
        logging.getLogger("aura.electron").exception(
            "Streaming credential status could not be loaded")
        emit({"type": "streaming-credential-status-error",
              "message": "No se pudo leer el estado de credenciales de streaming."})

    def start_background_services() -> None:
        try:
            controller._repair_integration_state()
        except Exception:
            logging.getLogger("aura.electron").exception(
                "Integration state repair failed")
        controller._start_microsoft_calendar_monitor()
        controller._late(15000, controller._integrations_periodic)
        controller.hydration_coach.start()
        controller._late(250, controller._reminder_scheduler)
        if controller.presence_controller is not None:
            controller.presence_controller.start()
            controller._apply_presence_state(controller.presence_controller.state)

    threading.Thread(
        target=start_background_services,
        name="aura-electron-background-start",
        daemon=True,
    ).start()
    threading.Thread(
        target=watch_presence,
        args=(controller,),
        name="aura-electron-presence",
        daemon=True,
    ).start()
    incoming: queue.Queue[tuple[str, object]] = queue.Queue()

    def read_requests() -> None:
        for line in sys.stdin:
            try:
                request = json.loads(line)
            except json.JSONDecodeError:
                incoming.put(("invalid-json", None))
                continue
            if (isinstance(request, dict)
                    and request.get("type") == "notification-ack"):
                request_id = request.get("requestId")
                if (isinstance(request_id, str)
                        and len(request_id) == 32
                        and all(char in "0123456789abcdef" for char in request_id)):
                    controller.window.resolve_notification(
                        request_id, request.get("delivered") is True)
                continue
            incoming.put(("request", request))
        incoming.put(("eof", None))

    threading.Thread(target=read_requests, name="aura-electron-stdin",
                      daemon=True).start()
    while True:
        kind, raw_request = incoming.get()
        if kind == "eof":
            break
        if kind == "invalid-json":
            emit({"type": "error", "text": "No pude leer el mensaje recibido."})
            continue
        request = raw_request
        if not isinstance(request, dict):
            emit({"type": "error", "text": "El mensaje recibido no es válido."})
            continue
        if request.get("type") == "stop":
            break
        if request.get("type") == "resume":
            threading.Thread(
                target=lambda: controller._reminder_scheduler().resume(),
                name="aura-reminders-resume", daemon=True).start()
            continue
        if request.get("type") == "speak":
            text = request.get("text")
            if not isinstance(text, str) or not text.strip() or len(text) > 500:
                emit({"type": "error", "text": "El texto para la prueba de voz no es válido."})
                continue
            controller.tts.say(text.strip())
            continue
        if request.get("type") == "preferences":
            try:
                apply_preferences(request.get("preferences"))
            except Exception:
                logging.getLogger("aura.electron").exception(
                    "Desktop preferences could not be applied")
                emit({"type": "error", "text": "No se pudieron aplicar los ajustes de Aura."})
            continue
        if request.get("type") == "secret-set":
            provider = request.get("provider")
            key = request.get("key")
            if provider not in ElectronSecretOverlay.PROVIDERS or not isinstance(key, str):
                emit({"type": "error", "text": "La clave del proveedor no tiene un formato válido."})
                continue
            try:
                controller.secrets.set_key(provider, key)
            except Exception:
                logging.getLogger("aura.electron").exception(
                    "Encrypted API key could not be installed in memory")
                emit({"type": "error", "text": "No se pudo activar la clave guardada."})
            continue
        if request.get("type") == "secret-delete":
            provider = request.get("provider")
            if provider not in ElectronSecretOverlay.PROVIDERS:
                emit({"type": "error", "text": "El proveedor de la clave no es válido."})
                continue
            controller.secrets._backend.delete_password("AURA Desktop", provider)
            continue
        if request.get("type") == "toggle-listening":
            threading.Thread(
                target=controller.toggle_listening,
                name="aura-electron-listen",
                daemon=True,
            ).start()
            continue
        if request.get("type") == "integration-action":
            handle_integration_action(controller, request)
            continue
        if request.get("type") == "integration-tasks-action":
            handle_integration_tasks_action(controller, request)
            continue
        if request.get("type") == "hydration-action":
            handle_hydration_action(controller, request)
            continue
        if request.get("type") == "alarm-action":
            handle_alarm_action(controller, request)
            continue
        if request.get("type") == "alarm-ui-action":
            handle_alarm_ui_action(controller, request)
            continue
        if request.get("type") == "launchpad-list":
            threading.Thread(
                target=handle_launchpad_request,
                args=(controller, request),
                name="aura-electron-launchpad",
                daemon=True,
            ).start()
            continue
        if request.get("type") == "automation-action":
            handle_automation_action(controller, request)
            continue
        if request.get("type") == "streaming-credential-action":
            handle_streaming_credential_action(controller, request)
            continue
        if request.get("type") != "message":
            emit({"type": "error", "text": "Tipo de mensaje desconocido."})
            continue
        text = request.get("text")
        voice = request.get("voice", False)
        if not isinstance(text, str) or not text.strip() or len(text) > 8000:
            emit({"type": "error", "text": "El mensaje no tiene un formato válido."})
            continue
        if not isinstance(voice, bool):
            emit({"type": "error", "text": "El origen del mensaje no es válido."})
            continue
        if text.strip().lower().rstrip("!") in controller.SETTINGS_COMMANDS:
            controller._chat_message("user", text.strip(), speak=False)
            controller._chat_message(
                "system",
                "El comando /settings ya no está disponible. Continúa usando "
                "el panel de control de Aura.",
                speak=False,
            )
            continue
        try:
            controller.handle_user_text(text, voice=voice)
        except Exception:
            logging.getLogger("aura.electron").exception(
                "Aura conversation turn failed")
            emit({
                "type": "error",
                "text": "No pude procesar ese mensaje; inténtalo de nuevo.",
            })
    controller._shutdown()
    controller.window.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
