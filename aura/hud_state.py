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

MODES = ("idle", "listening", "thinking", "working", "result", "error")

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

    def clean(self) -> "HudState":
        mode = self.mode if self.mode in MODES else "idle"
        return HudState(
            mode=mode,
            title=self.title[:MAX_DETAIL_CHARS],
            detail=self.detail[:MAX_DETAIL_CHARS],
            tasks=self.tasks[:MAX_TASKS],
            seq=max(0, int(self.seq)),
            ts=float(self.ts or 0.0),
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
    ).clean()


def state_from_event(kind: str, skill: str = "", detail: str = "",
                     seq: int = 0, ts: float = 0.0) -> HudState:
    """Un WorkEvent del bus -> estado del HUD (mapeo puro)."""
    mode = _MODE_BY_KIND.get(kind, "idle")
    title = skill[:MAX_DETAIL_CHARS] if skill else {
        "task_done": "Tarea lista",
        "task_failed": "La tarea falló",
    }.get(kind, "")
    return HudState(mode=mode, title=title,
                    detail=(detail or "")[:MAX_DETAIL_CHARS],
                    seq=seq, ts=ts)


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
