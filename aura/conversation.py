"""Memoria corta de la conversación: los últimos turnos, solo en RAM.

El cerebro recibía únicamente el mensaje actual, así que "¿y eso?", "hazlo
otra vez" o "ciérralo" llegaban sin contexto y Aura sonaba a amnesia. Esta
memoria guarda los últimos intercambios de la sesión y se inyecta como turnos
previos al modelo.

Reglas:
    - Nada se persiste en disco: al cerrar Aura, se va.
    - Se recorta por cantidad de turnos Y por caracteres, para no inflar el
      prompt (el cerebro es la parte lenta).
    - El historial que se envía siempre empieza con un turno del usuario:
      varios proveedores rechazan arrancar con 'assistant'.
"""

from __future__ import annotations

import threading
from collections import deque

MAX_MESSAGE_CHARS = 600
MAX_HISTORY_CHARS = 2400
DEFAULT_TURNS = 6


class ConversationMemory:
    """Ventana deslizante de los últimos mensajes de la charla."""

    def __init__(self, max_turns: int = DEFAULT_TURNS,
                 max_message_chars: int = MAX_MESSAGE_CHARS,
                 max_history_chars: int = MAX_HISTORY_CHARS) -> None:
        self._lock = threading.Lock()
        self._messages: deque[dict] = deque(maxlen=max(1, max_turns) * 2)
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
        clean = " ".join((text or "").split())
        if not clean:
            return
        if len(clean) > self._max_message_chars:
            clean = clean[:self._max_message_chars - 1].rstrip() + "…"
        with self._lock:
            item = {"role": role, "content": clean}
            if persisted:
                item["persisted"] = True
            self._messages.append(item)

    def clear(self) -> None:
        with self._lock:
            self._messages.clear()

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
