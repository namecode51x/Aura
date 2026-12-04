"""Memoria corta de la conversación: ventana activa de turnos recientes en RAM.

Guarda los últimos intercambios de la sesión (y los restaurados recientes al
arrancar) para inyectarlos como turnos previos al modelo.

Reglas:
    - Nada se persiste desde aquí directamente: `aura.db` guarda la evidencia
      cruda y el resumen rodante de la sesión.
    - Se recorta por cantidad de turnos Y por caracteres, con un presupuesto
      amplio para mantener hilos largos sin saturar el prompt.
    - El historial que se envía siempre empieza con un turno del usuario:
      varios proveedores rechazan arrancar con 'assistant'.
"""

from __future__ import annotations

import threading
from collections import deque

MAX_MESSAGE_CHARS = 2000
MAX_HISTORY_CHARS = 14000
DEFAULT_TURNS = 20


def _clean_multiline(text: str) -> str:
    """Normaliza espacios por línea preservando saltos de línea útiles."""
    lines = [" ".join(line.split()) for line in (text or "").splitlines()]
    compact: list[str] = []
    for line in lines:
        if line:
            compact.append(line)
        elif compact and compact[-1] != "":
            compact.append("")
    while compact and compact[-1] == "":
        compact.pop()
    return "\n".join(compact)


class ConversationMemory:
    """Ventana deslizante de los últimos mensajes de la charla."""

    def __init__(self, max_turns: int = DEFAULT_TURNS,
                 max_message_chars: int = MAX_MESSAGE_CHARS,
                 max_history_chars: int = MAX_HISTORY_CHARS) -> None:
        self._lock = threading.Lock()
        self._max_items = max(1, max_turns) * 2
        self._messages: deque[dict] = deque()
        self._evicted: deque[dict] = deque(maxlen=60)
        self._max_message_chars = max(1, max_message_chars)
        self._max_history_chars = max(1, max_history_chars)

    # -- escritura ----------------------------------------------------------
    def add_user(self, text: str) -> None:
        self._add("user", text)

    def add_assistant(self, text: str) -> None:
        self._add("assistant", text)

    def add_exchange(self, user_text: str, assistant_text: str) -> None:
        self.add_user(user_text)
        self.add_assistant(assistant_text)

    def update_last_assistant(self, text: str) -> bool:
        """Reemplaza el último turno 'assistant' si existe (ej. resultado real)."""
        clean = _clean_multiline(text)
        if not clean:
            return False
        if len(clean) > self._max_message_chars:
            clean = clean[:self._max_message_chars - 1].rstrip() + "…"
        with self._lock:
            for item in reversed(self._messages):
                if item.get("role") == "assistant" and not item.get("persisted"):
                    item["content"] = clean
                    return True
        return False

    def restore(self, messages: list[dict]) -> None:
        """Restore persisted turns through the same bounds as live messages."""
        for item in messages:
            if not isinstance(item, dict):
                continue
            role = item.get("role")
            if role in ("user", "assistant"):
                self._add(role, str(item.get("content") or ""),
                          persisted=True)

    def _add(self, role: str, text: str, *, persisted: bool = False) -> None:
        clean = _clean_multiline(text)
        if not clean:
            return
        if len(clean) > self._max_message_chars:
            clean = clean[:self._max_message_chars - 1].rstrip() + "…"
        with self._lock:
            item = {"role": role, "content": clean}
            if persisted:
                item["persisted"] = True
            self._messages.append(item)
            while len(self._messages) > self._max_items:
                dropped = self._messages.popleft()
                if not dropped.get("persisted"):
                    self._evicted.append(dict(dropped))

    def pop_evicted(self) -> list[dict]:
        """Devuelve y limpia los turnos expulsados recientemente de la ventana."""
        with self._lock:
            items = list(self._evicted)
            self._evicted.clear()
            return items

    def clear(self) -> None:
        with self._lock:
            self._messages.clear()
            self._evicted.clear()

    def configure(self, *, max_turns: int | None = None,
                  max_message_chars: int | None = None,
                  max_history_chars: int | None = None) -> None:
        """Actualiza los topes de la ventana activa sin perder turnos."""
        with self._lock:
            if max_turns is not None:
                self._max_items = max(1, int(max_turns)) * 2
                while len(self._messages) > self._max_items:
                    dropped = self._messages.popleft()
                    if not dropped.get("persisted"):
                        self._evicted.append(dict(dropped))
            if max_message_chars is not None:
                self._max_message_chars = max(1, int(max_message_chars))
            if max_history_chars is not None:
                self._max_history_chars = max(1, int(max_history_chars))

    # -- lectura ------------------------------------------------------------
    def messages(self) -> list[dict]:
        """Turnos listos para el prompt (copia, recortada, empieza en user)."""
        with self._lock:
            items = list(self._messages)
        kept: list[dict] = []
        total = 0
        for item in reversed(items):
            total += len(item["content"])
            if kept and total > self._max_history_chars:
                break
            kept.append(dict(item))
        kept.reverse()
        while kept and kept[0]["role"] != "user":
            kept.pop(0)
        return kept

    def __len__(self) -> int:
        with self._lock:
            return len(self._messages)
