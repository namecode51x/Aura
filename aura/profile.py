"""Validated local user profile and deterministic chat commands."""

from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from aura import memory

log = logging.getLogger("aura.profile")

PROFILE_DEFAULTS: dict[str, Any] = {
    "name": "Justin",
    "address_style": "mixed",
    "formality": 4,
    "humor": 0,
    "proactivity": 2,
    "response_length": "normal",
    "quiet_hours_enabled": True,
    "quiet_hours_start": "22:30",
    "quiet_hours_end": "07:30",
    "personality_enabled": True,
    "private_apps": [],
}

_ADDRESS_STYLES = frozenset({"sir", "sir_name", "mixed", "name"})
_RESPONSE_LENGTHS = frozenset({"very_brief", "normal", "detailed"})
_TIME_RE = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")
_NAME_RE = re.compile(r"[\w .'-]{0,80}", re.UNICODE)
_NAME_INSTRUCTION_RE = re.compile(
    r"\b(?:ignore|ignora|previous|previas?|instructions?|instrucciones?|"
    r"system|sistema|prompt|personalidad|override|reveal|revela|"
    r"assistant|asistente|obey|obedece|forget|olvida)\b|"
    r"\bact\s+as\b|\b(?:cambia|change)\s+(?:de\s+)?(?:rol|personalidad)\b",
    re.IGNORECASE,
)
_QUIET_RANGE_RE = re.compile(
    r"^\s*(\d{1,2}:\d{2})\s*(?:-|a|hasta|to)\s*(\d{1,2}:\d{2})\s*$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ProfileCommand:
    action: str
    key: str = ""
    value: Any = None


def _normalized(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(char for char in decomposed
                   if not unicodedata.combining(char)).strip()


def validate_profile_value(key: str, value: Any) -> Any:
    if key not in PROFILE_DEFAULTS:
        raise ValueError("Ese campo no pertenece al perfil.")
    if key == "name":
        if not isinstance(value, str):
            raise ValueError("El nombre debe ser texto.")
        name = value.strip()
        if len(name) > 80 or not _NAME_RE.fullmatch(name):
            raise ValueError("Use un nombre de hasta 80 caracteres.")
        if (memory.is_sensitive_content(name)
                or _NAME_INSTRUCTION_RE.search(name)):
            raise ValueError(
                "El perfil solo admite un nombre, no credenciales ni "
                "instrucciones.")
        return name
    if key == "private_apps":
        if not isinstance(value, list) or len(value) > 40:
            raise ValueError("La lista privada admite hasta 40 apps.")
        apps = []
        seen = set()
        for item in value:
            if not isinstance(item, str):
                raise ValueError("Cada app privada debe ser texto.")
            name = unicodedata.normalize("NFC", item).strip()
            if (not name or len(name) > 80
                    or any(ord(char) < 32 for char in name)):
                raise ValueError("Cada app privada debe tener 1–80 caracteres.")
            key_name = name.casefold()
            if key_name not in seen:
                apps.append(name)
                seen.add(key_name)
        return apps
    if key == "address_style":
        if not isinstance(value, str) or value not in _ADDRESS_STYLES:
            raise ValueError(
                "El trato debe ser señor, señor y nombre, mixto o nombre.")
        return value
    if key in ("formality", "humor", "proactivity"):
        if type(value) is not int:
            raise ValueError("El nivel debe ser un número entero.")
        if key == "formality":
            low, high = 1, 5
        elif key == "proactivity":
            low, high = 0, 4
        else:
            low, high = 0, 5
        if not low <= value <= high:
            upper = "4" if key == "proactivity" else str(high)
            raise ValueError(
                f"El nivel debe estar entre {low} y {upper}.")
        return value
    if key == "response_length":
        if not isinstance(value, str) or value not in _RESPONSE_LENGTHS:
            raise ValueError(
                "La longitud debe ser muy breve, normal o detallada.")
        return value
    if key == "quiet_hours_enabled":
        if type(value) is not bool:
            raise ValueError(
                "El horario silencioso debe estar activado o desactivado.")
        return value
    if key in ("quiet_hours_start", "quiet_hours_end"):
        if not isinstance(value, str) or not _TIME_RE.fullmatch(value):
            raise ValueError("La hora debe tener formato HH:MM.")
        return value
    if key == "personality_enabled":
        if type(value) is not bool:
            raise ValueError(
                "La personalidad debe estar activada o desactivada.")
        return value
    raise ValueError("Ese campo no se puede editar.")


class ProfileStore:
    """SQLite-backed profile; fields are structured, never prompt text."""

    def __init__(self, database, *, legacy_name: str | None = None,
                 legacy_quiet_hours: dict | None = None) -> None:
        self.db = database
        stored = self.db.profile_values()
        values = dict(PROFILE_DEFAULTS)
        if not stored:
            if isinstance(legacy_name, str) and legacy_name.strip():
                try:
                    values["name"] = validate_profile_value(
                        "name", legacy_name)
                except ValueError:
                    log.warning("nombre heredado invalido; no se migro")
            if isinstance(legacy_quiet_hours, dict):
                enabled = legacy_quiet_hours.get("enabled", True)
                if type(enabled) is bool:
                    values["quiet_hours_enabled"] = enabled
                for target, source in (
                        ("quiet_hours_start", "start"),
                        ("quiet_hours_end", "end")):
                    if source in legacy_quiet_hours:
                        try:
                            values[target] = validate_profile_value(
                                target, legacy_quiet_hours[source])
                        except ValueError:
                            log.warning(
                                "hora silenciosa heredada invalida (%s); "
                                "se conserva el valor predeterminado", source)
        else:
            values.update(stored)
        normalized = {
            key: validate_profile_value(key, values[key])
            for key in PROFILE_DEFAULTS
        }
        if not stored or normalized != stored:
            self.db.profile_replace(normalized)

    def get(self) -> dict[str, Any]:
        values = dict(PROFILE_DEFAULTS)
        values.update(self.db.profile_values())
        return {
            key: validate_profile_value(key, value)
            for key, value in values.items()
        }

    def prompt_values(self, local_time: datetime | None = None) -> dict[str, Any]:
        values = self.get()
        if self._in_quiet_hours(values, local_time):
            values["proactivity"] = 0
        return values

    def in_quiet_hours(self, local_time: datetime | None = None) -> bool:
        return self._in_quiet_hours(self.get(), local_time)

    @staticmethod
    def _in_quiet_hours(values: dict[str, Any],
                        local_time: datetime | None = None) -> bool:
        if not values["quiet_hours_enabled"]:
            return False
        current = local_time or datetime.now()
        start_hour, start_minute = map(
            int, values["quiet_hours_start"].split(":"))
        end_hour, end_minute = map(
            int, values["quiet_hours_end"].split(":"))
        current_minutes = current.hour * 60 + current.minute
        start = start_hour * 60 + start_minute
        end = end_hour * 60 + end_minute
        if start == end:
            return False
        if start < end:
            return start <= current_minutes < end
        return current_minutes >= start or current_minutes < end

    def update(self, key: str, value: Any) -> dict[str, Any]:
        return self.update_many({key: value})

    def update_many(self, changes: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(changes, dict) or not changes:
            raise ValueError("Indique al menos un campo del perfil.")
        validated = {
            key: validate_profile_value(key, value)
            for key, value in changes.items()
        }
        self.db.profile_update(validated)
        return self.get()

    def add_private_app(self, app_name: str) -> list[str]:
        current = self.get()["private_apps"]
        updated = validate_profile_value(
            "private_apps", [*current, app_name])
        self.db.profile_update({"private_apps": updated})
        return updated

    def remove_private_app(self, app_name: str) -> list[str]:
        target = str(app_name or "").strip().casefold()
        current = self.get()["private_apps"]
        updated = [name for name in current
                   if name.casefold() != target]
        self.db.profile_update({"private_apps": updated})
        return updated

    def reset(self) -> dict[str, Any]:
        self.db.profile_replace(PROFILE_DEFAULTS)
        return self.get()


def parse_command(raw: str) -> ProfileCommand | None:
    """Recognize only explicit profile commands; ordinary chat stays untouched."""
    original = (raw or "").strip()
    normalized = _normalized(original).rstrip(".!?")
    if normalized in {
        "perfil", "mi perfil", "muestra mi perfil", "ver mi perfil",
        "show my profile", "my profile", "profile",
    }:
        return ProfileCommand("show")
    if normalized in {
        "restablece perfil", "restablecer perfil", "restablece mi perfil",
        "restablecer mi perfil", "reinicia perfil", "reset profile",
        "reset my profile",
    }:
        return ProfileCommand("reset")
    if normalized in {
        "olvida mi nombre", "borra mi nombre", "elimina mi nombre",
        "forget my name", "delete my name",
    }:
        return ProfileCommand("update", "name", "")

    name_match = re.fullmatch(
        r"(?:me llamo|mi nombre es|ll[aá]mame|my name is|call me)\s+(.+)",
        original, re.IGNORECASE)
    if name_match:
        return ProfileCommand("update", "name",
                              name_match.group(1).strip(" \t.!?"))

    match = re.fullmatch(
        r"(?:perfil|profile)\s+([a-zA-Z_]+)\s*(?:=|:)?\s*(.*?)\s*",
        original, re.IGNORECASE)
    if not match:
        return None
    field = _normalized(match.group(1))
    value = match.group(2).strip()
    aliases = {
        "nombre": "name", "name": "name",
        "trato": "address_style", "address": "address_style",
        "address_style": "address_style",
        "formalidad": "formality", "formality": "formality",
        "humor": "humor", "sarcasmo": "humor",
        "proactividad": "proactivity", "proactivity": "proactivity",
        "longitud": "response_length", "response_length": "response_length",
        "silencio": "quiet_hours", "quiet_hours": "quiet_hours",
        "personalidad": "personality_enabled",
        "personality": "personality_enabled",
    }
    key = aliases.get(field)
    if key is None:
        return ProfileCommand("invalid", field)
    if not value:
        return ProfileCommand("show")

    if key == "name":
        return ProfileCommand("update", key, value)
    normalized_value = _normalized(value)
    if key == "address_style":
        address = {
            "senor": "sir", "sir": "sir",
            "senor nombre": "sir_name", "senor y nombre": "sir_name",
            "senor + nombre": "sir_name", "sir name": "sir_name",
            "sir_name": "sir_name", "senor justin": "sir_name",
            "mixto": "mixed", "mixed": "mixed",
            "senor / senor justin": "mixed",
            "senor y senor justin": "mixed",
            "nombre": "name", "solo nombre": "name", "name": "name",
        }
        result = address.get(normalized_value)
        return (ProfileCommand("update", key, result) if result
                else ProfileCommand("invalid", field))
    if key in ("formality", "humor", "proactivity"):
        number_match = re.fullmatch(
            r"\s*(\d+)(?:\s*(?:de|/)\s*\d+)?\s*", value)
        if number_match is None:
            return ProfileCommand("invalid", field)
        number = int(number_match.group(1))
        return ProfileCommand("update", key, number)
    if key == "response_length":
        length = {
            "muy breve": "very_brief", "very brief": "very_brief",
            "breve": "very_brief", "normal": "normal",
            "detallada": "detailed", "detallado": "detailed",
            "detailed": "detailed",
        }.get(normalized_value)
        return (ProfileCommand("update", key, length) if length
                else ProfileCommand("invalid", field))
    if key == "personality_enabled":
        enabled = {
            "activada": True, "activado": True, "on": True, "si": True,
            "desactivada": False, "desactivado": False, "off": False,
            "no": False,
        }.get(normalized_value)
        return (ProfileCommand("update", key, enabled)
                if enabled is not None else ProfileCommand("invalid", field))
    if key == "quiet_hours":
        if normalized_value in {"apagado", "desactivado", "off"}:
            return ProfileCommand("update", "quiet_hours_enabled", False)
        if normalized_value in {"activado", "on"}:
            return ProfileCommand("update", "quiet_hours_enabled", True)
        quiet_match = _QUIET_RANGE_RE.fullmatch(value)
        if quiet_match:
            start, end = quiet_match.groups()
            return ProfileCommand(
                "update_many", value={
                    "quiet_hours_enabled": True,
                    "quiet_hours_start": start,
                    "quiet_hours_end": end,
                })
    return ProfileCommand("invalid", field)
