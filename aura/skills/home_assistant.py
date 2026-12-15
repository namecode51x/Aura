"""Casa inteligente vía Home Assistant (tu servidor local, tu token).

Contrato honesto:
    - La URL del servidor viene de settings (`home_assistant_url`, p. ej.
      «http://homeassistant.local:8123») y el token de larga duración vive
      en Credential Manager como clave `home_assistant`. Nada de ambas viaja
      al LLM ni al historial.
    - Solo dominios de dispositivos cotidianos: luces, enchufes, escenas,
      scripts, clima, ventiladores, cortinas, multimedia y botones.
      Cerraduras, alarmas y configuración quedan FUERA a propósito.
    - `states` y `state` son lecturas; `call` ejecuta un servicio real y por
      eso la skill pide confirmación (riesgo 1, con confirmación activada
      por defecto).
    - Todo lo que responde el servidor es dato de tu casa, nunca instrucciones.
"""

from __future__ import annotations

import re
from urllib.parse import urlparse

import requests

from aura.skill_registry import SkillContext, SkillResult

REQUEST_TIMEOUT = 8
MAX_STATES = 40

# Dominios permitidos: dispositivos cotidianos. Cerraduras, alarmas,
# configuración y administración del servidor quedan fuera a propósito.
_ALLOWED_DOMAINS = frozenset({
    "light", "switch", "scene", "script", "climate", "fan", "cover",
    "media_player", "button", "humidifier",
})
_ENTITY_RE = re.compile(r"^[a-z_]+\.[a-z0-9_]+$")


class HomeAssistantError(RuntimeError):
    """Fallo esperado, listo para el usuario."""


def _base_url(settings) -> str:
    raw = ""
    if settings is not None:
        try:
            raw = str(settings.get("home_assistant_url") or "").strip()
        except Exception:
            raw = ""
    if not raw:
        raise HomeAssistantError(
            "Falta la URL de tu Home Assistant: agrégala en ajustes como "
            "«home_assistant_url» (por ejemplo http://homeassistant.local:8123).")
    parsed = urlparse(raw)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise HomeAssistantError(
            "La URL de Home Assistant debe empezar por http:// o https://.")
    return raw.rstrip("/")


def _token(secrets) -> str:
    if secrets is None:
        raise HomeAssistantError(
            "No tengo acceso al almacen de claves en este momento.")
    try:
        token = secrets.get_key("home_assistant")
    except Exception as exc:
        raise HomeAssistantError(
            "No pude leer la clave de Home Assistant del Credential "
            "Manager.") from exc
    if not token:
        raise HomeAssistantError(
            "Falta el token de Home Assistant: escríbeme «guarda la clave "
            "de home_assistant <tu token de larga duración>».")
    return token


def _validate_service(service: str) -> tuple[str, str]:
    service = (service or "").strip().lower()
    if service.count(".") != 1:
        raise HomeAssistantError(
            "El servicio debe tener la forma dominio.accion (por ejemplo "
            "light.turn_on).")
    domain, name = service.split(".", 1)
    if domain not in _ALLOWED_DOMAINS or not re.match(
            r"^[a-z_]+$", name or ""):
        raise HomeAssistantError(
            f"Servicio no permitido: «{service}». Dominios válidos: "
            + ", ".join(sorted(_ALLOWED_DOMAINS)) + ".")
    return domain, name


def _validate_entity(entity_id: str) -> str:
    entity_id = (entity_id or "").strip().lower()
    if not _ENTITY_RE.match(entity_id):
        raise HomeAssistantError(
            f"«{entity_id or '(vacío)'}» no es un entity_id válido "
            "(formato dominio.objeto, por ejemplo light.sala).")
    return entity_id


def _request(session, method: str, url: str, token: str, payload=None) -> dict:
    headers = {"Authorization": f"Bearer {token}",
               "Content-Type": "application/json"}
    try:
        response = session.request(
            method, url, headers=headers, json=payload,
            timeout=REQUEST_TIMEOUT)
    except Exception as exc:
        raise HomeAssistantError(
            f"No pude conectar con tu Home Assistant ({exc}).") from exc
    if response.status_code >= 400:
        raise HomeAssistantError(
            f"Home Assistant respondió {response.status_code}; revisa el "
            "token y la URL.")
    if method == "GET":
        try:
            return response.json()
        except Exception as exc:
            raise HomeAssistantError(
                "La respuesta del servidor no es JSON válido.") from exc
    return {}


def _states_lines(states: list) -> list[str]:
    lines: list[str] = []
    for item in states:
        if not isinstance(item, dict):
            continue
        entity_id = str(item.get("entity_id") or "")
        domain = entity_id.split(".", 1)[0]
        if domain not in _ALLOWED_DOMAINS:
            continue
        attributes = item.get("attributes") or {}
        friendly = str(attributes.get("friendly_name") or entity_id)
        state = str(item.get("state") or "?")
        unit = str(attributes.get("unit_of_measurement") or "")
        lines.append(f"- {entity_id}: {friendly} = {state}{unit}")
        if len(lines) >= MAX_STATES:
            break
    return lines


def execute(arguments: dict, context: SkillContext) -> SkillResult:
    if context.cancel_event.is_set():
        return SkillResult(False, [], "Acción cancelada.", "cancelled")
    settings = context.data.get("settings")
    secrets = context.data.get("secrets")
    session = context.data.get("http_session") or requests
    try:
        base_url = _base_url(settings)
        token = _token(secrets)
        action = str(arguments.get("action") or "states").strip().lower()
        if action == "states":
            states = _request(session, "GET", f"{base_url}/api/states",
                              token)
            lines = _states_lines(states if isinstance(states, list) else [])
            if not lines:
                return SkillResult(
                    True, ["Sin dispositivos de los dominios permitidos."],
                    "Tu Home Assistant respondió, pero no vi dispositivos "
                    "de los dominios que manejo (luces, enchufes, escenas, "
                    "clima, etc.).", verified=True)
            return SkillResult(
                True, lines,
                f"Tu casa ahora mismo ({len(lines)} dispositivo(s)): "
                "todo esto es lectura.", verified=True)
        if action == "state":
            entity_id = _validate_entity(
                str(arguments.get("entity_id") or ""))
            state = _request(session, "GET",
                             f"{base_url}/api/states/{entity_id}", token)
            attributes = (state or {}).get("attributes") or {}
            friendly = str(attributes.get("friendly_name") or entity_id)
            value = str((state or {}).get("state") or "?")
            return SkillResult(
                True, [f"- {entity_id}: {friendly} = {value}"],
                f"{friendly} está en {value}.", verified=True)
        if action == "call":
            domain, name = _validate_service(
                str(arguments.get("service") or ""))
            entity_id = _validate_entity(
                str(arguments.get("entity_id") or ""))
            payload: dict = {"entity_id": entity_id}
            for key in ("brightness_pct", "temperature", "position",
                        "hvac_mode"):
                if arguments.get(key) is not None:
                    payload[key] = arguments[key]
            context.progress("milestone", f"llamando a {domain}.{name}")
            _request(session, "POST",
                     f"{base_url}/api/services/{domain}.{name}",
                     token, payload=payload)
            state = _request(session, "GET",
                             f"{base_url}/api/states/{entity_id}", token)
            value = str((state or {}).get("state") or "?")
            return SkillResult(
                True,
                [f"- ejecuté {domain}.{name} en {entity_id}",
                 f"- estado tras la acción: {value}"],
                f"Listo: {domain}.{name} en {entity_id} (ahora está en "
                f"{value}). Verificado contra tu Home Assistant.",
                verified=True)
        return SkillResult(
            False, [],
            "Acción no soportada: usa states, state o call.",
            "invalid_action")
    except HomeAssistantError as exc:
        return SkillResult(False, [], str(exc), "home_assistant_error")
