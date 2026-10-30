"""Puente AURA <-> OpenJarvis: todo OpenJarvis, usable desde AURA.

Qué hace este módulo:

    1. Vendoriza el framework (``vendor/openjarvis``) y lo importa con su
       propio HOME dentro de los datos de AURA (nada se escribe en tu home).
    2. Conecta su motor de inferencia a las claves que AURA ya tiene
       (Groq/OpenRouter), con function calling real.
    3. Aplica el modelo de permisos de AURA: por defecto solo lectura, red y
       memoria; terminal/escritura SOLO si el usuario lo autoriza.
    4. Expone agentes (orchestrator, deep_research...), skills
       (agentskills.io), indexado/búsqueda de conocimiento local y las tools
       nativas de AURA.

Nada de esto se importa al arrancar AURA: el import de OpenJarvis es perezoso
(``ensure()``) para no pagar ~1 s ni cargar 687 módulos si el usuario nunca usa
el modo Jarvis.
"""

from __future__ import annotations

import importlib.util
import logging
import os
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from aura import config as aura_config
from aura import llm as aura_llm

log = logging.getLogger("aura.jarvis")

#: Grants propios (viven en settings["grants"] junto a los de Aura).
GRANT_JARVIS_SHELL = "jarvis_shell"
GRANT_JARVIS_FILES = "jarvis_files"

GRANT_LABELS = {
    GRANT_JARVIS_SHELL: "usar la terminal y ejecutar código en tu PC",
    GRANT_JARVIS_FILES: "escribir y modificar archivos de tu PC",
}

# Capacidades de OpenJarvis que habilita cada grant.
_EXTRA_CAPABILITIES = {
    GRANT_JARVIS_SHELL: ["code:execute", "system:admin"],
    GRANT_JARVIS_FILES: ["file:write"],
}

#: Herramientas seguras (solo leen, buscan o razonan).
BASE_TOOLS: List[str] = [
    "think",
    "calculator",
    "file_read",
    "web_search",
    "http_request",
    "get_weather",
    "knowledge_search",
    "knowledge_sql",
    "memory_search",
    "memory_store",
    "memory_index",
    "memory_retrieve",
    "retrieval",
    "scan_chunks",
    "git_status",
    "git_log",
    "git_diff",
    "user_profile_manage",
]

FILE_TOOLS = ["file_write", "apply_patch", "git_commit"]
SHELL_TOOLS = ["shell_exec", "code_interpreter"]

#: Skills que se pueden ejecutar sin clave de LLM (no llaman al modelo).
#: Se usa solo para el mensaje de diagnóstico, no para bloquear nada.
MAX_TURNS_DEFAULT = 8
MAX_TURNS_RESEARCH = 10


class JarvisUnavailable(RuntimeError):
    """OpenJarvis no se pudo cargar; el mensaje ya es apto para el usuario."""


@dataclass
class JarvisRun:
    ok: bool
    content: str
    agent: str = ""
    tools_used: List[str] = field(default_factory=list)
    turns: int = 0
    error: str = ""
    elapsed: float = 0.0

    def spoken(self, limit: int = 900) -> str:
        text = " ".join((self.content or "").split())
        return text[:limit]


# ---------------------------------------------------------------------------
# Localización del vendor
# ---------------------------------------------------------------------------

def vendor_root() -> Path:
    """Directorio del framework vendorizado (``.../vendor/openjarvis``)."""
    env = os.environ.get("AURA_OPENJARVIS_VENDOR", "").strip()
    candidates: List[Path] = []
    if env:
        candidates.append(Path(env))
    candidates.append(Path(__file__).resolve().parents[2] / "vendor" / "openjarvis")
    meipass = getattr(sys, "_MEIPASS", "")
    if meipass:
        candidates.append(Path(meipass) / "vendor" / "openjarvis")
    for candidate in candidates:
        if (candidate / "src" / "openjarvis" / "__init__.py").is_file():
            return candidate
    return candidates[0] if candidates else Path("vendor/openjarvis")


def _module_available(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


# ---------------------------------------------------------------------------
# Puente
# ---------------------------------------------------------------------------

class JarvisBridge:
    """Una instancia por proceso; el import real ocurre en ``ensure()``."""

    def __init__(
        self,
        settings: Any = None,
        secrets: Any = None,
        *,
        home: Optional[Path] = None,
        vendor: Optional[Path] = None,
        transport: Optional[Callable[..., Any]] = None,
    ) -> None:
        self._settings = settings
        self._secrets = secrets
        self._home_override = home
        self._vendor_override = vendor
        self._transport = transport

        self._lock = threading.RLock()
        # Un agente a la vez: el SDK comparte configuración y bus.
        self._run_lock = threading.Lock()
        # Freno de emergencia de Aura: el motor lo consulta antes de cada
        # llamada y aborta el agente en curso.
        self._cancel = threading.Event()
        self._ready = False
        self._error = ""
        self._home: Optional[Path] = None
        self._vendor: Optional[Path] = None

        # módulos cargados
        self._sdk: Any = None
        self._cfg: Any = None
        self._jarvis: Any = None
        self._bus: Any = None
        self._skill_manager: Any = None
        self._tool_types: Any = None
        self._native_tools: Any = None

        self._hooks = None
        self._version = ""

    # -- ajustes -------------------------------------------------------------
    def _get(self, name: str, default: Any = None) -> Any:
        if self._settings is None:
            return default
        try:
            value = self._settings.get(name)
        except Exception:
            return default
        return default if value in (None, "") else value

    def _grants(self) -> Dict[str, Any]:
        grants = self._get("grants", {}) or {}
        return dict(grants) if isinstance(grants, dict) else {}

    def granted(self, perm: str) -> bool:
        return bool(self._grants().get(perm))

    def _cancelled(self) -> bool:
        return self._cancel.is_set()

    def cancel(self) -> None:
        """Freno: el agente en curso termina en cuanto vuelve del motor."""
        self._cancel.set()
        log.info("modo Jarvis: cancelación solicitada")

    def _key_for(self, provider_id: str) -> Optional[str]:
        try:
            return aura_llm.resolve_key(self._secrets, provider_id)
        except Exception:
            # Fallback documentado por si la app no inyectó secrets.
            env_name = aura_llm.PROVIDERS[provider_id].env_fallback
            return (os.environ.get(env_name) or "").strip() or None

    def configured_providers(self) -> List[str]:
        return [pid for pid in ("groq", "openrouter") if self._key_for(pid)]

    def default_model(self) -> str:
        chosen = str(self._get("jarvis_model", "") or "").strip()
        if chosen:
            return chosen
        if "groq" in self.configured_providers():
            return "openai/gpt-oss-120b"
        if "openrouter" in self.configured_providers():
            return "openrouter:openai/gpt-4o-mini"
        return "openai/gpt-oss-120b"

    def home(self) -> Path:
        if self._home is not None:
            return self._home
        if self._home_override is not None:
            self._home = Path(self._home_override)
        else:
            self._home = aura_config.data_dir() / "jarvis"
        self._home.mkdir(parents=True, exist_ok=True)
        return self._home

    def vendor(self) -> Path:
        if self._vendor is not None:
            return self._vendor
        self._vendor = Path(self._vendor_override or vendor_root())
        return self._vendor

    # -- carga perezosa ------------------------------------------------------
    def ensure(self) -> bool:
        """Carga OpenJarvis una sola vez. Devuelve si quedó usable."""
        with self._lock:
            if self._ready:
                return True
            if self._error:
                return False
            try:
                self._load()
                self._ready = True
                self._error = ""
                return True
            except Exception as exc:
                self._error = self._friendly_error(exc)
                log.warning("OpenJarvis no disponible: %s", self._error,
                            exc_info=True)
                return False

    def reset(self) -> None:
        with self._lock:
            self._ready = False
            self._error = ""
            self._jarvis = None
            self._skill_manager = None

    def _friendly_error(self, exc: Exception) -> str:
        if isinstance(exc, JarvisUnavailable):
            return str(exc)
        if isinstance(exc, ModuleNotFoundError):
            missing = getattr(exc, "name", "") or "una dependencia"
            return (
                "Falta la dependencia «" + missing + "» para el modo Jarvis. "
                "Instala con: pip install -r requirements-jarvis.txt"
            )
        return f"No pude cargar OpenJarvis: {type(exc).__name__}: {exc}"

    def _load(self) -> None:
        vendor = self.vendor()
        src = vendor / "src"
        if not (src / "openjarvis" / "__init__.py").is_file():
            raise JarvisUnavailable(
                "No encuentro el framework OpenJarvis vendorizado en "
                f"«{vendor}». Copia la carpeta OpenJarvis-main a "
                "vendor/openjarvis (con su subcarpeta src)."
            )

        home = self.home()
        # Su estado (config, memoria, trazas, auditoría) vive DENTRO de Aura.
        os.environ["OPENJARVIS_HOME"] = str(home)
        os.environ.setdefault("OPENJARVIS_NO_UPDATE_CHECK", "1")
        os.environ.setdefault("OPENJARVIS_BANNER", "0")

        src_str = str(src)
        if src_str not in sys.path:
            sys.path.insert(0, src_str)

        try:
            import openjarvis  # noqa: F401
            from openjarvis.core.config import load_config
            from openjarvis.core.events import EventBus, EventType
            from openjarvis.core.registry import AgentRegistry  # noqa: F401
            from openjarvis.sdk import Jarvis
        except Exception as exc:
            raise JarvisUnavailable(self._friendly_error(exc)) from exc

        # Registrar tools nativas y motor ANTES de crear el SDK.
        try:
            from aura.jarvis import tools as native_tools
            from aura.jarvis.engine import configure_engine, register

            hooks = self._hooks
            if isinstance(hooks, dict):
                hooks = native_tools.AuraHooks(**hooks)
            self._hooks = hooks
            native_tools.set_hooks(hooks)
            register()
            configure_engine(
                self._key_for, self._settings, self._transport, self._cancelled)
            self._native_tools = native_tools
            self._tool_types = native_tools
        except Exception as exc:
            raise JarvisUnavailable(
                "No pude registrar el motor de AURA en OpenJarvis: " + str(exc)
            ) from exc

        cfg = load_config()
        cfg.engine.default = "aura"
        cfg.intelligence.preferred_engine = "aura"
        cfg.intelligence.default_model = self.default_model()
        cfg.intelligence.temperature = 0.4
        cfg.intelligence.max_tokens = 2048
        cfg.agent.max_turns = int(self._get("jarvis_max_turns", MAX_TURNS_DEFAULT))
        cfg.agent.context_from_memory = False
        cfg.telemetry.enabled = False
        cfg.analytics.enabled = False
        # Seguridad: escáner de secretos ON (redacta claves antes de salir),
        # PII OFF (no queremos mutilar nombres/teléfonos del usuario).
        cfg.security.pii_scanner = False
        cfg.security.mode = "redact"
        cfg.security.audit_log_path = str(home / "audit.db")
        cfg.memory.db_path = str(home / "memory.db")
        try:
            cfg.security.rate_limit_enabled = True
            cfg.security.rate_limit_rpm = 120
            cfg.security.rate_limit_burst = 30
        except Exception:
            pass

        self._cfg = cfg
        self._sdk = {
            "Jarvis": Jarvis,
            "EventBus": EventBus,
            "EventType": EventType,
            "load_config": load_config,
        }
        self._bus = EventBus()
        self._version = getattr(openjarvis, "__version__", "0")

        self._jarvis = Jarvis(
            config=cfg,
            engine_key="aura",
            model=self.default_model(),
        )
        self._apply_capability_grants()
        log.info("OpenJarvis %s cargado (home=%s, modelo=%s)",
                 self._version, home, self.default_model())

    def _apply_capability_grants(self) -> None:
        """Traduce los permisos de AURA a capacidades de OpenJarvis."""
        # Sin clave no hay motor: no vale la pena (ni conviene) intentarlo,
        # porque OpenJarvis registraría un warning de "engine unavailable".
        if not self.configured_providers():
            return
        try:
            self._jarvis._ensure_engine()  # construye política y auditoría
        except Exception as exc:
            log.info("motor aún no disponible: %s", exc)
            return
        policy = getattr(self._jarvis, "_capability_policy", None)
        if policy is None:
            return
        for grant, caps in _EXTRA_CAPABILITIES.items():
            if not self.granted(grant):
                continue
            for capability in caps:
                try:
                    policy.grant("_default", capability)
                except Exception:
                    log.debug("no pude otorgar %s", capability, exc_info=True)

    def refresh_grants(self) -> None:
        """Vuelve a aplicar permisos tras «permite/revoca» sin reiniciar."""
        with self._lock:
            if self._ready and self._jarvis is not None:
                self._apply_capability_grants()

    # -- estado --------------------------------------------------------------
    def status(self) -> Dict[str, Any]:
        """Diagnóstico completo, nunca lanza."""
        info: Dict[str, Any] = {
            "available": False,
            "error": self._error,
            "home": str(self.home()),
            "vendor": str(self.vendor()),
            "version": self._version,
            "providers": self.configured_providers(),
            "model": self.default_model(),
            "rust": _module_available("openjarvis_rust"),
            "skills": 0,
            "tools": 0,
            "memory_documents": None,
            "grants": {
                GRANT_JARVIS_SHELL: self.granted(GRANT_JARVIS_SHELL),
                GRANT_JARVIS_FILES: self.granted(GRANT_JARVIS_FILES),
            },
        }
        if not self.ensure():
            info["error"] = self._error
            return info
        info["available"] = True
        try:
            info["tools"] = len(self._tool_names())
            info["skills"] = len(self.list_skills())
        except Exception as exc:
            info["error"] = str(exc)
        try:
            stats = self._jarvis.memory.stats()
            info["memory_documents"] = stats.get("count")
        except Exception:
            info["memory_documents"] = None
        return info

    def describe_status(self) -> str:
        info = self.status()
        providers = ", ".join(info["providers"]) or "ninguno"
        lines = [
            "Estado de Jarvis (OpenJarvis dentro de AURA):",
            f"  - Framework: {'listo' if info['available'] else 'no disponible'}"
            + (f" (v{info['version']})" if info["version"] else ""),
            f"  - Proveedor de cerebro: {providers}",
            f"  - Modelo de agente: {info['model']}",
            f"  - Agentes: {len(self.list_agents()) if info['available'] else 0}",
            f"  - Skills: {info['skills']}",
            f"  - Herramientas activas: {info['tools']}",
            f"  - Extensión Rust: "
            + ("compilada" if info["rust"] else "no disponible"),
        ]
        if info["memory_documents"] is not None:
            lines.append(
                f"  - Documentos en tu conocimiento: {info['memory_documents']}")
        lines.append(
            "  - Permisos: terminal "
            + ("SÍ" if info["grants"][GRANT_JARVIS_SHELL] else "no")
            + "; archivos "
            + ("SÍ" if info["grants"][GRANT_JARVIS_FILES] else "no"))
        if not info["available"]:
            lines.append("Detalle: " + str(info["error"] or "sin detalle"))
        return "\n".join(lines)

    # -- catálogos -----------------------------------------------------------
    def list_agents(self) -> List[Dict[str, str]]:
        if not self.ensure():
            return []
        try:
            from openjarvis.core.registry import AgentRegistry

            agents = []
            for name in sorted(AgentRegistry.keys()):
                cls = AgentRegistry.get(name)
                doc = (getattr(cls, "__doc__", "") or "").strip().split("\n")[0]
                agents.append({"name": name, "description": doc})
            return agents
        except Exception:
            return []

    def describe_agents(self) -> str:
        if not self.ensure():
            return self._error
        labelled = {
            "orchestrator": "razona y usa herramientas paso a paso (el de diario)",
            "deep_research": "investigación multi-paso con fuentes",
            "native_react": "ReAct clásico (pensar → actuar → observar)",
            "operative": "operador de largo plazo",
            "monitor_operative": "vigilancia continua con memoria",
            "morning_digest": "resumen matinal (requiere conectores)",
            "simple": "conversación sin herramientas",
        }
        lines = ["Agentes de OpenJarvis disponibles:"]
        for agent in self.list_agents():
            hint = labelled.get(agent["name"])
            if hint:
                lines.append(f"  - {agent['name']}: {hint}")
        lines.append(
            "Úsalos con: «jarvis, <tarea>» o «investiga a fondo <tema>».")
        return "\n".join(lines)

    def list_skills(self) -> List[Dict[str, Any]]:
        manager = self._ensure_skills()
        if manager is None:
            return []
        result = []
        for name in sorted(manager.skill_names()):
            try:
                manifest = manager.resolve(name)
            except Exception:
                continue
            result.append(
                {
                    "name": name,
                    "description": manifest.description,
                    "tags": list(manifest.tags),
                    "version": manifest.version,
                }
            )
        return result

    def describe_skills(self) -> str:
        if not self.ensure():
            return self._error
        skills = self.list_skills()
        if not skills:
            return "No encontré skills instaladas."
        lines = [f"Skills disponibles ({len(skills)}):"]
        for skill in skills:
            desc = skill["description"] or "sin descripción"
            lines.append(f"  - {skill['name']}: {desc}")
        lines.append(
            "Ejecuta una con: «usa la skill <nombre> con <datos>».")
        return "\n".join(lines)

    def describe_grants(self) -> str:
        shell = self.granted(GRANT_JARVIS_SHELL)
        files = self.granted(GRANT_JARVIS_FILES)
        return (
            "Permisos de Jarvis en tu PC:\n"
            f"  - Terminal / código: {'SÍ' if shell else 'no'}\n"
            f"  - Escribir archivos: {'SÍ' if files else 'no'}\n"
            "Dime «permite a jarvis usar la terminal» o «permite a jarvis "
            "escribir archivos» para darlos, y «revoca los permisos de "
            "jarvis» para apagarlos."
        )

    # -- herramientas --------------------------------------------------------
    def _tool_names(self) -> List[str]:
        names = list(BASE_TOOLS)
        if _module_available("pdfplumber"):
            names.append("pdf_extract")
        if self.granted(GRANT_JARVIS_FILES):
            names.extend(FILE_TOOLS)
        if self.granted(GRANT_JARVIS_SHELL):
            names.extend(SHELL_TOOLS)
        for native in getattr(self._native_tools, "AURA_NATIVE_TOOLS", []):
            if native not in names:
                names.append(native)
        return names

    def _build_tool_objects(self, names: List[str]) -> List[Any]:
        from openjarvis.cli.ask import _build_tools

        engine = None
        try:
            engine = self._jarvis._engine
        except Exception:
            engine = None
        return _build_tools(
            names,
            self._cfg,
            engine,
            self.default_model(),
        )

    # -- skills --------------------------------------------------------------
    def _ensure_skills(self) -> Any:
        if not self.ensure():
            return None
        with self._lock:
            if self._skill_manager is not None:
                return self._skill_manager
            try:
                from openjarvis.skills.manager import SkillManager
                from openjarvis.tools._stubs import ToolExecutor

                manager = SkillManager(self._bus)
                builtin = (
                    self.vendor() / "src" / "openjarvis" / "skills" / "data")
                user_dir = self.home() / "skills"
                user_dir.mkdir(parents=True, exist_ok=True)
                manager.discover([builtin, user_dir])
                tools = self._build_tool_objects(self._tool_names())
                manager.set_tool_executor(
                    ToolExecutor(tools, bus=self._bus, default_timeout=180.0))
                self._skill_manager = manager
            except Exception as exc:
                log.warning("no pude inicializar skills: %s", exc,
                            exc_info=True)
                return None
            return self._skill_manager

    def run_skill(
        self,
        name: str,
        arguments: Optional[Dict[str, Any]] = None,
        progress: Optional[Callable[[str], None]] = None,
    ) -> JarvisRun:
        started = time.monotonic()
        manager = self._ensure_skills()
        if manager is None:
            return JarvisRun(False, "", error=self._error or
                             "No pude cargar el catálogo de skills.")
        skill = (name or "").strip()
        if not skill:
            return JarvisRun(False, "", error="Falta el nombre de la skill.")
        self._cancel.clear()
        if progress:
            progress(f"ejecutando la skill {skill}")
        try:
            with self._run_lock:
                result = manager.execute(skill, dict(arguments or {}))
        except Exception as exc:
            log.info("skill falló name=%s", skill, exc_info=True)
            return JarvisRun(
                False,
                "",
                error=(
                    f"La skill «{skill}» falló: {type(exc).__name__}: {exc}. "
                    "Si pide un dato, pásalo así: «... con url=https://...»."
                ),
                elapsed=time.monotonic() - started,
            )

        steps = list(getattr(result, "step_results", []) or [])
        ok = bool(getattr(result, "success", False)) and all(
            getattr(step, "success", False) for step in steps)
        # El último paso exitoso suele traer el resumen útil.
        content = ""
        for step in reversed(steps):
            text = (getattr(step, "content", "") or "").strip()
            if text:
                content = text
                break
        if not content:
            content = "La skill terminó sin devolver texto."
        tools_used = [getattr(step, "tool_name", "") for step in steps]
        return JarvisRun(
            ok=ok,
            content=content,
            agent=f"skill:{skill}",
            tools_used=[t for t in tools_used if t],
            turns=len(steps),
            elapsed=time.monotonic() - started,
            error="" if ok else "Algún paso de la skill falló.",
        )

    # -- agentes -------------------------------------------------------------
    def run_agent(
        self,
        task: str,
        agent: str = "orchestrator",
        *,
        progress: Optional[Callable[[str], None]] = None,
        extra_tools: Optional[List[str]] = None,
        max_turns: Optional[int] = None,
    ) -> JarvisRun:
        started = time.monotonic()
        self._cancel.clear()
        if not self.ensure():
            return JarvisRun(False, "", agent=agent, error=self._error)
        task = (task or "").strip()
        if not task:
            return JarvisRun(False, "", agent=agent, error="Falta la tarea.")
        if not self.configured_providers():
            return JarvisRun(
                False,
                "",
                agent=agent,
                error=(
                    "El modo agente necesita cerebro: pon tu clave de Groq o "
                    "OpenRouter («clave de groq ...»)."
                ),
            )

        tools = self._tool_names()
        for name in extra_tools or []:
            if name not in tools:
                tools.append(name)

        self.refresh_grants()
        self._apply_agent_config(max_turns)
        self._jarvis._model_override = self.default_model()

        unsubscribe = None
        if progress is not None:
            try:
                EventType = self._sdk["EventType"]
                seen: set[str] = set()

                def _on_tool(event: Any) -> None:
                    data = getattr(event, "data", {}) or {}
                    tool_name = str(data.get("tool") or "")
                    if not tool_name or tool_name in seen:
                        return
                    seen.add(tool_name)
                    try:
                        progress(f"usando {tool_name}")
                    except Exception:
                        pass

                self._bus.subscribe(EventType.TOOL_CALL_START, _on_tool)
                unsubscribe = (EventType.TOOL_CALL_START, _on_tool)
            except Exception:
                unsubscribe = None

        try:
            with self._run_lock:
                result = self._jarvis.ask_full(
                    task,
                    agent=agent,
                    tools=tools,
                    context=False,
                )
        except Exception as exc:
            if self._cancel.is_set():
                return JarvisRun(False, "", agent=agent, error="Cancelado.",
                                 elapsed=time.monotonic() - started)
            message = self._friendly_run_error(exc)
            log.info("agente %s falló: %s", agent, message, exc_info=True)
            return JarvisRun(False, "", agent=agent, error=message,
                             elapsed=time.monotonic() - started)
        finally:
            if unsubscribe is not None:
                try:
                    self._bus.unsubscribe(*unsubscribe)
                except Exception:
                    pass

        content = str(result.get("content") or "").strip()
        tool_results = result.get("tool_results") or []
        used = []
        for item in tool_results:
            if isinstance(item, dict):
                name = str(item.get("tool_name") or "")
            else:
                name = getattr(item, "tool_name", "") or ""
            if name and name not in used:
                used.append(name)
        fmt = result.get("format") if isinstance(result, dict) else None
        if not content:
            content = (
                "El agente terminó sin respuesta escrita. "
                f"Herramientas usadas: {', '.join(used) or 'ninguna'}."
            )
        return JarvisRun(
            ok=True,
            content=content,
            agent=agent,
            tools_used=used,
            turns=int(result.get("turns") or 0) if isinstance(result, dict) else 0,
            elapsed=time.monotonic() - started,
            error="" if used or content else str(fmt or ""),
        )

    def _apply_agent_config(self, max_turns: Optional[int]) -> None:
        try:
            limit = int(max_turns or self._get(
                "jarvis_max_turns", MAX_TURNS_DEFAULT))
            self._cfg.agent.max_turns = max(1, min(limit, 20))
        except Exception:
            self._cfg.agent.max_turns = MAX_TURNS_DEFAULT

    def research(self, topic: str,
                 progress: Optional[Callable[[str], None]] = None) -> JarvisRun:
        topic = (topic or "").strip()
        if not topic:
            return JarvisRun(False, "", agent="deep_research",
                             error="Falta el tema a investigar.")
        return self.run_agent(
            "Investiga a fondo y con fuentes verificables: " + topic,
            agent="deep_research",
            progress=progress,
            extra_tools=["web_search", "http_request", "knowledge_search"],
            max_turns=MAX_TURNS_RESEARCH,
        )

    def _friendly_run_error(self, exc: Exception) -> str:
        text = str(exc)
        lowered = text.lower()
        if "clave" in lowered or "api key" in lowered or "401" in lowered:
            return (
                "El proveedor rechazó la clave. Revísala con «clave de groq "
                "...» o «clave de openrouter ...»."
            )
        if "tool" in lowered and ("not" in lowered or "unsupported" in lowered):
            return (
                "El modelo elegido no acepta herramientas. Cambia "
                "«jarvis_model» en Ajustes a un modelo con function calling "
                "(por ejemplo openai/gpt-oss-120b en Groq)."
            )
        if "context" in lowered and "length" in lowered:
            return "La conversación se hizo demasiado larga para el modelo."
        if "connection" in lowered or "network" in lowered or "timeout" in lowered:
            return "Problema de red hablando con el proveedor del cerebro."
        return f"El agente falló: {type(exc).__name__}: {text[:300]}"

    # -- conocimiento local --------------------------------------------------
    def index_path(self, path: str) -> JarvisRun:
        started = time.monotonic()
        if not self.ensure():
            return JarvisRun(False, "", error=self._error)
        target = Path(os.path.expandvars(os.path.expanduser(
            (path or "").strip().strip("\"'"))))
        if not target.exists():
            return JarvisRun(
                False, "", error=f"No existe la ruta «{target}».",
                elapsed=time.monotonic() - started)
        try:
            with self._run_lock:
                result = self._jarvis.memory.index(str(target))
        except Exception as exc:
            message = str(exc)
            if "Rust" in message or "extension" in message.lower():
                message = (
                    "La memoria de OpenJarvis necesita su extensión Rust. "
                    "Compílala con: python scripts/setup_jarvis.py"
                )
            return JarvisRun(False, "", error=message,
                             elapsed=time.monotonic() - started)
        chunks = int(result.get("chunks") or 0)
        return JarvisRun(
            True,
            f"Indexé {chunks} fragmento(s) de «{target}» en tu conocimiento "
            "local.",
            tools_used=["memory_index"],
            elapsed=time.monotonic() - started,
        )

    def search_knowledge(self, query: str, top_k: int = 5) -> JarvisRun:
        started = time.monotonic()
        if not self.ensure():
            return JarvisRun(False, "", error=self._error)
        query = (query or "").strip()
        if not query:
            return JarvisRun(False, "", error="Falta qué buscar.")
        try:
            with self._run_lock:
                results = self._jarvis.memory.search(query, top_k=top_k)
        except Exception as exc:
            message = str(exc)
            if "Rust" in message or "extension" in message.lower():
                message = (
                    "La memoria de OpenJarvis necesita su extensión Rust. "
                    "Compílala con: python scripts/setup_jarvis.py"
                )
            return JarvisRun(False, "", error=message,
                             elapsed=time.monotonic() - started)
        if not results:
            return JarvisRun(
                True,
                "No encontré nada de eso en tu conocimiento local. "
                "Puedes indexar una carpeta con «indexa la carpeta ...».",
                tools_used=["memory_search"],
                elapsed=time.monotonic() - started,
            )
        lines = [f"Esto encontré en tu conocimiento sobre «{query}»:"]
        for index, item in enumerate(results, start=1):
            source = item.get("source") or "sin fuente"
            content = " ".join((item.get("content") or "").split())
            lines.append(f"{index}. [{source}] {content[:400]}")
        return JarvisRun(
            True,
            "\n".join(lines),
            tools_used=["memory_search"],
            elapsed=time.monotonic() - started,
        )

    # -- runtime hooks -------------------------------------------------------
    def attach_runtime(
        self,
        *,
        list_tasks: Optional[Callable[[], List[Dict[str, Any]]]] = None,
        add_task: Optional[Callable[[str, str], Dict[str, Any]]] = None,
        complete_task: Optional[Callable[[str], Dict[str, Any]]] = None,
        remember: Optional[Callable[[str], Dict[str, Any]]] = None,
        search_memory: Optional[Callable[[str], List[str]]] = None,
        launch_app: Optional[Callable[[str], str]] = None,
        speak: Optional[Callable[[str], str]] = None,
    ) -> None:
        """Instala las funciones reales de AURA para los tools nativos.

        Si OpenJarvis todavía no se cargó, los hooks quedan guardados y se
        aplican en ``_load()`` (así attach_runtime nunca importa el framework).
        """
        hooks_cls = None
        native_tools = None
        try:
            from aura.jarvis import tools as native_tools  # solo si ya cargó
            hooks_cls = native_tools.AuraHooks
        except Exception:
            hooks_cls = None
            native_tools = None

        if hooks_cls is None:
            # Sin OpenJarvis cargado: guardamos un objeto simple equivalente.
            self._hooks = {k: v for k, v in {
                "list_tasks": list_tasks,
                "add_task": add_task,
                "complete_task": complete_task,
                "remember": remember,
                "search_memory": search_memory,
                "launch_app": launch_app,
                "speak": speak,
            }.items() if v is not None}
            return

        hooks = hooks_cls(
            list_tasks=list_tasks,
            add_task=add_task,
            complete_task=complete_task,
            remember=remember,
            search_memory=search_memory,
            launch_app=launch_app,
            speak=speak,
        )
        self._hooks = hooks
        native_tools.set_hooks(hooks)

    def close(self) -> None:
        with self._lock:
            if self._jarvis is not None:
                try:
                    self._jarvis.close()
                except Exception:
                    pass
            self._jarvis = None
            self._skill_manager = None
            self._ready = False


# ---------------------------------------------------------------------------
# Singleton para la app
# ---------------------------------------------------------------------------

_BRIDGE: Optional[JarvisBridge] = None
_BRIDGE_LOCK = threading.Lock()


def get_bridge(settings: Any = None, secrets: Any = None) -> JarvisBridge:
    global _BRIDGE
    with _BRIDGE_LOCK:
        if _BRIDGE is None:
            _BRIDGE = JarvisBridge(settings=settings, secrets=secrets)
        else:
            if settings is not None:
                _BRIDGE._settings = settings
            if secrets is not None:
                _BRIDGE._secrets = secrets
        return _BRIDGE


def reset_bridge() -> None:
    global _BRIDGE
    with _BRIDGE_LOCK:
        if _BRIDGE is not None:
            _BRIDGE.close()
        _BRIDGE = None


__all__ = [
    "BASE_TOOLS",
    "FILE_TOOLS",
    "GRANT_JARVIS_FILES",
    "GRANT_JARVIS_SHELL",
    "JarvisBridge",
    "JarvisRun",
    "JarvisUnavailable",
    "SHELL_TOOLS",
    "get_bridge",
    "reset_bridge",
    "vendor_root",
]
