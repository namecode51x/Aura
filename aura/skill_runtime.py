"""Servicios REALES de Aura que una skill puede usar (tareas y notas).

Por qué existe:
    Las skills de la Tanda 2 (actas y tareas desde notas) deben escribir en
    las integraciones que el usuario ya tiene conectadas (Notion y TickTick),
    no inventar un sistema aparte. Este modulo es el unico puente: reutiliza
    ``aura.tasks.TaskStore``, ``aura.integrations.IntegrationSync`` y
    ``aura.integrations.NotionAdapter`` tal como los usa la app.

Reglas:
    - Todo es perezoso: nada se importa ni se abre al arrancar la app.
    - Si un servicio no esta conectado se dice claro; nunca se finge.
    - Crear tareas usa el mapeo local de ``task_mapping`` de Aura, asi que no
      se duplican: ``push_task`` se salta lo que ya tiene id remoto.
    - Las notas largas van a Notion cuando esta conectado; la copia local en
      SQLite es solo respaldo (tabla ``content_index``), no la fuente.
"""

from __future__ import annotations

import hashlib
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Sequence

from aura import config

_lock = threading.RLock()
_cached: "Runtime | None" = None


@dataclass
class TaskPushReport:
    """Lo que de verdad pasó al crear tareas."""

    services: tuple[str, ...] = ()
    created: list[tuple[int, str]] = field(default_factory=list)
    duplicates: list[str] = field(default_factory=list)
    pushed: dict[int, dict[str, str]] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)

    @property
    def verified(self) -> bool:
        """Solo es verificable si no hubo errores al escribir."""
        return not self.errors


@dataclass
class NoteReport:
    """Resultado de guardar una nota larga."""

    local_saved: bool = False
    notion_id: str = ""
    notion_url: str = ""
    services: tuple[str, ...] = ()
    error: str = ""

    @property
    def verified(self) -> bool:
        return self.local_saved or bool(self.notion_id)


class Runtime:
    """Contenedor perezoso de los servicios reales de la app."""

    def __init__(self, *, db=None, settings=None, secrets=None,
                 task_store=None, sync=None,
                 note_category_classifier: Callable | None = None) -> None:
        # La app inyecta SUS servicios para no abrir conexiones ni settings
        # duplicados. Sin inyección (scripts/tests) se crean perezosos con la
        # misma configuración local de Aura.
        self._db = db
        self._settings = settings
        self._secrets = secrets
        self._task_store = task_store
        self._sync = sync
        self._note_category_classifier = note_category_classifier

    # -- perezosos ---------------------------------------------------------
    @property
    def db(self):
        if self._db is None:
            from aura import db as db_mod

            self._db = db_mod.Database(config.db_path())
        return self._db

    @property
    def settings(self):
        if self._settings is None:
            self._settings = config.Settings()
        return self._settings

    @property
    def secrets(self):
        if self._secrets is None:
            from aura import secrets as secrets_mod

            self._secrets = secrets_mod.SecretStore()
        return self._secrets

    @property
    def task_store(self):
        if self._task_store is None:
            from aura import tasks as tasks_mod

            self._task_store = tasks_mod.TaskStore(self.db)
        return self._task_store

    @property
    def sync(self):
        if self._sync is None:
            from aura import integrations as integrations_mod

            self._sync = integrations_mod.IntegrationSync(
                self.db, self.task_store, self.settings, self.secrets)
        return self._sync

    # -- consultas ---------------------------------------------------------
    def connected_services(self) -> tuple[str, ...]:
        try:
            return tuple(name for name, _adapter in self.sync.configured_adapters())
        except Exception:
            return ()

    # -- tareas ------------------------------------------------------------
    def create_tasks(self, titles: Sequence[str]) -> TaskPushReport:
        """Crea tareas locales y las empuja a Notion/TickTick conectados.

        ``IntegrationSync.push_task`` consulta ``task_mapping`` y se salta lo
        que ya esta creado, ademas de verificar el id remoto devuelto.
        """
        from aura import tasks as tasks_mod

        report = TaskPushReport(services=self.connected_services())
        for raw_title in titles:
            title = " ".join(str(raw_title).split()).strip()
            if not title:
                continue
            try:
                existing = self.task_store.similar(tasks_mod.norm(title))
            except Exception:
                existing = None
            if existing is not None:
                report.duplicates.append(title)
                continue
            try:
                task = self.task_store.create_raw(title)
            except Exception as exc:                     # pragma: no cover
                report.errors.append(f"no pude crear «{title}»: {exc}")
                continue
            report.created.append((task.id, title))
            if not report.services:
                continue
            try:
                pushed = self.sync.push_task(task.id)
            except Exception as exc:
                report.errors.append(f"{title}: {exc}")
                continue
            if pushed:
                report.pushed[task.id] = pushed
        return report

    # -- notas -------------------------------------------------------------
    def save_note(self, text: str, *, title: str = "") -> NoteReport:
        """Guarda una nota larga: Notion si esta conectado + copia local."""
        body = (text or "").strip()
        report = NoteReport(services=self.connected_services())
        if not body:
            report.error = "La nota esta vacia."
            return report
        heading = " ".join((title or body.splitlines()[0]).split())[:80]
        url = ""
        digest = hashlib.sha1(body.encode("utf-8")).hexdigest()[:16]
        try:
            self.db.content_index_upsert(
                "note", digest, heading, "", body[:8000],
                datetime.now(timezone.utc).isoformat(timespec="seconds"))
            report.local_saved = True
        except Exception as exc:                         # pragma: no cover
            report.error = f"No pude guardar la copia local: {exc}"

        if "notion" not in report.services:
            return report
        page_id = str((self.settings.get("integrations", {}) or {}).get(
            "notion_notes_page_id") or "")
        if not page_id:
            report.error = ("Notion esta conectado pero no tiene pagina de "
                            "notas configurada; la nota quedo solo local.")
            return report
        try:
            from aura import integrations as integrations_mod

            token = self.secrets.get_integration_secret("notion")
            if not token:
                raise RuntimeError("Notion no tiene un token disponible.")
            adapter = integrations_mod.NotionAdapter(token, "")
            database = adapter.find_notes_database(page_id)
            category = None
            if database.categories and self._note_category_classifier:
                category = self._note_category_classifier(
                    body, database.categories)
            created = adapter.create_database_note(
                database, body, category)
            report.notion_id = str(created.get("id") or "")
            report.notion_url = str(created.get("url") or "")
            if report.notion_id and report.local_saved:
                self.db.content_index_upsert(
                    "note", digest, heading, report.notion_url, body[:8000],
                    datetime.now(timezone.utc).isoformat(timespec="seconds"))
        except Exception as exc:
            report.error = f"No pude crear la nota en Notion: {exc}"
        return report


def get_runtime() -> Runtime:
    global _cached
    with _lock:
        if _cached is None:
            _cached = Runtime()
        return _cached


def set_runtime_for_tests(runtime: Any) -> None:
    """Inyecta un runtime falso desde los tests (o None para limpiar)."""
    global _cached
    with _lock:
        _cached = runtime


def runtime_from(context: Any) -> Any:
    """Runtime inyectado por la app o el de verdad (perezoso)."""
    injected = context.data.get("aura_runtime") if context is not None else None
    return injected if injected is not None else get_runtime()


Hook = Callable[[], Any]
