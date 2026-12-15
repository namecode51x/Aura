"""Mensajes a tu Telegram vía el Bot API (canal saliente, nada más).

Reglas honestas:
    - Solo ENVÍA texto a un chat de Telegram. No lee mensajes entrantes, no
      sube archivos locales (eso sería un canal de exfiltración) y no abre
      enlaces por ti.
    - El token del bot vive en Credential Manager como clave `telegram`; el
      chat destino sale de settings (`telegram_chat_id`) o del argumento
      explícito. Nada de esto viaja al LLM ni al historial.
    - Enviar a alguien es comunicación externa: riesgo 2, confirmación
      escrita siempre.
"""

from __future__ import annotations

import requests

from aura.skill_registry import SkillContext, SkillResult

API_BASE = "https://api.telegram.org"
REQUEST_TIMEOUT = 15
MAX_MESSAGE_CHARS = 4000


class TelegramError(RuntimeError):
    """Fallo esperado, listo para el usuario."""


def _token(secrets) -> str:
    if secrets is None:
        raise TelegramError("No tengo acceso al almacén de claves.")
    try:
        token = secrets.get_key("telegram")
    except Exception as exc:
        raise TelegramError(
            "No pude leer la clave de Telegram del Credential Manager.") from exc
    if not token:
        raise TelegramError(
            "Falta el token del bot: escríbeme «guarda la clave de "
            "telegram <token del BotFather>».")
    return token


def _chat_id(arguments: dict, settings) -> str:
    chat_id = str(arguments.get("chat_id") or "").strip()
    if chat_id:
        return chat_id
    if settings is not None:
        try:
            chat_id = str(settings.get("telegram_chat_id") or "").strip()
        except Exception:
            chat_id = ""
    if not chat_id:
        raise TelegramError(
            "Falta el chat de destino: configura «telegram_chat_id» en "
            "ajustes (escríbele a tu bot y revisa su user_json) o pásame "
            "el chat_id.")
    return chat_id


def _api(session, method: str, token: str, payload: dict) -> dict:
    url = f"{API_BASE}/bot{token}/{method}"
    try:
        response = session.post(url, json=payload, timeout=REQUEST_TIMEOUT)
    except Exception as exc:
        raise TelegramError(f"No pude conectar con Telegram ({exc}).") from exc
    try:
        data = response.json()
    except Exception:
        data = {}
    if response.status_code == 401:
        raise TelegramError("El token de Telegram no es válido.")
    if response.status_code == 403:
        raise TelegramError(
            "Telegram rechazó el envío: el bot no puede escribirle a ese "
            "chat (¿te escribió primero al bot?).")
    if response.status_code >= 400 or not isinstance(data, dict) \
            or data.get("ok") is not True:
        detail = ""
        if isinstance(data, dict):
            detail = str(data.get("description") or "")[:200]
        raise TelegramError(
            f"Telegram rechazó la operación: {detail or response.status_code}.")
    return data


def execute(arguments: dict, context: SkillContext) -> SkillResult:
    if context.cancel_event.is_set():
        return SkillResult(False, [], "Acción cancelada.", "cancelled")
    action = str(arguments.get("action") or "send").strip().lower()
    try:
        token = _token(context.data.get("secrets"))
        session = context.data.get("http_session") or requests
        if action == "me":
            data = _api(session, "getMe", token, {})
            bot = data.get("result") or {}
            username = str(bot.get("username") or "?")
            return SkillResult(
                True, [f"- bot: @{username}"],
                f"Tu bot de Telegram es @{username} y su token funciona.",
                verified=True)
        if action == "send":
            text = str(arguments.get("text") or "").strip()
            if not text:
                return SkillResult(False, [], "Falta el texto a enviar.",
                                   "missing_text")
            if len(text) > MAX_MESSAGE_CHARS:
                return SkillResult(
                    False, [],
                    f"El mensaje es muy largo (máximo {MAX_MESSAGE_CHARS} "
                    "caracteres).", "text_too_long")
            chat_id = _chat_id(arguments, context.data.get("settings"))
            data = _api(session, "sendMessage", token,
                        {"chat_id": chat_id, "text": text})
            message_id = ((data.get("result") or {}).get("message_id"))
            evidence = [f"- enviado a chat {chat_id}"]
            if message_id is not None:
                evidence.append(f"- message_id: {message_id}")
            return SkillResult(
                True, evidence,
                f"Mensaje enviado a tu Telegram (chat {chat_id}). "
                "Verificado por Telegram.",
                verified=True)
        return SkillResult(False, [],
                           "Acción no soportada: usa me o send.",
                           "invalid_action")
    except TelegramError as exc:
        return SkillResult(False, [], str(exc), "telegram_error")
