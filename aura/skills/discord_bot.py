"""Official Discord bot operations via the HTTP API and Credential Manager.

This skill is intentionally narrow and safe: it never touches a user token, only
uses a bot token stored in Windows Credential Manager and works with guilds and
channels explicitly chosen by the user.
"""

from __future__ import annotations

import json
import os
from typing import Any

import requests

from aura.secrets import SecretStore
from aura.skill_registry import SkillContext, SkillResult

_DISCORD_API = "https://discord.com/api/v10"


def _token() -> str:
    token = SecretStore().get_key("discord")
    if not token:
        raise ValueError(
            "Falta el token de bot de Discord en Credential Manager. "
            "Guárdalo como provider='discord'."
        )
    return token


def _api(method: str, path: str, token: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    headers = {
        "Authorization": f"Bot {token}",
        "Content-Type": "application/json",
    }
    response = requests.request(
        method,
        f"{_DISCORD_API}{path}",
        headers=headers,
        json=payload,
        timeout=15,
    )
    if response.status_code in (401, 403):
        raise ValueError("El bot de Discord no tiene permisos válidos para ese servidor o canal.")
    if response.status_code == 404:
        raise ValueError("No encontré ese servidor o canal en Discord.")
    if response.status_code >= 400:
        try:
            data = response.json()
        except ValueError:
            data = {}
        detail = data.get("message") if isinstance(data, dict) else None
        if not detail:
            detail = response.text[:200]
        raise ValueError(f"Discord API rechazó la operación: {detail}")
    if not response.content:
        return {}
    try:
        return response.json()
    except ValueError:
        return {"raw": response.text}


def _guild_channels(server_id: str, token: str) -> list[dict[str, str]]:
    payload = _api("GET", f"/guilds/{server_id}/channels", token)
    if not isinstance(payload, list):
        return []
    channels: list[dict[str, str]] = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        channel_type = item.get("type")
        if channel_type not in (0, 5):
            continue
        channels.append({
            "id": str(item.get("id", "")),
            "name": str(item.get("name", "sin nombre")),
            "type": "text" if channel_type == 0 else "announcement",
        })
    return sorted(channels, key=lambda entry: entry["name"].lower())


def _channel_messages(channel_id: str, limit: int, token: str) -> list[dict[str, Any]]:
    payload = _api("GET", f"/channels/{channel_id}/messages?limit={max(1, min(50, int(limit)))}", token)
    if not isinstance(payload, list):
        return []
    messages: list[dict[str, Any]] = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        content = str(item.get("content") or "")
        author = item.get("author") or {}
        messages.append({
            "id": str(item.get("id", "")),
            "author": str((author.get("username") or author.get("global_name") or "usuario")),
            "content": content,
            "created_at": str(item.get("timestamp") or ""),
        })
    return messages


def execute(arguments: dict, context: SkillContext) -> SkillResult:
    if context.cancel_event.is_set():
        return SkillResult(False, [], "Acción cancelada.", "cancelled")
    action = str(arguments.get("action") or "status").strip().lower()
    try:
        token = _token()
    except ValueError as exc:
        return SkillResult(False, [], str(exc), "discord_token_missing")

    if action == "status":
        return SkillResult(
            True,
            ["token_present=true"],
            "El bot de Discord está configurado y usa un token del bot en Credential Manager; solo se leen o escriben canales explícitos.",
            verified=True,
        )

    if action == "open_app":
        try:
            if hasattr(os, "startfile"):
                os.startfile("discord://")
            else:
                return SkillResult(False, [], "Apertura de Discord no está disponible en este sistema.", "unsupported_platform")
        except OSError as exc:
            return SkillResult(False, [], f"No pude abrir la app de Discord: {exc}", "open_failed")
        return SkillResult(True, ["target=discord://"], "Abriendo la aplicación oficial de Discord.", verified=True)

    if action == "list_channels":
        server_id = str(arguments.get("server_id") or "").strip()
        if not server_id:
            return SkillResult(False, [], "Falta el identificador del servidor de Discord.", "missing_server_id")
        channels = _guild_channels(server_id, token)
        summary = "Canales disponibles:\n" + "\n".join(f"- {item['name']} ({item['id']})" for item in channels) if channels else "No encontré canales de texto en ese servidor o el bot no tiene acceso."
        return SkillResult(True, [json.dumps(channels, ensure_ascii=False)], summary, verified=True)

    if action == "read_messages":
        channel_id = str(arguments.get("channel_id") or "").strip()
        if not channel_id:
            return SkillResult(False, [], "Falta el identificador del canal de Discord.", "missing_channel_id")
        limit = int(arguments.get("limit") or 10)
        messages = _channel_messages(channel_id, limit, token)
        if not messages:
            return SkillResult(False, [], "No encontré mensajes recientes en ese canal o el bot no tiene acceso.", "no_messages")
        lines = [f"[{entry['author']}]: {entry['content'][:200]}" for entry in messages]
        return SkillResult(True, [json.dumps(messages, ensure_ascii=False)], "Mensajes recientes:\n" + "\n".join(lines), verified=True)

    if action == "send_message":
        channel_id = str(arguments.get("channel_id") or "").strip()
        message = str(arguments.get("message") or "").strip()
        if not channel_id:
            return SkillResult(False, [], "Falta el identificador del canal de Discord.", "missing_channel_id")
        if not message:
            return SkillResult(False, [], "Falta el texto del mensaje a enviar.", "missing_message")
        payload = {"content": message[:2000]}
        result = _api("POST", f"/channels/{channel_id}/messages", token, payload)
        channel_name = str(result.get("channel_id") or channel_id)
        return SkillResult(
            True,
            [json.dumps({"channel_id": channel_name, "message_id": result.get("id")}, ensure_ascii=False)],
            f"Mensaje enviado al canal {channel_name} con el bot oficial de Discord.",
            verified=True,
        )

    return SkillResult(False, [], "Acción no soportada. Usa status, open_app, list_channels, read_messages o send_message.", "unsupported_action")
