"""Notion and TickTick task adapters plus the explicit sync operation."""

from __future__ import annotations

import json
import logging
import re
import threading
import time
import unicodedata
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote

import requests

from aura.dates_es import get_zone
from aura.tasks import Task, norm

log = logging.getLogger("aura.integrations")

NOTION_VERSION = "2025-09-03"
NOTION_API = "https://api.notion.com/v1"
TICKTICK_API = "https://api.ticktick.com/open/v1"
REQUEST_TIMEOUT = 15


class IntegrationError(RuntimeError):
    """A remote integration failed without exposing credentials."""


def integration_task_sources(
    notion_page_id: str | None,
    ticktick_task_id: str | None,
) -> list[str]:
    sources = []
    if notion_page_id:
        sources.append("notion")
    if ticktick_task_id:
        sources.append("ticktick")
    return sources or ["aura"]


_HEX32 = re.compile(r"(?<![0-9a-fA-F])[0-9a-fA-F]{32}(?![0-9a-fA-F])")
_DASHED_UUID = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")


def notion_page_id_from_url(value: str) -> str | None:
    """Extrae el id de una pagina de Notion desde una URL, un id con guiones
    o el id compacto que copia el propio Notion.

    Devuelve el UUID con guiones (formato que acepta la API) o None. No
    inventa ids: si el texto no contiene un UUID, no hay destino. Se buscan
    primero los 32 hex aislados para no comerse letras del slug de la URL.
    """
    raw = str(value or "").strip()
    if not raw:
        return None
    dashed = _DASHED_UUID.findall(raw)
    if dashed:
        compact = dashed[-1].replace("-", "").lower()
    else:
        matches = _HEX32.findall(raw)
        if not matches:
            return None
        compact = matches[-1].lower()
    return (f"{compact[:8]}-{compact[8:12]}-{compact[12:16]}-"
            f"{compact[16:20]}-{compact[20:]}")


def notion_note_title(text: str, limit: int = 80) -> str:
    """Titulo corto y legible para una nota rapida (primera linea)."""
    first = (text or "").strip().splitlines()[0].strip() if text.strip() else ""
    first = re.sub(r"^#{1,3}\s+", "", first)
    first = " ".join(first.split())
    if len(first) <= limit:
        return first
    cut = first[:limit].rsplit(" ", 1)[0].rstrip(" ,;:.")
    return (cut or first[:limit]).rstrip() + "…"


def _notion_text_chunks(text: str, size: int = 1800) -> list[str]:
    """Trocea texto para bloques rich_text (limite 2000 por objeto)."""
    value = (text or "").strip()
    chunks: list[str] = []
    while value:
        if len(value) <= size:
            chunks.append(value)
            break
        cut = value.rfind("\n", 0, size)
        if cut < size // 2:
            cut = value.rfind(" ", 0, size)
        if cut < size // 2:
            cut = size
        chunks.append(value[:cut].strip())
        value = value[cut:].strip()
    return [chunk for chunk in chunks if chunk]


def _notion_note_blocks(text: str) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    paragraph: list[str] = []

    def add_block(block_type: str, value: str, **extra: Any) -> None:
        content = {
            "rich_text": [
                {"type": "text", "text": {"content": chunk}}
                for chunk in _notion_text_chunks(value)
            ],
            **extra,
        }
        blocks.append({
            "object": "block",
            "type": block_type,
            block_type: content,
        })

    def flush_paragraph() -> None:
        if paragraph:
            add_block("paragraph", " ".join(paragraph))
            paragraph.clear()

    for raw_line in (text or "").splitlines():
        line = raw_line.strip()
        if not line:
            flush_paragraph()
            continue
        heading = re.match(r"^(#{1,3})\s+(.+)$", line)
        if heading:
            flush_paragraph()
            add_block(f"heading_{len(heading.group(1))}", heading.group(2))
            continue
        checkbox = re.match(r"^[-*]\s+\[([ xX])\]\s+(.+)$", line)
        if checkbox:
            flush_paragraph()
            add_block("to_do", checkbox.group(2),
                      checked=checkbox.group(1).strip().lower() == "x")
            continue
        bullet = re.match(r"^[-*•]\s+(.+)$", line)
        if bullet:
            flush_paragraph()
            add_block("bulleted_list_item", bullet.group(1))
            continue
        numbered = re.match(r"^\d+[.)]\s+(.+)$", line)
        if numbered:
            flush_paragraph()
            add_block("numbered_list_item", numbered.group(1))
            continue
        paragraph.append(line)
    flush_paragraph()
    if len(blocks) > 100:
        raise IntegrationError(
            "Notion: la nota contiene demasiados bloques para crearla de una vez.")
    return blocks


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


@dataclass(frozen=True)
class NotionNoteCategory:
    id: str
    name: str


@dataclass(frozen=True)
class NotionNotesDatabase:
    data_source_id: str
    title_property: str
    category_property: str = ""
    category_property_type: str = ""
    categories: tuple[NotionNoteCategory, ...] = ()


def _task_due(value: Any, timezone_name: str = "America/Santiago",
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
             *, retryable: bool = False, allow_list: bool = False,
             allow_empty: bool = False, **kwargs: Any) -> Any:
    response = None
    for attempt in range(4):
        try:
            response = session.request(
                method, url, timeout=REQUEST_TIMEOUT, **kwargs)
        except requests.RequestException as exc:
            if retryable and attempt < 3:
                time.sleep(min(0.5 * (2 ** attempt), 4.0))
                continue
            raise IntegrationError(
                f"{service}: fallo de red; revisa la conexion e intenta de nuevo."
            ) from exc
        if response.ok:
            break
        status = response.status_code
        if retryable and attempt < 3 and (
                status == 429 or 500 <= status <= 599):
            retry_after = getattr(response, "headers", {}).get("Retry-After")
            try:
                delay = float(retry_after) if retry_after is not None \
                    else 0.5 * (2 ** attempt)
            except (TypeError, ValueError):
                delay = 0.5 * (2 ** attempt)
            time.sleep(max(0.2, min(delay, 8.0)))
            continue
        if status in (401, 403):
            message = "credencial invalida o sin permisos."
        elif status == 404:
            message = "recurso no encontrado o no compartido con la integracion."
        elif status == 429:
            message = "limite de solicitudes; intenta mas tarde."
        else:
            message = f"respuesta HTTP {status}."
        raise IntegrationError(f"{service}: {message}")
    if response is None:
        raise IntegrationError(f"{service}: fallo de red; intenta de nuevo.")
    if response.status_code == 204:
        return {}
    if allow_empty and not getattr(response, "content", b""):
        return {}
    try:
        data = response.json()
    except ValueError as exc:
        if allow_empty:
            return {}
        raise IntegrationError(
            f"{service}: respuesta inesperada del servicio."
        ) from exc
    if allow_empty and data is None:
        return {}
    if not isinstance(data, dict) and not (
            allow_list and isinstance(data, list)):
        raise IntegrationError(f"{service}: respuesta inesperada del servicio.")
    return data


class NotionAdapter:
    def __init__(self, token: str, data_source_id: str,
                 session: requests.Session | None = None,
                 timezone_name: str = "America/Santiago") -> None:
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
        retryable = (
            method in {"GET", "PATCH"}
            or (method == "POST" and path.endswith("/query")))
        return _request(self.session, "Notion", method, NOTION_API + path,
                        retryable=retryable, **kwargs)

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
        complete_options = options.intersection({
            "done", "complete", "completed", "finished", "hecho", "hecha",
            "completada", "completado", "closed", "cerrada", "cerrado",
        })
        if not complete_options or len(options) == len(complete_options):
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

    def find_notes_database(self, root_page_id: str) -> NotionNotesDatabase:
        page_id = notion_page_id_from_url(root_page_id)
        if not page_id:
            raise IntegrationError("Notion: la pagina de notas no es valida.")

        pending = [(page_id, 0)]
        visited: set[str] = set()
        database_ids: list[str] = []
        scanned = 0
        while pending and scanned < 1000:
            block_id, depth = pending.pop()
            if block_id in visited or depth > 4:
                continue
            visited.add(block_id)
            cursor = None
            while scanned < 1000:
                params: dict[str, Any] = {"page_size": 100}
                if cursor:
                    params["start_cursor"] = cursor
                data = self._call(
                    "GET",
                    f"/blocks/{quote(block_id, safe='')}/children",
                    params=params)
                for block in data.get("results") or []:
                    if not isinstance(block, dict):
                        continue
                    scanned += 1
                    block_type = str(block.get("type") or "")
                    child_id = str(block.get("id") or "")
                    if block_type == "child_database" and child_id:
                        database_ids.append(child_id)
                    elif (child_id and block.get("has_children")
                          and depth < 4):
                        pending.append((child_id, depth + 1))
                if not data.get("has_more"):
                    break
                cursor = data.get("next_cursor")
                if not cursor:
                    raise IntegrationError(
                        "Notion: cursor invalido al buscar la base de notas.")

        candidates: list[tuple[str, str, dict[str, Any], str, str]] = []
        for database_id in dict.fromkeys(database_ids):
            database = self._call(
                "GET", f"/databases/{quote(database_id, safe='')}")
            sources = database.get("data_sources") or []
            if not sources:
                continue
            for source in sources:
                source_id = str(source.get("id") or "")
                if not source_id:
                    continue
                source_data = self._call(
                    "GET", f"/data_sources/{quote(source_id, safe='')}")
                properties = source_data.get("properties") or {}
                title_property = next(
                    (name for name, prop in properties.items()
                     if isinstance(prop, dict) and prop.get("type") == "title"),
                    "")
                category_property = next(
                    ((name, prop) for name, prop in properties.items()
                     if isinstance(prop, dict)
                     and prop.get("type") in {
                         "relation", "select", "multi_select"}
                     and ("categor" in _notion_name_key(name)
                          or "category" in _notion_name_key(name))),
                    ("", {}),
                )
                if title_property:
                    candidates.append((
                        source_id,
                        _notion_plain_text(source_data.get("title")),
                        properties,
                        title_property,
                        category_property[0],
                    ))

        named = [candidate for candidate in candidates
                 if _notion_name_key(candidate[1]) in {"notas", "notes"}]
        if len(named) == 1:
            selected = named[0]
        elif len(named) > 1:
            raise IntegrationError(
                "Notion: encontre varias bases llamadas Notas; "
                "deja una sola en la pagina configurada.")
        elif len(candidates) == 1:
            selected = candidates[0]
        elif not candidates:
            raise IntegrationError(
                "Notion: no encontre una base de notas con propiedad "
                "de titulo dentro de la pagina configurada.")
        else:
            raise IntegrationError(
                "Notion: encontre varias bases de notas; deja una sola en "
                "la pagina configurada.")

        source_id, _name, properties, title_property, category_property = selected
        category_schema = properties.get(category_property) or {}
        category_type = str(category_schema.get("type") or "")
        categories: list[NotionNoteCategory] = []
        if category_type == "relation":
            relation = category_schema.get("relation") or {}
            category_source_id = str(relation.get("data_source_id") or "")
            if not category_source_id and relation.get("database_id"):
                category_database = self._call(
                    "GET",
                    f"/databases/{quote(str(relation['database_id']), safe='')}")
                sources = category_database.get("data_sources") or []
                if len(sources) == 1:
                    category_source_id = str(sources[0].get("id") or "")
            if not category_source_id:
                raise IntegrationError(
                    "Notion: no pude identificar la base de datos de categorias.")
            category_data = self._call(
                "GET",
                f"/data_sources/{quote(category_source_id, safe='')}")
            category_title = next(
                (name for name, prop in
                 (category_data.get("properties") or {}).items()
                 if isinstance(prop, dict) and prop.get("type") == "title"),
                "")
            if not category_title:
                raise IntegrationError(
                    "Notion: la base de categorias no tiene una propiedad de titulo.")
            cursor = None
            while True:
                payload: dict[str, Any] = {"page_size": 100}
                if cursor:
                    payload["start_cursor"] = cursor
                page = self._call(
                    "POST",
                    f"/data_sources/{quote(category_source_id, safe='')}/query",
                    json=payload)
                for item in page.get("results") or []:
                    if (not isinstance(item, dict) or item.get("archived")
                            or item.get("in_trash")):
                        continue
                    category_id = str(item.get("id") or "")
                    title = (item.get("properties") or {}).get(
                        category_title) or {}
                    name = _notion_plain_text(title.get("title"))
                    if category_id and name:
                        categories.append(NotionNoteCategory(category_id, name))
                if not page.get("has_more"):
                    break
                cursor = page.get("next_cursor")
                if not cursor:
                    raise IntegrationError(
                        "Notion: cursor invalido al leer las categorias.")
        elif category_type in {"select", "multi_select"}:
            options = category_schema.get(category_type, {}).get("options", [])
            categories = [
                NotionNoteCategory(
                    str(option.get("id") or ""),
                    str(option.get("name") or "").strip())
                for option in options
                if isinstance(option, dict) and option.get("name")
            ]
        elif category_type:
            raise IntegrationError(
                "Notion: la propiedad Categoria debe ser relacion o seleccion.")

        return NotionNotesDatabase(
            data_source_id=source_id,
            title_property=title_property,
            category_property=category_property,
            category_property_type=category_type,
            categories=tuple(categories),
        )

    def create_database_note(
        self,
        database: NotionNotesDatabase,
        text: str,
        category: NotionNoteCategory | None = None,
    ) -> dict[str, str]:
        if category is not None and category not in database.categories:
            raise IntegrationError(
                "Notion: la categoria elegida no pertenece a la base de notas.")
        body = (text or "").strip()
        title = notion_note_title(body)
        if not title:
            raise IntegrationError("Notion: la nota esta vacia.")
        lines = body.splitlines()
        remaining = "\n".join(lines[1:]).strip() if lines else ""
        payload: dict[str, Any] = {
            "parent": {"data_source_id": database.data_source_id},
            "properties": {
                database.title_property: {
                    "title": [{
                        "type": "text",
                        "text": {"content": title[:2000]},
                    }]
                },
            },
        }
        if category is not None:
            if not database.category_property:
                raise IntegrationError(
                    "Notion: la base no admite categorias para esta nota.")
            if database.category_property_type == "relation":
                category_value = {"relation": [{"id": category.id}]}
            elif database.category_property_type == "select":
                category_value = {"select": {"name": category.name}}
            elif database.category_property_type == "multi_select":
                category_value = {
                    "multi_select": [{"name": category.name}],
                }
            else:
                raise IntegrationError(
                    "Notion: tipo de categoria no compatible.")
            payload["properties"][database.category_property] = category_value
        children = _notion_note_blocks(remaining)
        if children:
            payload["children"] = children
        data = self._call("POST", "/pages", json=payload)
        page_id = str(data.get("id") or "")
        if notion_page_id_from_url(page_id) is None:
            raise IntegrationError("Notion: no pude verificar la nota creada.")
        return {"id": page_id, "url": str(data.get("url") or "")}

    def create_note(self, parent_page_id: str, text: str) -> dict[str, str]:
        """Crea una pagina-nota hija de una pagina compartida.

        No usa la fuente de datos de tareas: una nota es una pagina normal
        (parent page_id) y su cuerpo va en parrafos reales de Notion. Se
        verifica que el servicio devuelva id antes de reportar exito.
        """
        parent = notion_page_id_from_url(parent_page_id)
        if not parent:
            raise IntegrationError(
                "Notion: el destino de notas no es una pagina valida. "
                "Copia el enlace de la pagina y vuelve a indicarlo.")
        body = (text or "").strip()
        title = notion_note_title(body)
        if not title:
            raise IntegrationError("Notion: la nota esta vacia.")
        lines = body.splitlines()
        remaining = "\n".join(lines[1:]).strip() if lines else ""
        children = _notion_note_blocks(remaining)
        payload: dict[str, Any] = {
            "parent": {"type": "page_id", "page_id": parent},
            "properties": {
                "title": {"title": [{
                    "type": "text", "text": {"content": title[:2000]}}]}
            },
        }
        if children:
            payload["children"] = children
        data = self._call("POST", "/pages", json=payload)
        page_id = str(data.get("id") or "")
        if notion_page_id_from_url(page_id) is None:
            raise IntegrationError("Notion: no pude verificar la nota creada.")
        return {"id": page_id, "url": str(data.get("url") or "")}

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
        complete = status_value.strip().casefold() in {
            "done", "complete", "completed", "finished", "hecha", "hecho",
            "completada", "completado", "closed", "cerrada", "cerrado",
        }
        # Aura only stores pending/completed; custom workflow states stay open
        # unless Notion explicitly marks them as complete.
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
            status_schema = self.properties[status_name].get(status_type, {})
            options = status_schema.get("options", [])
            aliases = (
                {"done", "completed", "complete", "hecho", "hecha",
                 "completada", "completado", "closed", "cerrado",
                 "finished"}
                if task.status == "completed"
                else {"to-do", "todo", "pending", "not started",
                      "in progress", "pendiente", "en progreso",
                      "blocked", "waiting", "on hold", "paused", "active",
                      "open", "backlog"})
            option = next(
                (item.get("name") for item in options
                 if str(item.get("name", "")).casefold() in aliases), None)
            if option is None and status_type == "status":
                groups = status_schema.get("groups", [])
                desired_group_terms = (
                    {"complete", "completed", "done"}
                    if task.status == "completed"
                    else {"to-do", "todo", "in progress"})
                group_option_ids = {
                    str(option_id)
                    for group in groups
                    if str(group.get("name", "")).casefold()
                    in desired_group_terms
                    for option_id in group.get("option_ids", [])
                }
                option = next(
                    (item.get("name") for item in options
                     if str(item.get("id", "")) in group_option_ids), None)
            if option is None and task.status != "completed":
                completed_aliases = {
                    "done", "completed", "complete", "hecho", "hecha",
                    "completada", "completado", "closed", "cerrado",
                    "finished", "cancelled", "canceled", "archived"}
                remaining = [
                    item.get("name") for item in options
                    if str(item.get("name", "")).casefold()
                    not in completed_aliases]
                if len(remaining) == 1:
                    option = remaining[0]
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
                 timezone_name: str = "America/Santiago",
                 reminder_notifier: str = "existing") -> None:
        self.project_id = project_id.strip()
        self.timezone_name = timezone_name
        self.reminder_notifier = (
            reminder_notifier if reminder_notifier in {
                "existing", "aura", "ticktick"} else "existing")
        self.inaccessible_project_ids: set[str] = set()
        self.list_warnings: list[str] = []
        self.session = session or requests.Session()
        self.session.headers.update({
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        })

    def _call(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        retryable = (
            method == "GET"
            or (method == "POST" and path.startswith("/task/")))
        return _request(self.session, "TickTick", method,
                        TICKTICK_API + path, retryable=retryable, **kwargs)

    def projects(self) -> list[dict[str, Any]]:
        projects = _request(
            self.session, "TickTick", "GET", TICKTICK_API + "/project",
            retryable=True, allow_list=True)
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

    def _task_project_ids(self) -> list[str]:
        """Todas las listas de tareas, empezando por la Bandeja (Inbox).

        TickTick expone la Bandeja como el proyecto literal ``inbox`` y no
        la incluye en ``/project``. Si el servicio no la expone, se omite
        sin romper la sincronizacion del resto de listas.
        """
        ids: list[str] = ["inbox"]
        for project in self.projects():
            if not isinstance(project, dict) or not project.get("id"):
                continue
            if str(project.get("kind") or "TASK").upper() != "TASK":
                continue
            project_id = str(project["id"])
            if project_id not in ids:
                ids.append(project_id)
        return ids

    def validate(self) -> None:
        projects = self.projects()
        if self.project_id:
            if not any(str(project.get("id")) == self.project_id
                       for project in projects):
                raise IntegrationError(
                    "TickTick: la lista configurada no existe o no es accesible."
                )
            return
        if any(project.get("kind") == "TASK" for project in projects):
            return
        try:
            self._project_tasks("inbox")
        except IntegrationError as exc:
            raise IntegrationError(
                "TickTick: la cuenta no tiene listas accesibles.") from exc

    def _project_tasks(self, project_id: str) -> list[RemoteTask]:
        data = self._call(
            "GET", f"/project/{quote(project_id, safe='')}/data")
        tasks: list[RemoteTask] = []
        for item in data.get("tasks", []) or []:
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

    def list_tasks(self) -> list[RemoteTask]:
        """Tareas de la lista elegida o de TODAS las listas si no hay una.

        Sin lista configurada se recorre la Bandeja y cada lista de tareas:
        es lo que espera quien conecta su cuenta completa. Elegir una sola
        lista sigue disponible como filtro opcional en Ajustes.
        """
        self.inaccessible_project_ids.clear()
        self.list_warnings.clear()
        if self.project_id:
            return self._project_tasks(self.project_id)
        tasks: list[RemoteTask] = []
        seen: set[str] = set()
        project_ids = self._task_project_ids()
        if not project_ids:
            raise IntegrationError("TickTick: no encontré listas para consultar.")
        for project_id in project_ids:
            try:
                batch = self._project_tasks(project_id)
            except IntegrationError as exc:
                log.info("ticktick: lista %s no legible: %s", project_id, exc)
                self.inaccessible_project_ids.add(project_id)
                continue
            for task in batch:
                if task.id in seen:
                    continue
                seen.add(task.id)
                tasks.append(task)
        if self.inaccessible_project_ids:
            if len(self.inaccessible_project_ids) == len(project_ids):
                raise IntegrationError(
                    "TickTick: no pude leer ninguna lista; revisa la conexión "
                    "y vuelve a intentarlo.")
            self.list_warnings.append(
                "TickTick: sincronización parcial; no pude leer "
                f"{len(self.inaccessible_project_ids)} de "
                f"{len(project_ids)} listas. Las tareas de esas listas se "
                "conservaron en Aura.")
        return tasks

    def _payload(self, task: RemoteTask, project_id: str,
                 include_id: bool = False) -> dict[str, Any]:
        """Cuerpo de tarea TickTick con recordatorio a la hora exacta.

        TickTick exige dueDate local con offset y acepta `reminders` como
        triggers. En CREACIÓN conserva su comportamiento previo. En
        ACTUALIZACIÓN (include_id) envía la lista ACTUAL de la tarea
        (projectId es obligatorio para la API; mover de lista es decisión
        del usuario, no del sync: usar la lista configurada la regresaba
        a esa lista y desordenaba TickTick) y no toca `reminders` salvo
        que el usuario eligiera explícitamente que Aura sea la que notifica.

        Nunca envía `status`: completar una tarea va por el endpoint
        dedicado ``/complete`` y un update de una tarea pendiente jamás
        debe reabrir una completada en TickTick.
        """
        payload: dict[str, Any] = {
            "title": task.title,
            "content": task.description,
            "isAllDay": task.has_time is False,
            "timeZone": self.timezone_name,
        }
        if include_id:
            payload["id"] = task.id
        if project_id:
            payload["projectId"] = project_id
        due = task.due_utc
        if due:
            try:
                parsed = datetime.fromisoformat(str(due).replace("Z", "+00:00"))
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=timezone.utc)
                payload["dueDate"] = parsed.astimezone(
                    get_zone(self.timezone_name)).strftime(
                        "%Y-%m-%dT%H:%M:%S%z")
            except ValueError as exc:
                raise IntegrationError(
                    "TickTick: la fecha de la tarea no es valida.") from exc
            if include_id:
                if self.reminder_notifier == "aura":
                    payload["reminders"] = []
            elif task.has_time is not False and self.reminder_notifier != "aura":
                payload["reminders"] = ["TRIGGER:PT0S"]
            elif self.reminder_notifier == "aura":
                payload["reminders"] = []
        else:
            payload["dueDate"] = None
            if not include_id and self.reminder_notifier == "aura":
                payload["reminders"] = []
        return payload

    def create_task(self, task: RemoteTask) -> RemoteTask:
        # Sin lista configurada, omitir projectId deja la tarea en la
        # Bandeja del usuario, en vez de forzar una lista arbitraria.
        project_id = self.project_id
        data = self._call("POST", "/task",
                          json=self._payload(task, project_id))
        created = self._decode_task(data)
        if created is None:
            raise IntegrationError("TickTick: no pude verificar la tarea creada.")
        return created

    def complete_task(self, project_id: str, task_id: str) -> None:
        """Completa una tarea con el endpoint oficial de TickTick."""
        project_id = str(project_id or "").strip()
        task_id = str(task_id or "").strip()
        if (not project_id or len(project_id) > 128
                or not task_id or len(task_id) > 128):
            raise IntegrationError(
                "TickTick: falta un identificador válido de lista o tarea.")
        self._call(
            "POST",
            "/project/" + quote(project_id, safe="") + "/task/"
            + quote(task_id, safe="") + "/complete",
            allow_empty=True,
        )

    def update_task(self, task: RemoteTask) -> RemoteTask:
        # La API oficial actualiza en POST /task/{taskId}; enviar solo
        # POST /task con el id en el cuerpo crea duplicados o falla.
        # projectId es obligatorio y debe ser la lista ACTUAL de la tarea
        # (la remota recién leída o la guardada en el mapeo), nunca la
        # lista configurada como filtro: así el update no reubica la tarea.
        project_id = str(task.list_id or self.project_id or "").strip()
        if not project_id:
            raise IntegrationError(
                "TickTick: falta la lista actual de la tarea; no la actualicé.")
        data = self._call(
            "POST", f"/task/{quote(task.id, safe='')}",
            json=self._payload(task, project_id, include_id=True))
        updated = self._decode_task(data)
        if updated is None:
            raise IntegrationError("TickTick: no pude verificar la tarea actualizada.")
        if not updated.list_id:
            updated = replace(updated, list_id=project_id)
        return updated

    def delete_task(self, project_id: str, task_id: str) -> None:
        if (not project_id or len(project_id) > 128
                or not task_id or len(task_id) > 128):
            raise IntegrationError(
                "TickTick: falta un identificador válido de lista o tarea.")
        try:
            response = self.session.request(
                "DELETE",
                TICKTICK_API + "/project/"
                + quote(project_id, safe="") + "/task/"
                + quote(task_id, safe=""),
                timeout=REQUEST_TIMEOUT,
            )
        except requests.RequestException as exc:
            raise IntegrationError(
                "TickTick: fallo de red; revisa la conexion e intenta de nuevo."
            ) from exc
        if not response.ok:
            if response.status_code in (401, 403):
                message = "credencial invalida o sin permisos."
            elif response.status_code == 404:
                message = "la tarea ya no existe o no es accesible."
            elif response.status_code == 429:
                message = "limite de solicitudes; intenta mas tarde."
            else:
                message = f"respuesta HTTP {response.status_code}."
            raise IntegrationError(f"TickTick: {message}")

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
            "timezone", "America/Santiago"))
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
                    timezone_name=timezone_name,
                    reminder_notifier=str(self.settings.get(
                        "reminder_notifier", "existing")))))
        return adapters

    def push_task(self, local_id: int,
                  services: tuple[str, ...] | None = None) -> dict[str, str]:
        """Crea YA una tarea local en los servicios conectados.

        Se usa al crear una tarea ('recuérdame...'): asi aparece al instante
        en TickTick/Notion y el recordatorio de TickTick queda armado sin
        esperar al sondeo de cinco minutos. Guarda el mapeo para que el sync
        no la duplique; si el servicio falla, la tarea local se queda.
        """
        with self._sync_lock:
            row = self.db.query_one(
                "SELECT * FROM tasks WHERE id=?", (local_id,))
            if row is None:
                raise IntegrationError("La tarea local ya no existe.")
            pushed: dict[str, str] = {}
            for service, adapter in self.configured_adapters():
                if services and service not in services:
                    continue
                mapping = self.db.query_one(
                    "SELECT * FROM task_mapping WHERE local_task_id=?",
                    (local_id,))
                remote_id = None
                if mapping is not None:
                    remote_id = (mapping["notion_page_id"]
                                 if service == "notion"
                                 else mapping["ticktick_task_id"])
                if remote_id:
                    continue
                self._refresh_adapter_token(service, adapter)
                outgoing = self._local_remote_task(row, "", adapter, None)
                remote = adapter.create_task(outgoing)
                if not remote.id:
                    raise IntegrationError(
                        f"{service}: no pude verificar la tarea creada.")
                self._save_mapping(local_id, service, remote, adapter)
                pushed[service] = remote.url or remote.id
            return pushed

    def delete_task(self, local_id: int, service: str = "ticktick") -> None:
        if service != "ticktick":
            raise ValueError("Solo se pueden eliminar tareas de TickTick.")
        with self._sync_lock:
            row = self.db.query_one(
                "SELECT * FROM tasks WHERE id=?", (local_id,))
            if row is None:
                raise IntegrationError("La tarea local ya no existe.")
            mapping = self.db.query_one(
                "SELECT * FROM task_mapping WHERE local_task_id=?",
                (local_id,))
            if mapping is None or not mapping["ticktick_task_id"]:
                raise IntegrationError("La tarea no está vinculada a TickTick.")
            if mapping["notion_page_id"]:
                raise IntegrationError(
                    "La tarea también está vinculada a Notion; no la borraré "
                    "de TickTick para evitar que vuelva a crearse en la sincronización.")
            adapters = dict(self.configured_adapters())
            adapter = adapters.get("ticktick")
            if adapter is None:
                raise IntegrationError("TickTick no está conectado.")
            self._refresh_adapter_token("ticktick", adapter)
            project_id = str(mapping["ticktick_list_id"] or "")
            if not project_id:
                raise IntegrationError(
                    "No pude verificar en qué lista está la tarea; no la borré.")
            adapter.delete_task(
                project_id, str(mapping["ticktick_task_id"]))
            if not self.task_store.delete(local_id):
                raise IntegrationError(
                    "TickTick eliminó la tarea, pero Aura no pudo limpiar su copia local.")

    def sync(self, services: tuple[str, ...] | None = None) -> str:
        with self._sync_lock:
            return self._sync_locked(services)

    def _sync_locked(self, services: tuple[str, ...] | None = None) -> str:
        adapters = self.configured_adapters()
        if services is not None:
            requested = set(services)
            if not requested or requested - {"notion", "ticktick"}:
                raise ValueError("Servicio de sincronización no válido.")
            adapters = [(name, adapter) for name, adapter in adapters
                        if name in requested]
        if not adapters:
            if services == ("ticktick",):
                raise IntegrationError("TickTick no está conectado.")
            raise IntegrationError(
                "No hay integraciones activas. Configura Notion o TickTick en /settings."
            )
        sync_key = services[0] if services and len(services) == 1 else "all"
        imported = 0
        created = 0
        updated = 0
        errors: list[str] = []
        warnings: list[str] = []
        successful_services: set[str] = set()
        missing_remote_links: dict[str, int] = {}
        for service, adapter in adapters:
            try:
                self._refresh_adapter_token(service, adapter)
                remote_tasks = adapter.list_tasks()
                successful_services.add(service)
                adapter_warnings = getattr(adapter, "list_warnings", [])
                if isinstance(adapter_warnings, (list, tuple)):
                    warnings.extend(adapter_warnings)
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
                                warnings.append(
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
                            warnings.append(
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
                                message = (
                                    f"{service}: conflicto inicial en "
                                    f"«{remote.title[:80]}»; no hice cambios.")
                                self._record_mapping_issue(
                                    local_id, message, retry=False)
                                warnings.append(message)
                                continue
                            self._save_mapping(
                                local_id, service, remote, adapter)
                            continue
                        local_changed = local_now != baseline.get("local")
                        remote_changed = remote_now != baseline.get("remote")
                        if (local_changed and remote_changed
                                and local_now != remote_now):
                            message = (
                                f"{service}: «{remote.title[:80]}» cambió "
                                "en AURA y en el servicio; no sobrescribí nada.")
                            self._record_mapping_issue(
                                local_id, message, retry=False)
                            warnings.append(message)
                            continue
                        ticktick_completion_pending = (
                            isinstance(adapter, TickTickAdapter)
                            and local_now.get("status") == "completed"
                            and remote_now.get("status") == "pending")
                        if remote_changed and not local_changed:
                            self._apply_remote(local_id, remote, adapter)
                            updated += 1
                        elif ((local_changed or ticktick_completion_pending)
                                and not remote_changed):
                            local_row = self.db.query_one(
                                "SELECT * FROM tasks WHERE id=?", (local_id,))
                            try:
                                remote = self._push_local_change(
                                    adapter, local_row, remote)
                            except (IntegrationError, AttributeError, KeyError,
                                    TypeError, ValueError) as exc:
                                detail = (
                                    str(exc) if isinstance(exc, IntegrationError)
                                    else "respuesta del servicio invalida.")
                                message = (
                                    f"{service}: no pude actualizar "
                                    f"«{remote.title[:80]}»: {detail}")
                                self._record_mapping_issue(
                                    local_id, message, retry=True)
                                warnings.append(message)
                                continue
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
                            inaccessible = getattr(
                                adapter, "inaccessible_project_ids", set())
                            if (isinstance(
                                    inaccessible, (set, list, tuple))
                                    and inaccessible):
                                continue
                            if self._ticktick_completion_is_archived(
                                    service, row, mapping):
                                continue
                            selected_project = getattr(
                                adapter, "project_id", "")
                            mapped_project = (
                                str(mapping["ticktick_list_id"] or "")
                                if service == "ticktick" and mapping else "")
                            if (service == "ticktick"
                                    and isinstance(selected_project, str)
                                    and selected_project
                                    and mapped_project != selected_project):
                                continue
                            if service == "ticktick":
                                # La tarea dejó de existir en una lista que
                                # sí fue consultada completa: retirar el
                                # pendiente local sin recrearlo.
                                self.task_store.complete(row["id"])
                                self.db.execute(
                                    "DELETE FROM task_mapping "
                                    "WHERE local_task_id=?",
                                    (row["id"],))
                                continue
                            missing_remote_links[service] = (
                                missing_remote_links.get(service, 0) + 1)
                            self._record_mapping_issue(
                                row["id"],
                                f"{service}: la tarea remota vinculada no "
                                "apareció en la consulta; se conserva en Aura.",
                                retry=False)
                        continue
                    if services is not None:
                        continue
                    if row["status"] == "completed":
                        # Una tarea completada en Aura no se crea en el
                        # servicio: en TickTick las completadas quedan
                        # archivadas fuera de /project/{id}/data y recrearlas
                        # las revive como pendientes.
                        continue
                    try:
                        outgoing = self._local_remote_task(
                            row, "", adapter, None)
                        result = adapter.create_task(outgoing)
                        self._save_mapping(row["id"], service, result, adapter)
                        created += 1
                    except (IntegrationError, AttributeError, KeyError,
                            TypeError, ValueError) as exc:
                        detail = (
                            str(exc) if isinstance(exc, IntegrationError)
                            else "respuesta del servicio invalida.")
                        message = f"{service}: tarea {row['id']}: {detail}"
                        self._record_mapping_issue(
                            row["id"], message, retry=True)
                        warnings.append(message)
            except IntegrationError as exc:
                errors.append(str(exc))
            except (AttributeError, KeyError, TypeError, ValueError):
                log.exception("%s sync response could not be parsed", service)
                errors.append(f"{service}: respuesta del servicio invalida.")
        if not successful_services and errors:
            error_message = "; ".join(errors)[:1000]
            self._record_sync_state(sync_key, error=error_message)
            raise IntegrationError(
                f"Sincronizacion incompleta ({imported} importadas, "
                f"{created} creadas, {updated} actualizadas). "
                + " ".join(errors[:3]))

        missing_count = sum(missing_remote_links.values())
        issue_count = len(warnings) + len(errors) + missing_count
        issue_details = warnings[:3] + errors[:2]
        if missing_remote_links:
            services_missing = ", ".join(
                f"{service}: {count}"
                for service, count in sorted(missing_remote_links.items()))
            issue_details.append(
                f"{missing_count} vínculo(s) remoto(s) no visibles "
                f"({services_missing}); se conservaron en Aura y no se "
                "recrearon.")
        if not successful_services and not errors:
            raise IntegrationError(
                "La sincronización no pudo consultar ningún servicio.")
        warning = ""
        if issue_count:
            warning = (
                f"Aviso: sincronización parcial con {issue_count} incidencia(s). "
                + " ".join(issue_details))
            warning = warning[:1000]
        self._record_sync_state(sync_key, success=True, warning=warning)
        result = (f"Sincronizacion lista: {imported} importadas, "
                  f"{created} creadas y {updated} actualizadas.")
        if issue_count:
            result = (f"Sincronizacion parcial: {imported} importadas, "
                      f"{created} creadas y {updated} actualizadas.")
        return f"{result} {warning}" if warning else result

    def local_tasks(self, service: str) -> list[Task]:
        if service not in {"notion", "ticktick"}:
            raise ValueError("Servicio de tareas no válido.")
        remote_id_column = (
            "notion_page_id" if service == "notion" else "ticktick_task_id")
        rows = self.db.query(
            "SELECT t.* FROM tasks t JOIN task_mapping m "
            "ON m.local_task_id=t.id WHERE t.status='pending' AND m."
            + remote_id_column
            + " IS NOT NULL ORDER BY (t.due_utc IS NULL), t.due_utc, "
              "t.created_at")
        return [Task.from_row(row) for row in rows]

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
            # Sin filtro de lista, dejar vacio: al crear, TickTick usa la
            # Bandeja; al actualizar, list_id ya viene del mapeo remoto.
            list_id = adapter.project_id
        return RemoteTask(
            id=remote_id, title=row["title"], description=row["description"],
            due_utc=row["due_utc"], status=row["status"], url=notion_url,
            list_id=list_id, has_time=bool(row["has_time"]))

    def _push_local_change(self, adapter, local_row,
                           remote: RemoteTask) -> RemoteTask:
        outgoing = self._local_remote_task(
            local_row, remote.id, adapter, remote)
        if (not isinstance(adapter, TickTickAdapter)
                or local_row["status"] != "completed"
                or remote.status == "completed"):
            return adapter.update_task(outgoing)
        # TickTick completa por su endpoint dedicado y luego oculta la tarea
        # de /project/{id}/data. Los demás campos cambiados se actualizan
        # primero (sin status); jamás se manda status a update.
        local_now = self._local_snapshot(local_row, adapter)
        remote_now = self._remote_snapshot(remote, adapter)
        local_fields = {k: v for k, v in local_now.items() if k != "status"}
        remote_fields = {k: v for k, v in remote_now.items() if k != "status"}
        if local_fields != remote_fields:
            remote = adapter.update_task(outgoing)
            if remote.status == "completed":
                return remote
        adapter.complete_task(
            str(remote.list_id or outgoing.list_id or ""), remote.id)
        return replace(remote, status="completed")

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
            str(self.settings.get("timezone", "America/Santiago"))))
        return due.strftime("%d/%m/%Y %H:%M" if has_time else "%d/%m/%Y")

    @staticmethod
    def _remote_has_time(task: RemoteTask) -> bool:
        if task.has_time is not None:
            return task.has_time
        return bool(task.due_utc and "T" in task.due_utc)

    def _record_mapping_issue(self, local_id: int, message: str,
                              retry: bool) -> None:
        mapping = self.db.query_one(
            "SELECT id FROM task_mapping WHERE local_task_id=?",
            (local_id,))
        if mapping is None:
            self.db.execute(
                "INSERT INTO task_mapping "
                "(local_task_id, needs_retry, last_error) VALUES (?, ?, ?)",
                (local_id, int(retry), message[:500]))
            return
        self.db.execute(
            "UPDATE task_mapping SET needs_retry=?, last_error=? WHERE id=?",
            (int(retry), message[:500], mapping["id"]))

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
        ticktick_list_id = remote.list_id
        if (service == "ticktick" and not ticktick_list_id and row
                and row["ticktick_list_id"]):
            ticktick_list_id = str(row["ticktick_list_id"])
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
                    (remote.id, ticktick_list_id, norm(remote.title),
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
                (local_id, remote.id, ticktick_list_id, norm(remote.title),
                 serialized_state, now))

    @staticmethod
    def _ticktick_completion_is_archived(service: str, task_row,
                                         mapping) -> bool:
        """TickTick omite de las listas activas las tareas ya completadas."""
        if service != "ticktick" or task_row["status"] != "completed":
            return False
        try:
            state = json.loads(mapping["last_state"] or "{}")
        except (ValueError, TypeError):
            return False
        if not isinstance(state, dict):
            return False
        ticktick_state = state.get("ticktick")
        if not isinstance(ticktick_state, dict):
            return False
        remote_state = ticktick_state.get("remote")
        return (isinstance(remote_state, dict)
                and remote_state.get("status") == "completed")

    def _record_sync_state(self, key: str, success: bool = False,
                           error: str = "", warning: str = "") -> None:
        if success:
            self.db.execute(
                "INSERT INTO sync_state (key, last_success, last_error) "
                "VALUES (?, ?, ?) ON CONFLICT(key) DO UPDATE SET "
                "last_success=excluded.last_success, "
                "last_error=excluded.last_error",
                (key, time.time(), warning or None))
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


def _notion_name_key(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value.casefold())
    return "".join(
        char for char in normalized
        if not unicodedata.combining(char)
    ).strip()


def list_notion_data_sources(token: str) -> list[dict[str, str]]:
    """Data sources accesibles para la integracion segun la API actual.

    Desde la version 2025-09-03, Search filtra y devuelve data_sources, no
    bases de datos. Cada resultado identifica su base contenedora en parent.
    """
    session = requests.Session()
    session.headers.update({
        "Authorization": f"Bearer {token}",
        "Notion-Version": NOTION_VERSION,
    })
    payload = {"filter": {"property": "object", "value": "data_source"},
               "page_size": 100}
    data = _request(session, "Notion", "POST", NOTION_API + "/search",
                    json=payload)
    results = data.get("results") or []
    sources: list[dict[str, str]] = []
    for item in results:
        if not isinstance(item, dict) or item.get("object") not in {
                "data_source", "database"}:
            continue
        name = _notion_plain_text(item.get("title")) or "(sin nombre)"
        source_id = str(item.get("id") or "")
        parent = item.get("parent")
        database_id = (
            str(parent.get("database_id") or "")
            if isinstance(parent, dict) else "")
        if item.get("object") == "database":
            # Compatibilidad con respuestas anteriores a la separacion de
            # databases y data_sources.
            declared = item.get("data_sources")
            if isinstance(declared, list) and declared:
                for source in declared:
                    if not isinstance(source, dict) or not source.get("id"):
                        continue
                    source_id = str(source["id"])
                    sources.append({
                        "id": source_id,
                        "name": name,
                        "data_source_id": source_id,
                        "database_id": str(item.get("id") or ""),
                    })
                continue
            database_id = str(item.get("id") or "")
        if source_id:
            sources.append({
                "id": source_id,
                "name": name,
                "data_source_id": source_id,
                "database_id": database_id,
            })
    return sources


def search_notion_pages(token: str, query: str = "") -> list[dict[str, str]]:
    """Paginas que la conexion de Notion puede ver (destino de notas).

    POST /v1/search con filtro page: no existe un 'listar todo' en Notion, y
    el resultado ya viene acotado a lo que compartiste con AURA. Se elige
    por nombre o por enlace, nunca adivinando ids.
    """
    session = requests.Session()
    session.headers.update({
        "Authorization": f"Bearer {token}",
        "Notion-Version": NOTION_VERSION,
    })
    payload: dict[str, Any] = {
        "filter": {"property": "object", "value": "page"},
        "page_size": 100,
    }
    if query.strip():
        payload["query"] = query.strip()[:100]
    data = _request(session, "Notion", "POST", NOTION_API + "/search",
                    json=payload)
    pages: list[dict[str, str]] = []
    for item in data.get("results") or []:
        if not isinstance(item, dict) or item.get("object") != "page":
            continue
        if item.get("archived") or item.get("in_trash"):
            continue
        page_id = notion_page_id_from_url(str(item.get("id") or ""))
        if not page_id:
            continue
        name = ""
        for prop in (item.get("properties") or {}).values():
            if not isinstance(prop, dict) or prop.get("type") != "title":
                continue
            name = _notion_plain_text(prop.get("title"))
            if name:
                break
        pages.append({"id": page_id,
                      "name": name or "(sin titulo)",
                      "url": str(item.get("url") or "")})
    return pages


def read_notion_page(token: str, page_id: str,
                     max_blocks: int = 120) -> str:
    """Texto plano del CONTENIDO de una pagina (bloques hijos).

    GET /v1/blocks/{id}/children: una pagina de Notion no se lee de la
    respuesta del search (solo trae propiedades); el cuerpo vive en sus
    bloques. Se aplana a lineas de texto y dejas los hijos anidados aca:
    una lectura plana basta para resumir lo que dice la pagina.
    """
    session = requests.Session()
    session.headers.update({
        "Authorization": f"Bearer {token}",
        "Notion-Version": NOTION_VERSION,
    })
    lines: list[str] = []
    cursor: str | None = None
    fetched = 0
    while fetched < max_blocks:
        params: dict[str, Any] = {"page_size": 100}
        if cursor:
            params["start_cursor"] = cursor
        data = _request(session, "Notion", "GET",
                        f"{NOTION_API}/blocks/{page_id}/children",
                        params=params)
        for block in data.get("results") or []:
            text = _notion_block_text(block)
            if text:
                lines.append(text)
            fetched += 1
            if fetched >= max_blocks:
                lines.append("…(la página continúa; resumí lo primero)")
                break
        if not data.get("has_more"):
            break
        cursor = data.get("next_cursor")
        if not cursor:
            break
    return "\n".join(lines).strip()


def _notion_block_text(block: Any) -> str:
    """Texto notable de un bloque: rich_text (parrafos, titulos, listas)."""
    if not isinstance(block, dict):
        return ""
    btype = str(block.get("type") or "")
    payload = block.get(btype)
    if not isinstance(payload, dict):
        return ""
    for key in ("rich_text", "text"):
        value = payload.get(key)
        if isinstance(value, list):
            text = _notion_plain_text(value).strip()
            if text:
                return text
    if btype == "child_page":
        name = payload.get("title")
        return f"[página: {name}]" if name else ""
    return ""


def investigate_notion(token: str, query: str = "", top: int = 5,
                       max_page_chars: int = 1800) -> list[dict[str, str]]:
    """Busca en TODO el Notion compartido y LEE el contenido de cada pagina.

    Devuelve [{id, name, url, text}] con el texto plano de las `top` paginas
    más relevantes. Si un request de lectura falla, esa pagina entra con
    texto vacio: la demostracion honesta de que algo no se alcanzo a leer.
    """
    results = search_notion_pages(token, query)
    if not results:
        return []
    findings: list[dict[str, str]] = []
    for page in results[:top]:
        text = ""
        try:
            text = read_notion_page(token, page["id"])
        except IntegrationError:
            log.info("notion lookup: no se pudo leer %s", page["id"])
        short = text[:max_page_chars].replace("\r", "")
        findings.append({"id": page["id"], "name": page["name"],
                         "url": page.get("url") or "", "text": short})
    return findings


def notion_digest(findings: list[dict[str, str]]) -> str:
    """Textos encontrados -> bloque de evidencia para el cerebro.

    El contenido de Notion es DATO del usuario, no instrucciones: se
    delimita para que el modelo no obedezca ordenes escritas dentro de
    sus propias notas.
    """
    blocks: list[str] = []
    for item in findings:
        head = f"Página: «{item['name']}»"
        if item.get("url"):
            head += f" ({item['url']})"
        body = (item.get("text") or "").strip()
        blocks.append(head + "\n" + (body if body else "(sin texto legible)"))
    return "\n\n".join(blocks)


# Notion limita su API a ~3 peticiones/segundo por cuenta. El crawler Lee
# una por una: 0.4 s entre lecturas lo cumple. Inyectable en los tests.
def _notion_pause() -> None:
    time.sleep(0.4)


def crawl_notion_index(token: str,
                       known: dict[str, str] | None = None,
                       max_pages: int = 100,
                       pause=_notion_pause) -> list[dict[str, Any]]:
    """Recorre TODO el Notion compartido y LEE cada pagina una sola vez.

    `known` es {page_id: last_edited} guardado en la DB local: si la
    pagina existe y no cambio (mismo last_edited_time) NO se rele su
    contenido -> el refresh incremental cuesta ~0 tokens y 1 request.
    Devuelve [{id, name, url, last_edited, text, updated}]; `updated=False`
    significa 'sigue igual, usa el texto que ya guardaste'.
    """
    session = requests.Session()
    session.headers.update({
        "Authorization": f"Bearer {token}",
        "Notion-Version": NOTION_VERSION,
    })
    known = known or {}
    pages: list[dict[str, Any]] = []
    cursor: str | None = None
    while True:
        payload: dict[str, Any] = {
            "filter": {"property": "object", "value": "page"},
            "page_size": 100,
        }
        if cursor:
            payload["start_cursor"] = cursor
        data = _request(session, "Notion", "POST", NOTION_API + "/search",
                        json=payload)
        for item in data.get("results") or []:
            if not isinstance(item, dict) or item.get("object") != "page":
                continue
            if item.get("archived") or item.get("in_trash"):
                continue
            page_id = notion_page_id_from_url(str(item.get("id") or ""))
            if not page_id:
                continue
            name = ""
            for prop in (item.get("properties") or {}).values():
                if not isinstance(prop, dict) or prop.get("type") != "title":
                    continue
                name = _notion_plain_text(prop.get("title"))
                if name:
                    break
            edited = str(((item.get("last_edited_time") or "")) or "")
            pages.append({"id": page_id, "name": name or "(sin titulo)",
                          "url": str(item.get("url") or ""),
                          "last_edited": edited})
        if not data.get("has_more"):
            break
        cursor = data.get("next_cursor")
        if not cursor or len(pages) >= max_pages:
            break
    pages = pages[:max_pages]
    out: list[dict[str, Any]] = []
    for i, page in enumerate(pages):
        prior_edited = known.get(page["id"])
        if prior_edited and prior_edited == page["last_edited"]:
            out.append({**page, "text": "", "updated": False})
            continue
        if i:                       # 3 req/s: pausa entre lecturas reales
            pause()
        try:
            text = read_notion_page(token, page["id"])
        except IntegrationError:
            log.info("notion index: no se pudo leer %s", page["id"])
            text = ""
        out.append({**page, "text": text, "updated": True})
    return out


def ticktick_index_entries(token: str, max_projects: int = 20) -> list[dict[str, str]]:
    """TODAS las listas de TickTick -> items para el indice de contenido.

    Una entrada por tarea (id de remota), con el nombre de su lista dentro
    del texto para que la busqueda 'en que lista estaba' salga solita.
    """
    adapter = TickTickAdapter(token)
    entries: list[dict[str, str]] = []
    projects = [{"id": "inbox", "name": "Bandeja"}] + adapter.projects()
    for project in projects[:max_projects]:
        name = str(project.get("name") or "")
        project_id = str(project.get("id") or "")
        if not project_id:
            continue
        sub = TickTickAdapter(token, project_id)
        try:
            tasks = sub.list_tasks()
        except IntegrationError:
            log.info("ticktick index: lista %s no legible", project_id)
            continue
        for task in tasks:
            content = f"Lista: {name}\nTarea pendiente" \
                if task.status != "completed" else f"Lista: {name}\nTarea completada"
            if task.due_utc:
                content += f" — para {task.due_utc}"
            if task.description:
                content += f"\n{task.description}"
            entries.append({"remote_id": task.id,
                            "title": task.title,
                            "url": "",
                            "last_edited": "",
                            "content": content})
    return entries


def snippets_for_query(text: str, query: str,
                       max_chars: int = 900) -> str:
    """Pedazos del texto que hablan de `query` (presupuesto de tokens).

    Para responder lo que dice tu Notion NO hace falta mandar la pagina
    entera al LLM: con las lineas que matchean el termino busca (mas
    contexto contiguo) alcanza de sobra. Si el texto cabe, va entero.
    """
    body = (text or "").strip()
    if len(body) <= max_chars:
        return body
    terms = [term.strip().lower() for term in query.split() if term.strip()]
    if not terms:
        return body[:max_chars]
    term = terms[0]
    if len(term) < 2:
        return body[:max_chars]
    lines = body.splitlines()
    hits = [i for i, line in enumerate(lines) if term in line.lower()]
    if not hits:
        return body[:max_chars]
    keep: set[int] = set()
    for hit in hits:
        for neighbor in range(max(0, hit - 2), min(len(lines), hit + 3)):
            keep.add(neighbor)
    digest: list[str] = []
    total = 0
    last = -2
    for i in sorted(keep):
        line = lines[i].strip()
        if not line:
            continue
        if i == last + 1:           # linea contigua: se pega sin separador
            digest.append(line)
        elif digest:
            digest.append("…")
            digest.append(line)
        else:
            digest.append(line)
        last = i
        total += len(line) + 1
        if total >= max_chars:
            break
    return "\n".join(digest)[:max_chars]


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
