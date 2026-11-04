"""Herramientas NATIVAS de AURA expuestas a los agentes de OpenJarvis.

Esto es la union en la otra direccion: los agentes no solo traen sus 56 tools,
tambien pueden tocar lo que AURA ya sabe hacer en este PC (tareas, memoria,
lanzador de apps, voz y estado del equipo). Cada accion pasa por los permisos y
el allowlist de AURA; nada nuevo se abre por aqui.

Modo mayordomo: AURA puede hablar en estilo mayordomo formal cuando se activa.
"""

from __future__ import annotations

import logging
import platform
import shutil
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec

log = logging.getLogger("aura.jarvis.tools")

# ---------------------------------------------------------------------------
# Mayordomo style speech helper
# ---------------------------------------------------------------------------

DEFAULT_MAYORDOMO_PHRASES = [
    "Si, senor",
    "De inmediato, senor",
    "Como usted prefiera, senor",
    "La tarea esta hecha, senor",
    "Un momento mientras lo arreglo, senor",
    "Desea algo mas, senor?",
    "Como usted mande, senor",
]

# ---------------------------------------------------------------------------
# AuraHooks
# ---------------------------------------------------------------------------

@dataclass
class AuraHooks:
    """Puente minimo hacia las capacidades locales de AURA.

    Todas las funciones son opcionales: si AURA no las inyecta, el tool
    responde honesto en vez de inventar.
    """

    list_tasks: Optional[Callable[[], List[Dict[str, Any]]]] = None
    add_task: Optional[Callable[[str, str], Dict[str, Any]]] = None
    complete_task: Optional[Callable[[str], Dict[str, Any]]] = None
    remember: Optional[Callable[[str], Dict[str, Any]]] = None
    search_memory: Optional[Callable[[str], List[str]]] = None
    launch_app: Optional[Callable[[str], str]] = None
    speak: Optional[Callable[[str], str]] = None

    def missing(self, name: str) -> ToolResult:
        return ToolResult(
            tool_name=name,
            content=(
                "Esa capacidad de AURA no esta disponible en este contexto "
                "(sin ventana activa). Hazlo desde el chat de AURA."
            ),
            success=False,
        )


_hooks = AuraHooks()


def set_hooks(hooks: Optional[AuraHooks]) -> None:
    """El puente instala aqui las funciones reales de la app."""
    global _hooks
    _hooks = hooks or AuraHooks()


def get_hooks() -> AuraHooks:
    return _hooks


# ---------------------------------------------------------------------------
# Default mayordomo speaker (if user doesn't override)
# ---------------------------------------------------------------------------

def _default_mayordomo_speak(text: str) -> str:
    """Speak text in a formal mayordomo style, prepending a polite phrase."""
    phrase = DEFAULT_MAYORDOMO_PHRASES[hash(text) % len(DEFAULT_MAYORDOMO_PHRASES)]
    return f"{phrase}. {text}"


# ---------------------------------------------------------------------------
# Tareas locales
# ---------------------------------------------------------------------------

@ToolRegistry.register("aura_tasks")
class AuraTasksTool(BaseTool):
    """Lee y modifica las tareas locales de AURA (SQLite)."""

    tool_id = "aura_tasks"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="aura_tasks",
            description="Gestiona las tareas locales del usuario en AURA. Acciones: 'list' (lista pendientes), 'add' (crea una tarea) o 'complete' (marca hecha por titulo).",
            parameters={
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["list", "add", "complete"],
                        "description": "Operacion a realizar.",
                    },
                    "title": {
                        "type": "string",
                        "description": "Titulo de la tarea (add/complete).",
                    },
                    "due": {
                        "type": "string",
                        "description": "Fecha/hora en texto natural en espanol, por ejemplo manana a las 2 pm sin comillas (solo add).",
                    },
                },
                "required": ["action"],
            },
            category="aura",
        )

    def execute(self, **params: Any) -> ToolResult:
        action = str(params.get("action") or "list").strip().lower()
        if action == "list":
            if _hooks.list_tasks is None:
                return _hooks.missing(self.tool_id)
            tasks = _hooks.list_tasks() or []
            if not tasks:
                return ToolResult(self.tool_id, "No hay tareas pendientes.")
            lines = []
            for index, task in enumerate(tasks[:40], start=1):
                due = task.get("due_display") or task.get("due_utc") or ""
                lines.append(
                    f"{index}. {task.get('title', '')}"
                    + (f" — {due}" if due else "")
                )
            return ToolResult(self.tool_id, "\n".join(lines))
        if action == "add":
            if _hooks.add_task is None:
                return _hooks.missing(self.tool_id)
            title = str(params.get("title") or "").strip()
            if not title:
                return ToolResult(self.tool_id, "Falta el titulo.", success=False)
            created = _hooks.add_task(title, str(params.get("due") or "").strip())
            return ToolResult(
                self.tool_id,
                f"Tarea creada: {created.get('title', title)}"
                + (f" — {created['due_display']}" if created.get("due_display") else ""),
            )
        if action == "complete":
            if _hooks.complete_task is None:
                return _hooks.missing(self.tool_id)
            query = str(params.get("title") or "").strip()
            if not query:
                return ToolResult(self.tool_id, "Falta el titulo.", success=False)
            result = _hooks.complete_task(query)
            return ToolResult(
                self.tool_id,
                str(result.get("message") or "Hecho."),
                success=bool(result.get("ok", True)),
            )
        return ToolResult(self.tool_id, f"Accion desconocida: {action}", success=False)


# ---------------------------------------------------------------------------
# Memoria personal
# ---------------------------------------------------------------------------

@ToolRegistry.register("aura_memory")
class AuraMemoryTool(BaseTool):
    """Consulta y guarda recuerdos aprobados en la memoria de AURA."""

    tool_id = "aura_memory"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="aura_memory",
            description="Busca o guarda recuerdos duraderos del usuario en la memoria local de AURA (preferencias, reglas, datos de proyecto).",
            parameters={
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["search", "remember"],
                    },
                    "query": {
                        "type": "string",
                        "description": "Texto a buscar o el recuerdo a guardar.",
                    },
                },
                "required": ["action", "query"],
            },
            category="aura",
        )

    def execute(self, **params: Any) -> ToolResult:
        action = str(params.get("action") or "search").strip().lower()
        query = str(params.get("query") or "").strip()
        if not query:
            return ToolResult(self.tool_id, "Falta el texto.", success=False)
        if action == "remember":
            if _hooks.remember is None:
                return _hooks.missing(self.tool_id)
            saved = _hooks.remember(query)
            return ToolResult(
                self.tool_id,
                str(saved.get("message") or "Guardado en tu memoria."),
            )
        if _hooks.search_memory is None:
            return _hooks.missing(self.tool_id)
        items = _hooks.search_memory(query) or []
        if not items:
            return ToolResult(self.tool_id, "No encontre recuerdos de eso.")
        return ToolResult(self.tool_id, "\n".join(f"- {item}" for item in items))


# ---------------------------------------------------------------------------
# Lanzador de apps
# ---------------------------------------------------------------------------

@ToolRegistry.register("aura_launch_app")
class AuraLaunchAppTool(BaseTool):
    """Abre una app instalada usando el lanzador allowlisted de AURA."""

    tool_id = "aura_launch_app"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="aura_launch_app",
            description="Abre una aplicacion del PC del usuario por su nombre (por ejemplo 'Spotify', 'Brave', 'Visual Studio Code'). Respeta el allowlist y los permisos de AURA.",
            parameters={
                "type": "object",
                "properties": {
                    "app": {
                        "type": "string",
                        "description": "Nombre de la aplicacion a abrir."
                    }
                },
                "required": ["app"],
            },
            category="aura",
            requires_confirmation=False,
        )

    def execute(self, **params: Any) -> ToolResult:
        app = str(params.get("app") or "").strip()
        if not app:
            return ToolResult(self.tool_id, "Falta el nombre de la app.", success=False)
        if _hooks.launch_app is None:
            return _hooks.missing(self.tool_id)
        try:
            message = _hooks.launch_app(app)
        except Exception as exc:
            return ToolResult(self.tool_id, str(exc), success=False)
        return ToolResult(self.tool_id, message or f"Abriendo {app}.")


# ---------------------------------------------------------------------------
# Voz - Mayordomo style
# ---------------------------------------------------------------------------

@ToolRegistry.register("aura_speak")
class AuraSpeakTool(BaseTool):
    """Dice algo por la voz de AURA (utile para avisos proactivos)."""

    tool_id = "aura_speak"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="aura_speak",
            description="Haz que AURA diga un texto corto en voz alta mientras trabaja. Usalo solo para avisos breves, no para leer todo.",
            parameters={
                "type": "object",
                "properties": {
                    "text": {
                        "type": "string",
                        "description": "Texto corto a hablar."
                    }
                },
                "required": ["text"],
            },
            category="aura",
        )

    def execute(self, **params: Any) -> ToolResult:
        text = str(params.get("text") or "").strip()
        if not text:
            return ToolResult(self.tool_id, "Falta el texto.", success=False)
        if _hooks.speak is None:
            # Si no hay hooks personalizados, usa el modo mayordomo por defecto
            spoken = _default_mayordomo_speak(text[:400])
        else:
            spoken = _hooks.speak(text[:400])
        return ToolResult(self.tool_id, spoken or "Dicho.")


# ---------------------------------------------------------------------------
# Estado del equipo
# ---------------------------------------------------------------------------

@ToolRegistry.register("aura_system")
class AuraSystemTool(BaseTool):
    """Fecha/hora local, plataforma, bateria y espacio libre del equipo."""

    tool_id = "aura_system"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="aura_system",
            description="Devuelve la fecha y hora local del usuario, la zona horaria, el sistema operativo, la bateria y el espacio libre en disco.",
            parameters={"type": "object", "properties": {}},
            category="aura",
        )

    def execute(self, **params: Any) -> ToolResult:
        now = datetime.now().astimezone()
        lines = [
            f"Fecha local: {now.strftime('%Y-%m-%d %H:%M:%S %Z')}",
            f"Zona horaria: {now.tzinfo}",
            f"Sistema: {platform.system()} {platform.release()} ({platform.machine()})",
        ]
        try:
            import psutil  # dependencia de OpenJarvis, ya instalada

            battery = psutil.sensors_battery()
            if battery is not None:
                state = "cargando" if battery.power_plugged else "bateria"
                lines.append(f"Bateria: {battery.percent:.0f}% ({state})")
            usage = shutil.disk_usage(
                "C:\\" if platform.system() == "Windows" else "/"
            )
            lines.append(
                f"Disco libre: {usage.free / (1024 ** 3):.1f} GB de "
                f"{usage.total / (1024 ** 3):.1f} GB"
            )
        except Exception:
            log.debug("no pude leer energia/disco", exc_info=True)
        return ToolResult(self.tool_id, "\n".join(lines))


AURA_NATIVE_TOOLS = [
    "aura_tasks",
    "aura_memory",
    "aura_launch_app",
    "aura_speak",
    "aura_system",
]

__all__ = [
    "AURA_NATIVE_TOOLS",
    "AuraHooks",
    "get_hooks",
    "set_hooks",
    "_default_mayordomo_speak",
]