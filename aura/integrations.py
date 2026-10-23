"""Notion and TickTick task adapters plus the explicit sync operation."""

from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote

import requests

from aura.dates_es import get_zone
from aura.tasks import norm

log = logging.getLogger("aura.integrations")

NOTION_VERSION = "2025-09-03"
NOTION_API = "https://api.notion.com/v1"
TICKTICK_API = "https://api.ticktick.com/open/v1"
REQUEST_TIMEOUT = 15


class IntegrationError(RuntimeError):
    """A remote integration failed without exposing credentials."""


@dataclass
class RemoteTask:
    id: str
    title: str
    description: str = ""
    due_utc: str | None = None
    status: str = "pending"
    url: str = ""
    list_id: str = ""
    has_time: bool | None = None


def _task_due(value: Any, timezone_name: str = "America/Santo_Domingo",
              date_only: bool = False) -> str | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("fecha remota invalida") from exc
    if date_only:
        local_date = parsed.date()
        parsed = datetime(
            local_date.year, local_date.month, local_date.day,
            tzinfo=get_zone(timezone_name))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat()


def _request(session: requests.Session, service: str, method: str, url: str,
             **kwargs: Any) -> dict[str, Any]:
    try:
        response = session.request(method, url, timeout=REQUEST_TIMEOUT,
                                   **kwargs)
    except requests.RequestException as exc:
        raise IntegrationError(
            f"{service}: fallo de red; revisa la conexion e intenta de nuevo."
        ) from exc
    if not response.ok:
        if response.status_code in (401, 403):
            message = "credencial invalida o sin permisos."
        elif response.status_code == 404:
            message = "recurso no encontrado o no compartido con la integracion."
        elif response.status_code == 429:
            message = "limite de solicitudes; intenta mas tarde."
        else:
            message = f"respuesta HTTP {response.status_code}."
        raise IntegrationError(f"{service}: {message}")
    try:
        data = response.json()
    except ValueError as exc:
        raise IntegrationError(
            f"{service}: respuesta inesperada del servicio."
        ) from exc
    if not isinstance(data, dict):
        raise IntegrationError(f"{service}: respuesta inesperada del servicio.")
    return data


class NotionAdapter:
    def __init__(self, token: str, data_source_id: str,
                 session: requests.Session | None = None,
                 timezone_name: str = "America/Santo_Domingo") -> None:
        self.data_source_id = data_source_id.strip()
        self.timezone_name = timezone_name
        self.session = session or requests.Session()
        self.session.headers.update({
            "Authorization": f"Bearer {token}",
            "Notion-Version": NOTION_VERSION,
            "Content-Type": "application/json",
        })
        self.properties: dict[str, dict[str, Any]] = {}

    def _call(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        return _request(self.session, "Notion", method, NOTION_API + path,
                        **kwargs)

    def validate(self) -> None:
        encoded_id = quote(self.data_source_id, safe="")
        try:
            data = self._call("GET", f"/data_sources/{encoded_id}")
        except IntegrationError as source_error:
            if "no encontrado" not in str(source_error):
                raise
            database = self._call("GET", f"/databases/{encoded_id}")
            sources = database.get("data_sources") or []
            if len(sources) != 1 or not sources[0].get("id"):
                raise IntegrationError(
                    "Notion: pega el ID de una fuente de datos con una sola "
                    "fuente asociada.") from source_error
            self.data_source_id = str(sources[0]["id"])
            data = self._call(
                "GET", f"/data_sources/{quote(self.data_source_id, safe='')}")
        self.properties = data.get("properties") or {}
        if not self._title_property():
            raise IntegrationError(
                "Notion: la fuente de datos debe tener una propiedad de titulo."
            )
        status_name = self._status_property()
        if not status_name:
            raise IntegrationError(
                "Notion: agrega una propiedad Status tipo Status o Select."
            )
        status_type = self.properties[status_name]["type"]
        options = {
            str(item.get("name", "")).casefold()
            for item in self.properties[status_name].get(status_type, {}).get(
                "options", [])
        }
        if not options.intersection({
                "done", "complete", "completed", "hecho", "hecha",
                "completada", "completado"}) or not options.intersection({
                    "to-do", "todo", "pending", "not started",
                    "in progress", "pendiente", "en progreso"}):
            raise IntegrationError(
                "Notion: Status debe tener una opcion pendiente y otra completada."
            )

    def list_tasks(self) -> list[RemoteTask]:
        if not self.properties:
            self.validate()
        tasks: list[RemoteTask] = []
        cursor = None
        while True:
            payload: dict[str, Any] = {"page_size": 100}
            if cursor:
                payload["start_cursor"] = cursor
            data = self._call(
                "POST",
                f"/data_sources/{quote(self.data_source_id, safe='')}/query",
                json=payload)
            for page in data.get("results", []):
                task = self._decode_page(page)
                if task:
                    tasks.append(task)
            if not data.get("has_more"):
                return tasks
            cursor = data.get("next_cursor")
            if not cursor:
                raise IntegrationError("Notion: cursor de paginacion invalido.")

    def create_task(self, task: RemoteTask) -> RemoteTask:
        if not self.properties:
            self.validate()
        data = self._call(
            "POST", "/pages",
            json={"parent": {"data_source_id": self.data_source_id},
                  "properties": self._encode_properties(task)})
        created = self._decode_page(data)
        if created is None:
            raise IntegrationError("Notion: no pude verificar la pagina creada.")
        return created

    def update_task(self, task: RemoteTask) -> RemoteTask:
        if not self.properties:
            self.validate()
        data = self._call(
            "PATCH", f"/pages/{quote(task.id, safe='')}",
            json={"properties": self._encode_properties(task)})
        updated = self._decode_page(data)
        if updated is None:
            raise IntegrationError("Notion: no pude verificar la pagina actualizada.")
        return updated

    def _title_property(self) -> str | None:
        for name, prop in self.properties.items():
            if prop.get("type") == "title":
                return name
        return None

    def _property_named(self, prop_type: str, aliases: tuple[str, ...]) -> str | None:
        for name, prop in self.properties.items():
            if name.casefold() in aliases and prop.get("type") == prop_type:
                return name
        for name, prop in self.properties.items():
            if prop.get("type") == prop_type:
                return name
        return None

    def _decode_page(self, page: dict[str, Any]) -> RemoteTask | None:
        props = page.get("properties") or {}
        title_name = self._title_property()
        if not title_name:
            return None
        title_prop = props.get(title_name) or {}
        title = "".join(
            part.get("plain_text", "")
            for part in title_prop.get("title", []))
        if not title.strip():
            return None
        due_name = self._property_named("date", ("due", "date", "fecha"))
        due_value = ((props.get(due_name) or {}).get("date") or {}) \
            .get("start") if due_name else None
        description_name = self._property_named(
            "rich_text", ("description", "notes", "descripcion", "notas"))
        description = "".join(
            part.get("plain_text", "")
            for part in (props.get(description_name) or {}).get("rich_text", [])
        ) if description_name else ""
        status_name = self._status_property()
        status_value = ""
        if status_name:
            status_prop = props.get(status_name) or {}
            status_value = ((status_prop.get("status")
                             or status_prop.get("select") or {}).get("name")
                            or "")
        complete = status_value.casefold() in {
            "done", "complete", "completed", "finished", "hecha", "hecho",
            "completada", "completado",
        }
        pending = status_value.casefold() in {
            "to-do", "todo", "pending", "not started", "in progress",
            "pendiente", "en progreso",
        }
        if not complete and not pending:
            raise IntegrationError(
                "Notion: una tarea no tiene un estado pendiente/completado "
                "reconocido.")
        return RemoteTask(
            id=str(page.get("id") or ""),
            title=title,
            description=description,
            due_utc=_task_due(
                due_value, self.timezone_name,
                date_only=bool(due_value and "T" not in str(due_value))),
            status="completed" if complete else "pending",
            url=str(page.get("url") or ""),
            has_time=bool(due_value and "T" in str(due_value)),
        )

    def _encode_properties(self, task: RemoteTask) -> dict[str, Any]:
        title_name = self._title_property()
        if not title_name:
            raise IntegrationError(
                "Notion: la fuente de datos debe tener una propiedad de titulo."
            )
        props: dict[str, Any] = {
            title_name: {"title": [{"text": {"content": task.title[:2000]}}]}
        }
        status_type = next(
            (prop.get("type") for name, prop in self.properties.items()
             if name.casefold() in ("status", "estado")
             and prop.get("type") in ("status", "select")), None)
        if status_type:
            status_name = next(
                name for name, prop in self.properties.items()
                if name.casefold() in ("status", "estado")
                and prop.get("type") == status_type)
            options = self.properties[status_name].get(status_type, {}).get(
                "options", [])
            aliases = ({"done", "completed", "complete", "hecho", "hecha"}
                       if task.status == "completed"
                       else {"to-do", "todo", "pending", "not started",
                             "in progress",
                             "pendiente", "en progreso"})
            option = next((item.get("name") for item in options
                           if str(item.get("name", "")).casefold() in aliases),
                          None)
            if option:
                props[status_name] = {status_type: {"name": option}}
            else:
                raise IntegrationError(
                    "Notion: Status no tiene una opcion compatible con la tarea."
                )
        description_name = self._property_named(
            "rich_text", ("description", "notes", "descripcion", "notas"))
        if description_name:
            props[description_name] = {
                "rich_text": ([{"text": {"content": task.description[:2000]}}]
                              if task.description else [])
            }
        due_name = self._property_named("date", ("due", "date", "fecha"))
        if due_name:
            due_start = _task_due(task.due_utc, self.timezone_name)
            if due_start and task.has_time is False:
                due_start = datetime.fromisoformat(due_start).astimezone(
                    get_zone(self.timezone_name)).date().isoformat()
            props[due_name] = {"date": {"start": due_start}
                               if task.due_utc else None}
        return props

    def _status_property(self) -> str | None:
        return next(
            (name for name, prop in self.properties.items()
             if name.casefold() in ("status", "estado")
             and prop.get("type") in ("status", "select")), None)


class TickTickAdapter:
    def __init__(self, token: str, project_id: str = "",
                 session: requests.Session | None = None,
                 timezone_name: str = "America/Santo_Domingo") -> None:
        self.project_id = project_id.strip()
        self.timezone_name = timezone_name
        self.session = session or requests.Session()
        self.session.headers.update({
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        })

    def _call(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        return _request(self.session, "TickTick", method,
                        TICKTICK_API + path, **kwargs)

    def projects(self) -> list[dict[str, Any]]:
        try:
            response = self.session.get(
                TICKTICK_API + "/project", timeout=REQUEST_TIMEOUT)
        except requests.RequestException as exc:
            raise IntegrationError(
                "TickTick: fallo de red; revisa la conexion e intenta de nuevo."
            ) from exc
        if not response.ok:
            if response.status_code in (401, 403):
                raise IntegrationError("TickTick: credencial invalida o sin permisos.")
            raise IntegrationError(f"TickTick: respuesta HTTP {response.status_code}.")
        try:
            projects = response.json()
        except ValueError as exc:
            raise IntegrationError(
                "TickTick: respuesta inesperada del servicio."
            ) from exc
        if not isinstance(projects, list):
            raise IntegrationError("TickTick: respuesta inesperada del servicio.")
        return projects

    def selected_project(self) -> str:
        if self.project_id:
            return self.project_id
        projects = self.projects()
        project = next((p for p in projects if p.get("kind") == "TASK"), None)
        if not project and projects:
            project = projects[0]
        if not project or not project.get("id"):
            raise IntegrationError("TickTick: no encontre una lista de tareas.")
        self.project_id = str(project["id"])
        return self.project_id

    def validate(self) -> None:
        projects = self.projects()
        if self.project_id and not any(
                str(project.get("id")) == self.project_id
                for project in projects):
            raise IntegrationError(
                "TickTick: la lista configurada no existe o no es accesible."
            )
        if not self.project_id and not projects:
            raise IntegrationError("TickTick: la cuenta no tiene listas accesibles.")

    def list_tasks(self) -> list[RemoteTask]:
        project_id = self.selected_project()
        data = self._call(
            "GET", f"/project/{quote(project_id, safe='')}/data")
        tasks: list[RemoteTask] = []
        for item in data.get("tasks", []):
            title = str(item.get("title") or "").strip()
            task_id = str(item.get("id") or "")
            if not title or not task_id:
                continue
            tasks.append(RemoteTask(
                id=task_id,
                title=title,
                description=str(item.get("content") or ""),
                due_utc=_task_due(
                    item.get("dueDate"), self.timezone_name,
                    date_only=bool(item.get("isAllDay"))),
                status="completed" if int(item.get("status") or 0) == 2
                else "pending",
                list_id=str(item.get("projectId") or project_id),
                has_time=bool(item.get("dueDate")
                              and "T" in str(item.get("dueDate"))
                              and not item.get("isAllDay")),
            ))
        return tasks

    def create_task(self, task: RemoteTask) -> RemoteTask:
        project_id = self.selected_project()
        data = self._call(
            "POST", "/task",
            json={"title": task.title, "content": task.description,
                  "dueDate": task.due_utc, "projectId": project_id,
                  "isAllDay": task.has_time is False,
                  "status": 2 if task.status == "completed" else 0})
        created = self._decode_task(data)
        if created is None:
            raise IntegrationError("TickTick: no pude verificar la tarea creada.")
        return created

    def update_task(self, task: RemoteTask) -> RemoteTask:
        project_id = task.list_id or self.selected_project()
        data = self._call(
            "POST", "/task",
            json={"id": task.id, "title": task.title,
                  "content": task.description, "dueDate": task.due_utc,
                  "projectId": project_id,
                  "isAllDay": task.has_time is False,
                  "status": 2 if task.status == "completed" else 0})
        updated = self._decode_task(data)
        if updated is None:
            raise IntegrationError("TickTick: no pude verificar la tarea actualizada.")
        return updated

    def _decode_task(self, item: dict[str, Any]) -> RemoteTask | None:
        task_id = str(item.get("id") or "")
        title = str(item.get("title") or "").strip()
        if not task_id or not title:
            return None
        return RemoteTask(
            id=task_id,
            title=title,
            description=str(item.get("content") or ""),
            due_utc=_task_due(
                item.get("dueDate"), self.timezone_name,
                date_only=bool(item.get("isAllDay"))),
            status="completed" if int(item.get("status") or 0) == 2
            else "pending",
            list_id=str(item.get("projectId") or ""),
            has_time=bool(item.get("dueDate")
                          and "T" in str(item.get("dueDate"))
                          and not item.get("isAllDay")),
        )


class IntegrationSync:
    """Synchronize linked tasks without silently overwriting concurrent edits."""

    def __init__(self, db, task_store, settings, secret_store) -> None:
        self.db = db
        self.task_store = task_store
        self.settings = settings
        self.secret_store = secret_store
        self._sync_lock = threading.Lock()

    def configured_adapters(self) -> list[tuple[str, Any]]:
        integration_settings = self.settings.get("integrations", {})
        adapters: list[tuple[str, Any]] = []
        notion_id = str(integration_settings.get("notion_data_source_id") or "")
        notion_token = self.secret_store.get_integration_secret("notion")
        timezone_name = str(self.settings.get(
            "timezone", "America/Santo_Domingo"))
        if integration_settings.get("notion") and notion_token and notion_id:
            adapters.append((
                "notion",
                NotionAdapter(notion_token, notion_id,
                              timezone_name=timezone_name)))
        ticktick_token = self.secret_store.get_integration_secret("ticktick")
        if integration_settings.get("ticktick") and ticktick_token:
            adapters.append((
                "ticktick",
                TickTickAdapter(
                    ticktick_token,
                    str(integration_settings.get("ticktick_project_id") or ""),
                    timezone_name=timezone_name)))
        return adapters

    def sync(self) -> str:
        with self._sync_lock:
            return self._sync_locked()

    def _sync_locked(self) -> str:
        adapters = self.configured_adapters()
        if not adapters:
            raise IntegrationError(
                "No hay integraciones activas. Configura Notion o TickTick en /settings."
            )
        imported = 0
        created = 0
        updated = 0
        errors: list[str] = []
        for service, adapter in adapters:
            try:
                self._refresh_adapter_token(service, adapter)
                remote_tasks = adapter.list_tasks()
                mappings = self.db.query(
                    "SELECT * FROM task_mapping WHERE "
                    + ("notion_page_id IS NOT NULL" if service == "notion"
                       else "ticktick_task_id IS NOT NULL"))
                by_remote = {
                    str(row["notion_page_id"] if service == "notion"
                        else row["ticktick_task_id"]): row
                    for row in mappings
                }
                remote_by_id = {task.id: task for task in remote_tasks}
                blocked_local_ids: set[int] = set()
                for remote in remote_tasks:
                    mapping = by_remote.get(remote.id)
                    if mapping is None:
                        candidate = self._local_match(service, remote, adapter)
                        if candidate is None:
                            title_matches = self._local_title_candidates(
                                service, remote.title)
                            if title_matches:
                                blocked_local_ids.update(
                                    row["id"] for row in title_matches)
                                errors.append(
                                    f"{service}: «{remote.title[:80]}» "
                                    "coincide por titulo pero difiere en sus "
                                    "datos; no vincule ni sobrescribi tareas.")
                                continue
                            task = self.task_store.create_raw(
                                remote.title, description=remote.description,
                                due_utc=remote.due_utc,
                                has_time=self._remote_has_time(remote),
                                due_display=self._due_display(
                                    remote.due_utc,
                                    self._remote_has_time(remote)))
                            local_id = task.id
                            if remote.status == "completed":
                                self.task_store.complete(local_id)
                            imported += 1
                        else:
                            local_id = candidate
                        self._save_mapping(local_id, service, remote, adapter)
                    else:
                        local_id = mapping["local_task_id"]
                        local_row = self.db.query_one(
                            "SELECT * FROM tasks WHERE id=?", (local_id,))
                        if local_row is None:
                            errors.append(
                                f"{service}: no existe la tarea local vinculada.")
                            continue
                        try:
                            state = json.loads(mapping["last_state"] or "{}")
                        except (ValueError, TypeError):
                            state = {}
                        baseline = state.get(service)
                        local_now = self._local_snapshot(local_row, adapter)
                        remote_now = self._remote_snapshot(remote, adapter)
                        if baseline is None:
                            if local_now != remote_now:
                                errors.append(
                                    f"{service}: conflicto inicial en "
                                    f"«{remote.title[:80]}»; no hice cambios.")
                                continue
                            self._save_mapping(
                                local_id, service, remote, adapter)
                            continue
                        local_changed = local_now != baseline.get("local")
                        remote_changed = remote_now != baseline.get("remote")
                        if (local_changed and remote_changed
                                and local_now != remote_now):
                            errors.append(
                                f"{service}: «{remote.title[:80]}» cambió "
                                "en AURA y en el servicio; no sobrescribí nada.")
                            continue
                        if remote_changed and not local_changed:
                            self._apply_remote(local_id, remote, adapter)
                            updated += 1
                        elif local_changed and not remote_changed:
                            local_row = self.db.query_one(
                                "SELECT * FROM tasks WHERE id=?", (local_id,))
                            outgoing = self._local_remote_task(
                                local_row, remote.id, adapter, remote)
                            remote = adapter.update_task(outgoing)
                            updated += 1
                        self._save_mapping(local_id, service, remote, adapter)
                for row in self.db.query("SELECT * FROM tasks"):
                    mapping = self.db.query_one(
                        "SELECT * FROM task_mapping WHERE local_task_id=?",
                        (row["id"],))
                    remote_id = ((mapping["notion_page_id"] if service == "notion"
                                  else mapping["ticktick_task_id"])
                                 if mapping else None)
                    if row["id"] in blocked_local_ids:
                        continue
                    if remote_id:
                        if str(remote_id) not in remote_by_id:
                            errors.append(
                                f"{service}: falta la tarea remota vinculada "
                                f"a «{row['title'][:80]}»; no la recreé.")
                        continue
                    try:
                        outgoing = self._local_remote_task(
                            row, "", adapter, None)
                        result = adapter.create_task(outgoing)
                        self._save_mapping(row["id"], service, result, adapter)
                        created += 1
                    except IntegrationError as exc:
                        errors.append(f"{service}: tarea {row['id']}: {exc}")
            except IntegrationError as exc:
                errors.append(str(exc))
            except (KeyError, TypeError, ValueError) as exc:
                log.exception("%s sync response could not be parsed", service)
                errors.append(f"{service}: respuesta del servicio invalida.")
        if errors:
            self._record_sync_state("all", error="; ".join(errors)[:1000])
            raise IntegrationError(
                f"Sincronizacion incompleta ({imported} importadas, "
                f"{created} creadas, {updated} actualizadas). "
                + " ".join(errors[:3]))
        self._record_sync_state("all", success=True)
        return (f"Sincronizacion lista: {imported} importadas, "
                f"{created} creadas y {updated} actualizadas.")

    def validate(self, service: str) -> None:
        for name, adapter in self.configured_adapters():
            if name == service:
                self._refresh_adapter_token(name, adapter)
                adapter.validate()
                return
        raise IntegrationError(
            f"{service.capitalize()} no esta configurado en /settings.")

    def _refresh_adapter_token(self, service: str, adapter) -> None:
        from aura.integration_oauth import refresh_if_expiring

        access_token = refresh_if_expiring(service, self.secret_store)
        adapter.session.headers.update({
            "Authorization": f"Bearer {access_token}"})

    def _local_remote_task(self, row, remote_id: str, adapter,
                           previous: RemoteTask | None) -> RemoteTask:
        notion_url = previous.url if previous else ""
        list_id = (previous.list_id if previous else "")
        if isinstance(adapter, TickTickAdapter) and not list_id:
            list_id = adapter.selected_project()
        return RemoteTask(
            id=remote_id, title=row["title"], description=row["description"],
            due_utc=row["due_utc"], status=row["status"], url=notion_url,
            list_id=list_id, has_time=bool(row["has_time"]))

    @staticmethod
    def _remote_snapshot(task: RemoteTask, adapter) -> dict[str, Any]:
        snapshot = {
            "title": task.title,
            "description": task.description or "",
            "due_utc": _task_due(task.due_utc),
            "status": task.status,
            "has_time": (task.has_time if task.has_time is not None
                         else bool(task.due_utc and "T" in task.due_utc)),
        }
        if isinstance(adapter, NotionAdapter):
            if not adapter._property_named(
                    "rich_text", ("description", "notes", "descripcion", "notas")):
                snapshot["description"] = ""
            if not adapter._property_named("date", ("due", "date", "fecha")):
                snapshot["due_utc"] = None
        return snapshot

    def _local_snapshot(self, row, adapter) -> dict[str, Any]:
        local = RemoteTask(
            "", row["title"], row["description"], row["due_utc"],
            row["status"], has_time=bool(row["has_time"]))
        return self._remote_snapshot(local, adapter)

    def _local_match(self, service: str, remote: RemoteTask,
                     adapter) -> int | None:
        candidates = self._local_title_candidates(service, remote.title)
        target = self._remote_snapshot(remote, adapter)
        matches = [
            row["id"] for row in candidates
            if self._local_snapshot(row, adapter) == target
        ]
        return matches[0] if len(matches) == 1 else None

    def _local_title_candidates(self, service: str, title: str) -> list[Any]:
        candidates = self.db.query(
            "SELECT t.* FROM tasks t "
            "LEFT JOIN task_mapping m ON m.local_task_id=t.id "
            "WHERE " + ("m.notion_page_id IS NULL" if service == "notion"
                         else "m.ticktick_task_id IS NULL"))
        return [row for row in candidates
                if norm(row["title"]) == norm(title)]

    def _apply_remote(self, local_id: int, remote: RemoteTask, adapter) -> None:
        current = self.db.query_one(
            "SELECT description, due_utc, has_time FROM tasks WHERE id=?",
            (local_id,))
        if current is None:
            raise IntegrationError("La tarea local vinculada ya no existe.")
        description = remote.description
        due = _task_due(remote.due_utc)
        has_time = remote.has_time
        if isinstance(adapter, NotionAdapter):
            if not adapter._property_named(
                    "rich_text", ("description", "notes", "descripcion", "notas")):
                description = current["description"]
            if not adapter._property_named("date", ("due", "date", "fecha")):
                due = current["due_utc"]
                has_time = bool(current["has_time"])
        completed_at = time.time() if remote.status == "completed" else None
        effective_has_time = (has_time if has_time is not None
                              else bool(due and "T" in due))
        self.db.execute(
            "UPDATE tasks SET title=?, description=?, due_utc=?, has_time=?, "
            "due_display=?, status=?, completed_at=?, updated_at=? WHERE id=?",
            (remote.title, description, due,
             int(effective_has_time),
             self._due_display(due, effective_has_time),
             remote.status, completed_at, time.time(), local_id))

    def _due_display(self, due_utc: str | None,
                     has_time: bool | None) -> str:
        if not due_utc:
            return ""
        due = datetime.fromisoformat(due_utc).astimezone(get_zone(
            str(self.settings.get("timezone", "America/Santo_Domingo"))))
        return due.strftime("%d/%m/%Y %H:%M" if has_time else "%d/%m/%Y")

    @staticmethod
    def _remote_has_time(task: RemoteTask) -> bool:
        if task.has_time is not None:
            return task.has_time
        return bool(task.due_utc and "T" in task.due_utc)

    def _save_mapping(self, local_id: int, service: str,
                      remote: RemoteTask, adapter) -> None:
        row = self.db.query_one(
            "SELECT * FROM task_mapping WHERE local_task_id=?", (local_id,))
        now = time.time()
        local_row = self.db.query_one(
            "SELECT * FROM tasks WHERE id=?", (local_id,))
        if local_row is None:
            raise IntegrationError("La tarea local vinculada ya no existe.")
        state: dict[str, Any] = {}
        if row and row["last_state"]:
            try:
                state = json.loads(row["last_state"])
            except (ValueError, TypeError):
                state = {}
        state[service] = {
            "local": self._local_snapshot(local_row, adapter),
            "remote": self._remote_snapshot(remote, adapter),
        }
        serialized_state = json.dumps(state, ensure_ascii=False)
        if row:
            if service == "notion":
                self.db.execute(
                    "UPDATE task_mapping SET notion_page_id=?, notion_url=?, "
                    "title_norm=?, last_state=?, last_synced=?, needs_retry=0, "
                    "last_error=NULL "
                    "WHERE id=?",
                    (remote.id, remote.url, norm(remote.title),
                     serialized_state, now,
                     row["id"]))
            else:
                self.db.execute(
                    "UPDATE task_mapping SET ticktick_task_id=?, "
                    "ticktick_list_id=?, title_norm=?, last_state=?, last_synced=?, "
                    "needs_retry=0, last_error=NULL WHERE id=?",
                    (remote.id, remote.list_id, norm(remote.title),
                     serialized_state, now,
                     row["id"]))
        elif service == "notion":
            self.db.execute(
                "INSERT INTO task_mapping (local_task_id, notion_page_id, "
                "notion_url, title_norm, last_state, last_synced) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (local_id, remote.id, remote.url, norm(remote.title),
                 serialized_state, now))
        else:
            self.db.execute(
                "INSERT INTO task_mapping (local_task_id, ticktick_task_id, "
                "ticktick_list_id, title_norm, last_state, last_synced) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (local_id, remote.id, remote.list_id, norm(remote.title),
                 serialized_state, now))

    def _record_sync_state(self, key: str, success: bool = False,
                           error: str = "") -> None:
        if success:
            self.db.execute(
                "INSERT INTO sync_state (key, last_success, last_error) "
                "VALUES (?, ?, NULL) ON CONFLICT(key) DO UPDATE SET "
                "last_success=excluded.last_success, last_error=NULL",
                (key, time.time()))
        else:
            self.db.execute(
                "INSERT INTO sync_state (key, last_error) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET last_error=excluded.last_error",
                (key, error))


# -- catalogos para "conectar por cuenta" (eleccion por NOMBRE, sin IDs) -----

def _notion_plain_text(value: Any) -> str:
    """Concatena los trozos de titulo de Notion ("rich_text" -> plano)."""
    if not isinstance(value, list):
        return ""
    parts: list[str] = []
    for chunk in value:
        if not isinstance(chunk, dict):
            continue
        text = chunk.get("plain_text")
        if not text and isinstance(chunk.get("text"), dict):
            text = chunk["text"].get("content")
        if text:
            parts.append(str(text))
    return "".join(parts)


def list_notion_data_sources(token: str) -> list[dict[str, str]]:
    """Fuentes de datos de las bases where el usuario dio acceso.

    Usa POST /v1/search: solo devuelve bases donde concediste acceso en
    la ventana de autorizacion (paso "Seleccion de paginas"), asi el
    catalogo que AURA te muestra en el chat es exactamente lo jugable.
    Una pagina de 100 basa sobra para una cuenta personal.
    """
    session = requests.Session()
    session.headers.update({
        "Authorization": f"Bearer {token}",
        "Notion-Version": NOTION_VERSION,
    })
    payload = {"filter": {"property": "object", "value": "database"},
               "page_size": 100}
    data = _request(session, "Notion", "POST", NOTION_API + "/search",
                    json=payload)
    results = data.get("results") or []
    sources: list[dict[str, str]] = []
    for item in results:
        if not isinstance(item, dict) or item.get("object") != "database":
            continue
        name = _notion_plain_text(item.get("title")) or "(sin nombre)"
        declared = item.get("data_sources")
        if isinstance(declared, list) and declared:
            for src in declared:
                if isinstance(src, dict) and src.get("id"):
                    sources.append({"id": str(src["id"]),
                                    "name": name,
                                    "data_source_id": str(src["id"]),
                                    "database_id": str(item.get("id") or "")})
        elif item.get("id"):
            # modelo antiguo de API: la propia base es la fuente de datos
            sources.append({"id": str(item["id"]),
                            "name": name,
                            "data_source_id": str(item["id"]),
                            "database_id": str(item["id"])})
    return sources


def list_ticktick_projects(token: str) -> list[dict[str, str]]:
    """Listas de TickTick accesible (id + nombre + kind) para elegir chateando."""
    adapter = TickTickAdapter(token)
    options: list[dict[str, str]] = []
    for project in adapter.projects():
        if not isinstance(project, dict) or not project.get("id"):
            continue
        options.append({
            "id": str(project["id"]),
            "name": str(project.get("name") or "(sin nombre)"),
            "kind": str(project.get("kind") or ""),
        })
    return options
