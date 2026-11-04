"""Motor de inferencia de AURA para OpenJarvis.

OpenJarvis habla con motores OpenAI-compatibles. En vez de duplicar el manejo
de claves (o exigir un Ollama local), este motor usa EXACTAMENTE las claves y
proveedores que AURA ya administra en el Credential Manager (`aura.llm`):

    - Groq (por defecto, rápido y con function calling)
    - OpenRouter (respaldo)

Además soporta ``tool_calls`` nativos, que es lo que permite a los agentes de
OpenJarvis (orchestrator, deep_research, native_react...) usar herramientas de
verdad en vez de solo conversar.

El motor se registra como ``"aura"`` en el registro de motores de OpenJarvis;
el puente (`aura.jarvis.bridge`) lo configura una vez y luego construye el SDK.
"""

from __future__ import annotations

import json
import logging
import os
import time
from collections.abc import AsyncIterator, Sequence
from typing import Any, Callable, Dict, List, Optional

log = logging.getLogger("aura.jarvis.engine")

# Errores propios de OpenJarvis: los agentes ya saben clasificarlos.
from openjarvis.core.types import Message  # noqa: E402
from openjarvis.engine._base import (  # noqa: E402
    EngineConnectionError,
    InferenceEngine,
    messages_to_dicts,
)
from openjarvis.engine._stubs import StreamChunk  # noqa: E402

# Aura es la dueña de las claves y de los endpoints OpenAI-compatibles.
from aura import llm as aura_llm  # noqa: E402

#: Prefijo explícito de proveedor dentro del nombre del modelo. Ejemplos:
#: ``groq:openai/gpt-oss-120b``, ``openrouter:meta-llama/llama-3.1-8b-instruct``.
PROVIDER_PREFIXES = ("groq:", "openrouter:")

#: Modelo por defecto para trabajo de agente (tool calling fiable y rápido).
DEFAULT_AGENT_MODEL = "openai/gpt-oss-120b"

#: Respaldo si Groq no tiene clave.
FALLBACK_AGENT_MODEL = "meta-llama/llama-3.1-8b-instruct"

MAX_ATTEMPTS = 2
BACKOFF_BASE_S = 0.8
HTTP_TIMEOUT_S = 120.0

# Configuración global: el registro de OpenJarvis instancia el motor sin
# argumentos, así que el puente deja aquí las dependencias antes de usarlo.
_OPTIONS: Dict[str, Any] = {
    "key_resolver": None,
    "settings": None,
    "transport": None,
    "cancel_check": None,
}


class JarvisCancelled(Exception):
    """El usuario apretó el freno («para» / atajo de emergencia)."""


def configure_engine(
    key_resolver: Optional[Callable[[str], Optional[str]]] = None,
    settings: Any = None,
    transport: Optional[Callable[..., Any]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> None:
    """Registra cómo resolver claves y ajustes antes de crear el motor."""
    if key_resolver is not None:
        _OPTIONS["key_resolver"] = key_resolver
    _OPTIONS["settings"] = settings
    if transport is not None:
        _OPTIONS["transport"] = transport
    if cancel_check is not None:
        _OPTIONS["cancel_check"] = cancel_check


def _raise_if_cancelled() -> None:
    check = _OPTIONS.get("cancel_check")
    if check is None:
        return
    try:
        cancelled = bool(check())
    except Exception:
        cancelled = False
    if cancelled:
        raise JarvisCancelled("Cancelado por el usuario.")


def _setting(name: str, default: Any = None) -> Any:
    settings = _OPTIONS.get("settings")
    if settings is None:
        return default
    try:
        value = settings.get(name)
    except Exception:
        return default
    return default if value in (None, "") else value


class AuraCloudEngine(InferenceEngine):
    """Motor OpenAI-compatible sobre los proveedores configurados en AURA."""

    engine_id = "aura"
    is_cloud = True

    def __init__(
        self,
        key_resolver: Optional[Callable[[str], Optional[str]]] = None,
        *,
        transport: Optional[Callable[..., Any]] = None,
        default_model: str = "",
        timeout: float = HTTP_TIMEOUT_S,
    ) -> None:
        self._key_resolver = key_resolver or _OPTIONS.get("key_resolver")
        self._transport = transport or _OPTIONS.get("transport")
        self._default_model = default_model
        self._timeout = timeout

    # -- proveedores ----------------------------------------------------------
    def _key_for(self, provider_id: str) -> Optional[str]:
        resolver = self._key_resolver
        if resolver is None:
            return None
        try:
            key = resolver(provider_id)
        except Exception:
            log.debug("resolver de claves falló provider=%s", provider_id,
                      exc_info=True)
            return None
        return (key or "").strip() or None

    def _configured_providers(self) -> List[str]:
        order = [pid for pid in ("groq", "openrouter") if pid in aura_llm.PROVIDERS]
        return [pid for pid in order if self._key_for(pid)]

    def _split_model(self, model: str) -> tuple[Optional[str], str]:
        """``groq:foo`` -> ``("groq", "foo")``; sin prefijo -> ``(None, model)``."""
        candidate = (model or "").strip()
        for prefix in PROVIDER_PREFIXES:
            if candidate.lower().startswith(prefix):
                return prefix[:-1], candidate[len(prefix):].strip()
        return None, candidate

    def _provider_order(self, model: str) -> List[tuple[str, str]]:
        explicit, model_id = self._split_model(model)
        configured = self._configured_providers()
        if explicit:
            if explicit not in configured:
                raise EngineConnectionError(
                    f"El proveedor «{explicit}» no tiene clave configurada en "
                    "AURA. Ponla con: «clave de groq ...» o «clave de "
                    "openrouter ...»."
                )
            return [(explicit, model_id or self._fallback_model(explicit))]
        if not configured:
            raise EngineConnectionError(
                "AURA no tiene una clave de cerebro configurada (Groq u "
                "OpenRouter). Sin clave, el modo agente no puede razonar."
            )
        # El primer proveedor configurado manda; el resto queda de respaldo.
        first = configured[0]
        chosen = model_id or self._model_for(first)
        order = [(first, chosen)]
        for pid in configured[1:]:
            order.append((pid, self._model_for(pid)))
        return order

    def _model_for(self, provider_id: str) -> str:
        setting = str(_setting("jarvis_model", "") or "").strip()
        if setting:
            explicit, model_id = self._split_model(setting)
            if explicit is None or explicit == provider_id:
                return model_id or setting
        if self._default_model:
            explicit, model_id = self._split_model(self._default_model)
            if explicit is None or explicit == provider_id:
                return model_id or self._default_model
        if provider_id == "groq":
            return DEFAULT_AGENT_MODEL
        return FALLBACK_AGENT_MODEL

    def _fallback_model(self, provider_id: str) -> str:
        return self._model_for(provider_id)

    # -- HTTP -----------------------------------------------------------------
    def _post(self, provider_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        provider = aura_llm.PROVIDERS[provider_id]
        key = self._key_for(provider_id)
        if not key:
            raise EngineConnectionError(
                f"Sin clave para {provider.name}; no puedo razonar.")
        url = f"{provider.base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
        }
        if provider_id == "openrouter":
            headers.setdefault("HTTP-Referer", "https://aura.local")
            headers.setdefault("X-Title", "AURA Desktop")

        transport = self._transport
        if transport is None:
            import requests

            transport = requests.post

        last_error: Optional[Exception] = None
        for attempt in range(1, MAX_ATTEMPTS + 1):
            _raise_if_cancelled()
            started = time.monotonic()
            try:
                response = transport(
                    url, headers=headers, json=payload, timeout=self._timeout)
            except Exception as exc:  # red caída, DNS, timeout...
                last_error = exc
                log.info("jarvis engine sin red provider=%s attempt=%s",
                         provider_id, attempt)
                if attempt < MAX_ATTEMPTS:
                    time.sleep(BACKOFF_BASE_S * attempt)
                    continue
                raise EngineConnectionError(
                    f"No pude hablar con {provider.name}: {type(exc).__name__}. "
                    "Revisa tu conexión a internet."
                ) from exc

            status = int(getattr(response, "status_code", 0) or 0)
            elapsed = time.monotonic() - started
            if status == 200:
                try:
                    data = response.json()
                except Exception as exc:
                    raise EngineConnectionError(
                        f"{provider.name} devolvió una respuesta ilegible."
                    ) from exc
                log.info("jarvis engine ok provider=%s model=%s elapsed=%.2fs",
                         provider_id, payload.get("model"), elapsed)
                return data

            body = ""
            try:
                body = (response.text or "")[:400]
            except Exception:
                body = ""

            if status in (429, 500, 502, 503, 504) and attempt < MAX_ATTEMPTS:
                log.info("jarvis engine reintento provider=%s status=%s",
                         provider_id, status)
                time.sleep(BACKOFF_BASE_S * attempt)
                continue

            if status in (401, 403):
                raise EngineConnectionError(
                    f"{provider.name} rechazó la clave (HTTP {status}). "
                    "Revisa tu clave en Aura.")
            if status == 429:
                raise EngineConnectionError(
                    f"{provider.name} me pidió esperar (límite de uso). "
                    "Intenta otra vez en un momento o cambia de proveedor.")
            if "tool" in body.lower() and status in (400, 422):
                raise EngineConnectionError(
                    f"El modelo «{payload.get('model')}» no acepta "
                    f"herramientas en {provider.name}. Elige otro modelo "
                    "de agente en Ajustes.")
            raise EngineConnectionError(
                f"{provider.name} respondió HTTP {status}: {body or 'sin detalle'}"
            )
        raise EngineConnectionError(
            f"No pude completar la llamada a {provider.name}: {last_error}"
        )

    @staticmethod
    def _parse_completion(data: Dict[str, Any], model: str) -> Dict[str, Any]:
        choices = data.get("choices") or []
        choice = choices[0] if choices else {}
        message = (choice.get("message") or {}) if isinstance(choice, dict) else {}
        content = message.get("content") or ""
        if isinstance(content, list):  # algunos proveedores devuelven bloques
            parts = []
            for block in content:
                if isinstance(block, dict) and block.get("type") == "text":
                    parts.append(str(block.get("text") or ""))
            content = "".join(parts)

        tool_calls: List[Dict[str, Any]] = []
        for index, raw in enumerate(message.get("tool_calls") or []):
            function = (raw or {}).get("function") or {}
            arguments = function.get("arguments")
            if isinstance(arguments, dict):
                arguments = json.dumps(arguments, ensure_ascii=False)
            tool_calls.append(
                {
                    "id": raw.get("id") or f"call_{index}",
                    "name": function.get("name") or "",
                    "arguments": arguments or "{}",
                }
            )

        return {
            "content": str(content),
            "tool_calls": tool_calls,
            "usage": data.get("usage") or {},
            "finish_reason": choice.get("finish_reason") or "",
            "model": data.get("model") or model,
        }

    # -- interfaz InferenceEngine --------------------------------------------
    def generate(
        self,
        messages: Sequence[Message],
        *,
        model: str,
        temperature: float = 0.7,
        max_tokens: int = 1024,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        _raise_if_cancelled()
        payload_base: Dict[str, Any] = {
            "messages": messages_to_dicts(messages),
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        tools = kwargs.get("tools")
        if tools:
            payload_base["tools"] = tools
            payload_base["tool_choice"] = kwargs.get("tool_choice", "auto")
        response_format = kwargs.get("response_format")
        if response_format:
            payload_base["response_format"] = response_format
        if kwargs.get("stop"):
            payload_base["stop"] = kwargs["stop"]

        errors: List[str] = []
        for provider_id, model_id in self._provider_order(model):
            payload = dict(payload_base)
            payload["model"] = model_id
            try:
                data = self._post(provider_id, payload)
            except EngineConnectionError as exc:
                errors.append(str(exc))
                continue
            return self._parse_completion(data, model_id)

        raise EngineConnectionError(
            errors[-1] if errors else "Ningún proveedor disponible.")

    async def stream(
        self,
        messages: Sequence[Message],
        *,
        model: str,
        temperature: float = 0.7,
        max_tokens: int = 1024,
        **kwargs: Any,
    ) -> AsyncIterator[str]:
        """Streaming simple: los agentes usan ``generate``; aquí troceamos."""
        result = self.generate(
            messages,
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
            **kwargs,
        )
        content = result.get("content") or ""
        for index in range(0, len(content), 120):
            yield content[index:index + 120]

    async def stream_full(
        self,
        messages: Sequence[Message],
        *,
        model: str,
        temperature: float = 0.7,
        max_tokens: int = 1024,
        **kwargs: Any,
    ) -> AsyncIterator[StreamChunk]:
        result = self.generate(
            messages,
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
            **kwargs,
        )
        content = result.get("content") or ""
        if content:
            yield StreamChunk(content=content)
        yield StreamChunk(
            tool_calls=result.get("tool_calls") or None,
            finish_reason=result.get("finish_reason") or "stop",
            usage=result.get("usage") or None,
        )

    def list_models(self) -> List[str]:
        models: List[str] = []
        for provider_id in self._configured_providers():
            provider = aura_llm.PROVIDERS[provider_id]
            models.append(f"{provider_id}:{self._model_for(provider_id)}")
            if provider.default_model not in models:
                models.append(provider.default_model)
        return models

    def health(self) -> bool:
        return bool(self._configured_providers())

    def can_serve(self, model: str) -> bool:
        explicit, _ = self._split_model(model)
        if explicit:
            return explicit in self._configured_providers()
        return bool(self._configured_providers())

    def close(self) -> None:
        return None


def register() -> None:
    """Registra el motor en OpenJarvis (idempotente)."""
    from openjarvis.core.registry import EngineRegistry

    if not EngineRegistry.contains("aura"):
        EngineRegistry.register("aura")(AuraCloudEngine)


__all__ = [
    "AuraCloudEngine",
    "DEFAULT_AGENT_MODEL",
    "JarvisCancelled",
    "configure_engine",
    "register",
]
