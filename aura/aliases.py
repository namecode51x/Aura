"""Explicit, local aliases used by Aura's platform resolvers."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass

from aura.launcher import normalize
from aura.prompt import strip_wake_prefix

SERVICES = ("any", "twitch", "kick", "youtube", "tiktok", "spotify")
MAX_ALIAS_LENGTH = 80
MAX_TARGET_LENGTH = 120

_WHEN_MEANING_RE = re.compile(
    r"^(?:cuando\s+diga|si\s+digo)\s+(.+?)\s+"
    r"(?:me\s+refiero\s+a|quiero\s+decir)\s+(.+?)\s*[.!?]*$",
    re.IGNORECASE)
_FAVORITE_RE = re.compile(
    r"^guarda(?:me)?\s+a\s+(.+?)\s+como\s+(?:mi\s+)?"
    r"(streamer|youtuber|creador(?:\s+de\s+tiktok)?)\s+favorito"
    r"\s*[.!?]*$", re.IGNORECASE)
_LIST_RE = re.compile(
    r"^(?:mis\s+alias|lista(?:me)?\s+(?:mis\s+)?alias|"
    r"muestra(?:me)?\s+(?:mis\s+)?alias|que\s+alias\s+tengo)"
    r"\s*[.!?]*$", re.IGNORECASE)
_DELETE_RE = re.compile(
    r"^(?:borra|elimina|olvida|quita)(?:\s+el|\s+mi)?\s+alias\s+"
    r"(.+?)\s*[.!?]*$", re.IGNORECASE)
_SERVICE_SCOPE_RE = re.compile(
    r"^(?:de|para)\s+(twitch|kick|youtube|tiktok|spotify)\s+(.+)$",
    re.IGNORECASE)


@dataclass(frozen=True)
class AliasCommand:
    action: str
    alias: str = ""
    target: str = ""
    service: str = "any"


def _clean_phrase(value: str) -> str:
    value = (value or "").strip().strip(" \t\r\n.,;:!?¿¡")
    if len(value) >= 2 and value[0] in "\"'“‘«" \
            and value[-1] in "\"'”’»":
        value = value[1:-1].strip()
    return " ".join(value.split())


def _valid_phrase(value: str, limit: int) -> str:
    value = _clean_phrase(value)
    if not value or len(value) > limit or any(ord(char) < 32 for char in value):
        return ""
    return value


def parse_command(text: str) -> AliasCommand | None:
    """Parse explicit alias save/list/delete commands; never infer aliases."""
    raw = strip_wake_prefix((text or "").strip()).strip()
    if not raw:
        return None
    if _LIST_RE.fullmatch(normalize(raw)):
        return AliasCommand("list")

    match = _WHEN_MEANING_RE.fullmatch(raw)
    if match:
        alias = _valid_phrase(match.group(1), MAX_ALIAS_LENGTH)
        target = _valid_phrase(match.group(2), MAX_TARGET_LENGTH)
        if alias and target:
            scope = _SERVICE_SCOPE_RE.fullmatch(alias)
            service = "any"
            if scope:
                service = scope.group(1).casefold()
                alias = _valid_phrase(scope.group(2), MAX_ALIAS_LENGTH)
            if alias:
                return AliasCommand("set", alias, target, service)

    match = _FAVORITE_RE.fullmatch(raw)
    if match:
        target = _valid_phrase(match.group(1), MAX_TARGET_LENGTH)
        favorite = normalize(match.group(2))
        if target:
            if favorite == "streamer":
                alias, service = "streamer favorito", "twitch"
            elif favorite == "youtuber":
                alias, service = "youtuber favorito", "youtube"
            else:
                alias, service = "creador favorito", "tiktok"
            return AliasCommand("set", alias, target, service)

    match = _DELETE_RE.fullmatch(raw)
    if match:
        value = _valid_phrase(match.group(1), MAX_ALIAS_LENGTH + 20)
        if not value:
            return None
        scope = _SERVICE_SCOPE_RE.fullmatch(value)
        if scope:
            service = scope.group(1).casefold()
            alias = _valid_phrase(scope.group(2), MAX_ALIAS_LENGTH)
            if alias:
                return AliasCommand("delete", alias=alias, service=service)
        return AliasCommand("delete", alias=value)
    return None


class AliasStore:
    """SQLite-backed explicit aliases. Service-specific aliases outrank global."""

    def __init__(self, db) -> None:
        self.db = db

    @staticmethod
    def _validate(alias: str, target: str, service: str) -> tuple[str, str, str]:
        alias = _valid_phrase(alias, MAX_ALIAS_LENGTH)
        target = _valid_phrase(target, MAX_TARGET_LENGTH)
        service = (service or "any").strip().casefold()
        if not alias or not target:
            raise ValueError("El alias y su destino deben tener texto válido.")
        if normalize(alias) == normalize(target):
            raise ValueError("El alias y el destino no pueden ser iguales.")
        if service not in SERVICES:
            raise ValueError("Ese servicio no está disponible para alias.")
        return alias, target, service

    def set(self, alias: str, target: str, service: str = "any") -> bool:
        """Create/update an alias; return True when a mapping changed."""
        alias, target, service = self._validate(alias, target, service)
        alias_key = normalize(alias)
        row = self.db.query_one(
            "SELECT target FROM user_aliases WHERE service=? AND alias_key=?",
            (service, alias_key))
        if row is not None and row["target"] == target:
            return False
        now = time.time()
        self.db.execute(
            "INSERT INTO user_aliases "
            "(alias_key, alias, target, service, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(service, alias_key) DO UPDATE SET "
            "alias=excluded.alias, target=excluded.target, "
            "updated_at=excluded.updated_at",
            (alias_key, alias, target, service, now, now))
        return True

    def resolve(self, name: str, service: str) -> str | None:
        """Resolve exact aliases only, preferring a service-specific mapping."""
        key = normalize((name or "").strip())
        if not key:
            return None
        if service not in SERVICES:
            raise ValueError("Ese servicio no está disponible para alias.")
        rows = self.db.query(
            "SELECT target FROM user_aliases WHERE alias_key=? "
            "AND service IN (?, 'any') ORDER BY CASE WHEN service=? "
            "THEN 0 ELSE 1 END LIMIT 1",
            (key, service, service))
        return str(rows[0]["target"]) if rows else None

    def list(self) -> list[dict[str, str]]:
        rows = self.db.query(
            "SELECT alias, target, service FROM user_aliases "
            "ORDER BY service, alias_key")
        return [{"alias": str(row["alias"]),
                 "target": str(row["target"]),
                 "service": str(row["service"])} for row in rows]

    def delete(self, alias: str, service: str = "any") -> bool:
        alias = _valid_phrase(alias, MAX_ALIAS_LENGTH)
        service = (service or "any").strip().casefold()
        if not alias or service not in SERVICES:
            raise ValueError("El alias o el servicio no son válidos.")
        params = ((normalize(alias),) if service == "any"
                  else (normalize(alias), service))
        where = "alias_key=?" if service == "any" \
            else "alias_key=? AND service=?"
        if self.db.query_one(
                "SELECT id FROM user_aliases WHERE " + where + " LIMIT 1",
                params) is None:
            return False
        self.db.execute("DELETE FROM user_aliases WHERE " + where, params)
        return True
