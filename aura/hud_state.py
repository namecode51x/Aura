"""Estado del HUD estilo Jarvis: lógica PURA, sin Qt (testeable).

El HUD es una ventana tecnológica aparte (aura/hud.py, proceso propio como
el overlay de voz) que muestra EN VIVO qué está haciendo Aura: escuchando,
pensando, qué skill corre y en qué paso, y tus próximas tareas.

Protocolo: datagramas UDP en 127.0.0.1:8740 (solo loopback, como el
8738 del overlay de voz). Cada datagrama es un JSON con el estado
completo; el HUD no guarda historial: el último estado manda, y sin
noticias vuelve solo a su modo reposo.

Nada aquí toca la red externa ni lanza excepciones: si el HUD no está,
enviar es un no-op honesto.
"""

from __future__ import annotations

import json
import socket
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone

HUD_PORT = 8740
HUD_HOST = "127.0.0.1"
MAX_DETAIL_CHARS = 160
MAX_TASKS = 5
IDLE_AFTER_SECONDS = 30.0
SYSTEM_TTL_SECONDS = 300.0
DISMISS_HOLD_SECONDS = 90.0

MODES = ("idle", "listening", "thinking", "working", "result", "error")

# Comandos de la consola (llegan por el mismo canal UDP, sin contenido):
# los gestos de cámara (aura.camera + aura.gestures) los originan.
COMMANDS = ("focus_next", "focus_prev", "dismiss_panels")

# Los 5 paneles de la consola Jarvis. Cada ventana existe SOLO si tiene
# una razon de ser (dato fresco que mostrar); sin razon, no se abre.
#   id, nombre, proposito (que muestra), razon (por que existe).
PANELS = (
    {"id": 0, "name": "NÚCLEO",
     "purpose": "Qué hace Aura ahora: modo, skill y paso en curso.",
     "reason": "El corazón: siempre visible, nunca miente sobre el estado."},
    {"id": 1, "name": "MISIONES",
     "purpose": "Tus próximas tareas con fecha humana (Hoy, Mañana…).",
     "reason": "Existe mientras tengas pendientes: es el plan de Aura."},
    {"id": 2, "name": "SEÑALES",
     "purpose": "Hallazgos en vivo de investigación, web y noticias.",
     "reason": "Evidencia: mientras Aura investiga, ves lo que encuentra."},
    {"id": 3, "name": "SISTEMA",
     "purpose": "Salud de Aura: integraciones conectadas y avisos.",
     "reason": "Confianza: sabes con qué servicios cuenta Aura ahora."},
    {"id": 4, "name": "REGISTRO",
     "purpose": "Últimos eventos de la sesión, con hora.",
     "reason": "Memoria de la sesión: qué hizo Aura y cuándo."},
)
PANEL_COUNT = len(PANELS)
PANEL_IDS = tuple(panel["id"] for panel in PANELS)
PANEL_BY_ID = {panel["id"]: panel for panel in PANELS}
FINDINGS_TTL_SECONDS = IDLE_AFTER_SECONDS

# events.kind -> modo del HUD (los eventos son fácticos y en español).
_MODE_BY_KIND = {
    "task_started": "working",
    "milestone": "working",
    "finding": "thinking",
    "waiting": "thinking",
    "step_done": "working",
    "step_failed": "error",
    "task_done": "result",
    "task_failed": "error",
}


@dataclass
class HudState:
    mode: str = "idle"
    title: str = ""
    detail: str = ""
    tasks: list[dict] = field(default_factory=list)
    seq: int = 0
    ts: float = 0.0
    panel: int = 0
    command: str = ""

    def clean(self) -> "HudState":
        mode = self.mode if self.mode in MODES else "idle"
        panel = self.panel
        if not isinstance(panel, int) or not (0 <= panel < PANEL_COUNT):
            panel = 0
        command = self.command if self.command in COMMANDS else ""
        return HudState(
            mode=mode,
            title=self.title[:MAX_DETAIL_CHARS],
            detail=self.detail[:MAX_DETAIL_CHARS],
            tasks=self.tasks[:MAX_TASKS],
            seq=max(0, int(self.seq)),
            ts=float(self.ts or 0.0),
            panel=panel,
            command=command,
        )


def encode_state(state: HudState) -> bytes:
    return json.dumps(asdict(state.clean()), ensure_ascii=False).encode(
        "utf-8")


def decode_state(data: bytes) -> HudState | None:
    """JSON -> HudState; basura o campos extraños -> None (honesto)."""
    try:
        blob = json.loads(bytes(data).decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(blob, dict):
        return None
    if not isinstance(blob.get("mode"), str):
        return None
    tasks = blob.get("tasks")
    if not isinstance(tasks, list):
        tasks = []
    clean_tasks: list[dict] = []
    for task in tasks[:MAX_TASKS]:
        if not isinstance(task, dict):
            continue
        clean_tasks.append({
            "title": str(task.get("title") or "")[:120],
            "when": str(task.get("when") or "")[:40],
        })
    return HudState(
        mode=str(blob.get("mode")),
        title=str(blob.get("title") or ""),
        detail=str(blob.get("detail") or ""),
        tasks=clean_tasks,
        seq=blob.get("seq") if isinstance(blob.get("seq"), int) else 0,
        ts=blob.get("ts") if isinstance(blob.get("ts"), (int, float)) else 0.0,
        panel=blob.get("panel") if isinstance(blob.get("panel"), int) else 0,
        command=str(blob.get("command") or ""),
    ).clean()


def state_from_event(kind: str, skill: str = "", detail: str = "",
                     seq: int = 0, ts: float = 0.0) -> HudState:
    """Un WorkEvent del bus -> estado del HUD (mapeo puro).

    El panel se decide aquí: los hallazgos van al panel SEÑALES (2); el
    resto alimenta el NÚCLEO (0). El REGISTRO (4) lo llena el HUD.
    """
    mode = _MODE_BY_KIND.get(kind, "idle")
    title = skill[:MAX_DETAIL_CHARS] if skill else {
        "task_done": "Tarea lista",
        "task_failed": "La tarea falló",
    }.get(kind, "")
    return HudState(mode=mode, title=title,
                    detail=(detail or "")[:MAX_DETAIL_CHARS],
                    seq=seq, ts=ts,
                    panel=2 if kind == "finding" else 0)


def format_tasks(rows, today, timezone_name: str = "America/Santiago",
                 limit: int = MAX_TASKS) -> list[dict]:
    """Filas de tareas -> próximas pendientes con etiqueta humana de fecha.

    rows: iterables con title, due_utc, status (como las tareas locales).
    Completadas fuera; vencidas primero; sin fecha al final.
    """
    from zoneinfo import ZoneInfo

    pending = [row for row in rows
               if (row["status"] if not isinstance(row, dict)
                   else row.get("status")) != "completed"]
    def due_of(row):
        raw = (row["due_utc"] if not isinstance(row, dict)
               else row.get("due_utc")) or ""
        try:
            parsed = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        except ValueError:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed

    dated = [(due_of(row), row) for row in pending]
    dated.sort(key=lambda pair: (pair[0] is None, pair[0] or datetime.max
                                 .replace(tzinfo=timezone.utc)))
    tz = ZoneInfo(timezone_name)
    out: list[dict] = []
    for due, row in dated:
        if len(out) >= max(0, limit):
            break
        title = (row["title"] if not isinstance(row, dict)
                 else row.get("title")) or ""
        when = ""
        if due is not None:
            local_day = due.astimezone(tz).date()
            if local_day == today:
                when = "Hoy"
            elif local_day == today.fromordinal(today.toordinal() + 1):
                when = "Mañana"
            else:
                when = local_day.strftime("%d %b")
        out.append({"title": str(title)[:120], "when": when})
    return out


def send_state(state: HudState, *, host: str = HUD_HOST,
               port: int = HUD_PORT) -> bool:
    """Envía el estado por UDP loopback; sin HUD escuchando, no-op."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.sendto(encode_state(state), (host, port))
        return True
    except OSError:
        return False


def panel_line(state: HudState) -> str:
    """Título+detalle de un estado -> una línea legible."""
    title, detail = state.title.strip(), state.detail.strip()
    if title and detail:
        return f"{title}: {detail}"
    return title or detail


def _clock(ts: float) -> str:
    try:
        return datetime.fromtimestamp(float(ts), timezone.utc).strftime(
            "%H:%M")
    except (OSError, OverflowError, ValueError):
        return ""


class PanelBoard:
    """Estado puro de los 5 paneles: qué hay y qué ventana tiene razón.

    Reglas de visibilidad (la razón de ser de cada ventana):
      - NÚCLEO (0): siempre.
      - MISIONES (1): mientras haya tareas pendientes que mostrar.
      - SEÑALES (2): mientras lleguen hallazgos (TTL = idle).
      - SISTEMA (3): un tiempo tras el último reporte de salud.
      - REGISTRO (4): mientras Aura no esté en reposo.
    """

    MAX_LINES = 6

    def __init__(self) -> None:
        self._lines: dict[int, list[str]] = {}
        self._updated: dict[int, float] = {}
        self._core = HudState(mode="idle", ts=0.0)
        self._active = False

    def update(self, state: HudState, now: float) -> None:
        state = state.clean()
        panel = state.panel
        self._updated[panel] = float(now)
        if panel == 0:
            self._core = state
            self._active = state.mode != "idle"
            if state.tasks:
                self._lines[1] = [
                    f"◦ {task['title']}"
                    + (f" · {task['when']}" if task.get("when") else "")
                    for task in state.tasks
                ]
                self._updated[1] = float(now)
        elif panel == 1:
            self._lines[1] = [
                f"◦ {task['title']}"
                + (f" · {task['when']}" if task.get("when") else "")
                for task in state.tasks
            ]
        elif panel == 2:
            line = panel_line(state)
            if line:
                self._lines[2] = [line] + self._lines.get(2, [])[:self
                                                                 .MAX_LINES - 1]
        elif panel == 3:
            lines = [line for line in (state.title, state.detail) if line]
            if lines:
                self._lines[3] = lines
        line = panel_line(state)
        if line:
            stamp = _clock(state.ts)
            entry = f"{stamp} · {line}" if stamp else line
            self._lines[4] = [entry] + self._lines.get(
                4, [])[:self.MAX_LINES - 1]

    def lines(self, panel: int) -> list[str]:
        return list(self._lines.get(panel, ()))

    def core(self) -> HudState:
        return self._core

    def visible(self, now: float) -> tuple[int, ...]:
        out: list[int] = [0]
        if self._lines.get(1):
            out.append(1)
        if now - self._updated.get(2, -1e9) <= FINDINGS_TTL_SECONDS \
                and self._lines.get(2):
            out.append(2)
        if now - self._updated.get(3, -1e9) <= SYSTEM_TTL_SECONDS:
            out.append(3)
        if self._active and self._lines.get(4):
            out.append(4)
        return tuple(out)


def panel_layout(count: int, screen_w: int, screen_h: int,
                 sizes: list[tuple[int, int]], *, margin: int = 24,
                 gap: int = 12) -> list[tuple[int, int]]:
    """Posiciones (x, y) de hasta 5 ventanas: una fila sobre el borde
    inferior derecho, de derecha a izquierda; si no cabe, se recorta
    contra el margen izquierdo (nunca fuera de pantalla)."""
    out: list[tuple[int, int]] = []
    x_right = screen_w - margin
    for index in range(max(0, min(count, len(sizes)))):
        width, height = sizes[index]
        x = max(margin, x_right - width)
        y = max(margin, screen_h - margin - height)
        out.append((x, y))
        x_right = x - gap
    return out
