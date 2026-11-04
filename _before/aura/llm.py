"""Groq + OpenRouter adapters with bounded fallback (spec §5).

Design rules from the spec:
    - Only OpenAI-compatible chat completions; no per-service SDKs.
    - `requests` is imported lazily inside the request path so app boot stays
      dependency-free until the first real LLM call.
    - Bounded work per user message: max 2 attempts per provider and at most
      one fallback provider -> hard ceiling of 4 HTTP calls, then honest
      failure. No silent retries forever, no spinning.
    - Error taxonomy drives UX copy: auth errors mean "fix your key", quota
      means "top up or wait", network means "check internet", etc.
    - Never logs the key, never swallows exceptions into fake success.

Keys come from Credential Manager via aura.secrets (see secrets.py); env vars
AURA_GROQ_API_KEY / AURA_OPENROUTER_API_KEY are a dev fallback, documented.
"""

from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass
from typing import Callable, Iterator

log = logging.getLogger("aura.llm")

MAX_ATTEMPTS_PER_PROVIDER = 2
BACKOFF_BASE_S = 0.6


class LLMError(Exception):
    """Base class; `category` is a stable slug used by UI copy/tests."""

    def __init__(self, category: str, message: str, provider: str = "") -> None:
        super().__init__(message)
        self.category = category      # auth|rate_limit|network|quota|model|bad_response|no_key
        self.provider = provider


class LLMStreamError(LLMError):
    """Fallo a mitad del streaming: lleva el texto ya entregado.

    Aura ya hablo esas frases (no se repiten); el oyente decide mostrar el
    aviso y pedir repeticion.
    """

    def __init__(self, category: str, message: str, provider: str = "",
                 partial: str = "") -> None:
        super().__init__(category, message, provider)
        self.partial = partial


@dataclass
class ProviderConfig:
    id: str
    name: str
    base_url: str                   # OpenAI-compatible /v1 root
    default_model: str
    env_fallback: str               # dev-only env var name for the API key
    vision_model: str = ""          # modelo multimodal para leer pantallas


PROVIDERS: dict[str, ProviderConfig] = {
    "groq": ProviderConfig(
        id="groq", name="Groq",
        base_url="https://api.groq.com/openai/v1",
        # llama-3.1-8b-instant se apago (deprecated 08/16/26): su reemplazo
        # recomendado por Groq es gpt-oss-20b (rapido y barato)
        default_model="openai/gpt-oss-20b",
        env_fallback="AURA_GROQ_API_KEY",
        # unico modelo de vision vigente en Groq (oct 2026)
        vision_model="qwen/qwen3.8-27b",
    ),
    "openrouter": ProviderConfig(
        id="openrouter", name="OpenRouter",
        base_url="https://openrouter.ai/api/v1",
        default_model="meta-llama/llama-3.1-8b-instruct",
        env_fallback="AURA_OPENROUTER_API_KEY",
        vision_model="qwen/qwen3.8-27b",
    ),
}


def resolve_key(secrets, provider_id: str) -> str | None:
    """Credential Manager first, documented dev-env fallback second."""
    key = secrets.get_key(provider_id)
    if key:
        return key
    env_name = PROVIDERS[provider_id].env_fallback
    env_value = (os.environ.get(env_name) or "").strip()
    return env_value or None


class LLMClient:
    """chat(messages, ...) -> (text, meta) or raises LLMError."""

    def __init__(self, secrets, settings=None,
                 transport: Callable | None = None):
        """`transport` replaces requests.post (tests inject a fake)."""
        self._secrets = secrets
        self._settings = settings
        self._transport = transport    # set lazily per call by default

    # -- config -----------------------------------------------------------------
    def configured_providers(self) -> list[str]:
        """Provider ids that have a usable key, in fallback order."""
        order = ["groq", "openrouter"]
        return [pid for pid in order if resolve_key(self._secrets, pid)]

    def has_brain(self) -> bool:
        return bool(self.configured_providers())

    def check_connection(self, timeout: float = 3.0) -> bool:
        """Check a configured provider's authenticated models endpoint (no completion)."""
        providers = self.configured_providers()
        if not providers:
            return False
        import requests

        for provider_id in providers:
            provider = PROVIDERS[provider_id]
            key = resolve_key(self._secrets, provider_id)
            if not key:
                continue
            try:
                response = requests.get(
                    f"{provider.base_url}/models",
                    headers={"Authorization": f"Bearer {key}"},
                    timeout=timeout,
                )
            except requests.RequestException:
                log.info("provider connection check failed provider=%s "
                         "reason=network", provider_id)
                continue
            if response.status_code == 200:
                log.info("provider connection check ok provider=%s",
                         provider_id)
                return True
            log.info("provider connection check failed provider=%s status=%s",
                     provider_id, response.status_code)
        return False

    def _model_for(self, provider_id: str) -> str:
        setting = ((self._settings.get("llm_model") or "").strip()
                   if self._settings else "")
        return setting or PROVIDERS[provider_id].default_model

    # -- request core --------------------------------------------------------------
    def _post_once(self, provider_id: str, key: str, payload: dict,
                   timeout: float) -> str:
        provider = PROVIDERS[provider_id]
        if self._transport is None:
            import requests

            self._transport = requests.post
        url = f"{provider.base_url}/chat/completions"
        started = time.monotonic()
        try:
            response = self._transport(
                url,
                headers={
                    "Authorization": f"Bearer {key}",
                    "Content-Type": "application/json",
                },
                json=payload,
                timeout=timeout,
            )
        except Exception as exc:           # connection, DNS, timeout...
            raise LLMError("network", f"{provider.name}: {exc}",
                           provider_id) from exc
        latency_ms = int((time.monotonic() - started) * 1000)
        if response.status_code == 401:
            raise LLMError("auth", f"{provider.name}: clave invalida (401)",
                           provider_id)
        if response.status_code == 404:
            raise LLMError("model", f"{provider.name}: modelo no disponible "
                                    "(404)", provider_id)
        if response.status_code == 429:
            raise LLMError("rate_limit",
                           f"{provider.name}: rate limit (429)", provider_id)
        if response.status_code == 402:    # OpenRouter uses this for balance
            raise LLMError("quota", f"{provider.name}: sin saldo (402)",
                           provider_id)
        if response.status_code >= 500:
            raise LLMError("network", f"{provider.name}: servidor "
                                      f"({response.status_code})", provider_id)
        if response.status_code != 200:
            raise LLMError("bad_response",
                           f"{provider.name}: HTTP {response.status_code}",
                           provider_id)
        try:
            data = response.json()
            text = data["choices"][0]["message"]["content"]
        except Exception as exc:
            raise LLMError("bad_response",
                           f"{provider.name}: respuesta inesperada",
                           provider_id) from exc
        log.info("llm call ok provider=%s latency_ms=%s bytes=%s",
                 provider_id, latency_ms, len(text or ""))
        return text or ""

    # -- tool calling (agent loop) ------------------------------------------------
    def _post_once_tools(self, provider_id: str, key: str,
                         payload: dict, timeout: float) -> tuple[dict, dict]:
        """Non-streaming call that may return tool_calls (OpenAI-compatible).

        Same error taxonomy as ``_post_once``; returns the raw first choice
        message dict so the caller decides between ``content`` and
        ``tool_calls``. Never logs the key.
        """
        provider = PROVIDERS[provider_id]
        if self._transport is None:
            import requests

            self._transport = requests.post
        url = f"{provider.base_url}/chat/completions"
        started = time.monotonic()
        try:
            response = self._transport(
                url,
                headers={
                    "Authorization": f"Bearer {key}",
                    "Content-Type": "application/json",
                },
                json=payload,
                timeout=timeout,
            )
        except Exception as exc:
            raise LLMError("network", f"{provider.name}: {exc}",
                           provider_id) from exc
        if response.status_code == 401:
            raise LLMError("auth", f"{provider.name}: clave invalida (401)",
                           provider_id)
        if response.status_code == 404:
            raise LLMError("model", f"{provider.name}: modelo no disponible "
                                    "(404)", provider_id)
        if response.status_code == 429:
            raise LLMError("rate_limit",
                           f"{provider.name}: rate limit (429)", provider_id)
        if response.status_code == 402:
            raise LLMError("quota", f"{provider.name}: sin saldo (402)",
                           provider_id)
        if response.status_code >= 500:
            raise LLMError("network", f"{provider.name}: servidor "
                                      f"({response.status_code})", provider_id)
        if response.status_code != 200:
            raise LLMError("bad_response",
                           f"{provider.name}: HTTP {response.status_code}",
                           provider_id)
        try:
            data = response.json()
            message = data["choices"][0]["message"]
            assert isinstance(message, dict)
        except Exception as exc:
            raise LLMError("bad_response",
                           f"{provider.name}: respuesta inesperada",
                           provider_id) from exc
        log.info("llm tools call ok provider=%s latency_ms=%s",
                 provider_id, int((time.monotonic() - started) * 1000))
        usage = data.get("usage") if isinstance(data, dict) else None
        return message, (usage if isinstance(usage, dict) else {})

    def _call_provider_tools(self, provider_id: str, messages: list[dict],
                             tools: list[dict], temperature: float,
                             max_tokens: int, timeout: float) -> tuple[dict, dict]:
        """One provider, <=2 attempts; auth/quota/model fail immediately."""
        key = resolve_key(self._secrets, provider_id)
        if not key:
            raise LLMError("no_key", f"{provider_id} sin clave", provider_id)
        payload = {
            "model": self._model_for(provider_id),
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "tool_choice": "auto",
            "tools": tools,
        }
        last_error: LLMError | None = None
        for attempt in range(1, MAX_ATTEMPTS_PER_PROVIDER + 1):
            try:
                return self._post_once_tools(provider_id, key, payload, timeout)
            except LLMError as exc:
                last_error = exc
                log.warning("llm tools attempt %s provider=%s category=%s: %s",
                            attempt, provider_id, exc.category, exc)
                if attempt >= self._attempts_for(exc.category):
                    break
                time.sleep(BACKOFF_BASE_S * attempt)
        assert last_error is not None
        raise last_error

    def chat_with_tools(self, messages: list[dict], tools: list[dict], *,
                        temperature: float = 0.3, max_tokens: int = 700,
                        timeout: float = 20.0) -> tuple[str, list[dict], dict]:
        """Bounded tool-call round trip (spec §5 discipline).

        Returns ``(content | "", tool_calls, meta)``; each tool call is
        ``{"id": str, "name": str, "arguments": dict}`` (arguments parsed;
        malformed ones are dropped, so the agent sees zero calls rather than
        crashing). LLM errors raise with the usual category taxonomy; both
        configured providers are tried in the same bounded order as ``chat``.
        ``meta`` carries provider and usage totals when the provider reports
        them (used by the agent's token ceiling).
        """
        ready = self.configured_providers()
        if not ready:
            raise LLMError("no_key", "ninguna clave configurada")

        def normalize(message: dict, usage: dict) -> tuple[str, list[dict], dict]:
            calls: list[dict] = []
            for raw in message.get("tool_calls") or []:
                if not isinstance(raw, dict):
                    continue
                function = raw.get("function") or {}
                name = function.get("name") or ""
                try:
                    arguments = json.loads(function.get("arguments") or "{}")
                    if not isinstance(arguments, dict):
                        arguments = {}
                except ValueError:
                    arguments = {}
                if name:
                    calls.append({
                        "id": raw.get("id") or f"call_{len(calls)}",
                        "name": name,
                        "arguments": arguments,
                    })
            return (message.get("content") or ""), calls, {"usage": usage}

        def try_provider(provider_id: str) -> tuple[str, list[dict], dict]:
            message, usage = self._call_provider_tools(
                provider_id, messages, tools, temperature, max_tokens, timeout)
            content, calls, meta = normalize(message, usage)
            meta["provider"] = provider_id
            return content, calls, meta

        try:
            return try_provider(ready[0])
        except LLMError as primary_error:
            if len(ready) < 2 or primary_error.category in ("auth", "quota"):
                raise
            try:
                return try_provider(ready[1])
            except LLMError as fallback_error:
                raise LLMError(
                    fallback_error.category if fallback_error.category != "no_key"
                    else "network",
                    f"fallaron ambos proveedores",
                    fallback_error.provider,
                ) from fallback_error

    def _attempts_for(self, category: str) -> int:
        # auth / quota / model / rate_limit no mejoran por reintentar: un 429
        # se reporta con honestidad y sin bucle (el usuario decide cuándo).
        return 1 if category in ("auth", "quota", "model", "rate_limit") \
            else MAX_ATTEMPTS_PER_PROVIDER

    def _call_provider(self, provider_id: str, messages: list[dict],
                       temperature: float, max_tokens: int,
                       timeout: float, model: str | None = None) -> str:
        key = resolve_key(self._secrets, provider_id)
        if not key:
            raise LLMError("no_key", f"{provider_id} sin clave", provider_id)
        payload = {
            "model": model or self._model_for(provider_id),
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        last_error: LLMError | None = None
        for attempt in range(1, MAX_ATTEMPTS_PER_PROVIDER + 1):
            try:
                return self._post_once(provider_id, key, payload, timeout)
            except LLMError as exc:
                last_error = exc
                log.warning("llm attempt %s provider=%s category=%s: %s",
                            attempt, provider_id, exc.category, exc)
                if attempt >= self._attempts_for(exc.category):
                    break
                time.sleep(BACKOFF_BASE_S * attempt)
        assert last_error is not None
        raise last_error

    def _post_stream_once(self, provider_id: str, messages: list[dict],
                          temperature: float, max_tokens: int,
                          timeout: float,
                          tools: list[dict] | None = None) -> Iterator[str]:
        """SSE OpenAI-compatible: rinde trozos 'content' tal cual llegan.

        Mismo taxón de errores que `_post_once`; si la conexión muere a mitad,
        el generador termina o levanta LLMError y el llamador decide (ya puede
        haber texto entregado). Nunca registra la clave.
        """
        provider = PROVIDERS[provider_id]
        key = resolve_key(self._secrets, provider_id)
        if not key:
            raise LLMError("no_key", f"{provider_id} sin clave", provider_id)
        payload = {
            "model": self._model_for(provider_id),
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": True,
        }
        if tools:
            # Built-in tool del proveedor (Groq browser_search: corre del
            # lado del servidor, sin setup). tool_choice='required' es el
            # formato documentado para que la use siempre.
            payload["tools"] = tools
            payload["tool_choice"] = "required"
        if self._transport is None:
            import requests

            self._transport = requests.post
        url = f"{provider.base_url}/chat/completions"
        try:
            response = self._transport(
                url,
                headers={
                    "Authorization": f"Bearer {key}",
                    "Content-Type": "application/json",
                    "Accept": "text/event-stream",
                },
                json=payload,
                timeout=timeout,
                stream=True,
            )
        except Exception as exc:           # connection, DNS, timeout...
            raise LLMError("network", f"{provider.name}: {exc}",
                           provider_id) from exc
        try:
            if response.status_code != 200:
                category = self._status_category(response.status_code)
                raise LLMError(category or "bad_response",
                               f"{provider.name}: HTTP "
                               f"{response.status_code}", provider_id)
            # requests con SSE sin charset decodifica ISO-8859-1 y PRODUCE
            # mojibake UTF-8 ("Â¿CuÃ¡l..."): le pedimos bytes crudos y
            # decodificamos nosotros SIEMPRE como UTF-8.
            response.encoding = "utf-8"
            for raw_line in response.iter_lines(decode_unicode=False):
                if isinstance(raw_line, bytes):   # transport sin unicode
                    line = raw_line.decode("utf-8", "replace").strip()
                else:
                    line = (raw_line or "").strip()
                if not line or line.startswith(":"):
                    continue
                if not line.startswith("data:"):
                    continue
                data_str = line[len("data:"):].strip()
                if data_str == "[DONE]":
                    break
                try:
                    chunk = json.loads(data_str)
                except ValueError:
                    continue          # linea no-JSON del stream: se ignora
                choices = chunk.get("choices") or []
                delta = ((choices[0].get("delta") or {})
                         .get("content")) if choices else None
                if delta:
                    yield delta
        except LLMError:
            raise
        except Exception as exc:
            raise LLMError("network",
                           f"{provider.name}: corte del stream: {exc}",
                           provider_id) from exc
        finally:
            try:
                response.close()
            except Exception:          # pragma: no cover
                pass

    def _status_category(self, status: int) -> str | None:
        """Mismo taxón que `_post_once` para el streaming."""
        if status == 401:
            return "auth"
        if status == 404:
            return "model"
        if status == 429:
            return "rate_limit"
        if status == 402:
            return "quota"
        if status >= 500:
            return "network"
        return None

    # -- public API ------------------------------------------------------------
    def chat(self, messages: list[dict], *, temperature: float = 0.3,
             max_tokens: int = 400, timeout: float = 12.0,
             model_for: Callable[[str], str] | None = None
             ) -> tuple[str, dict]:
        """Try the first configured provider; else the other one, once.

        Bounded fallback (spec §5): 2 providers * <=2 attempts, hard stop.
        `model_for` permite elegir el modelo por proveedor (vision usa su
        multimodal, no el de texto).
        """
        def model_resolver(provider_id: str) -> str:
            return model_for(provider_id) if model_for else \
                self._model_for(provider_id)

        ready = self.configured_providers()
        if not ready:
            raise LLMError("no_key", "ninguna clave configurada")
        primary, *rest = ready
        errors: list[str] = []
        try:
            text = self._call_provider(primary, messages, temperature,
                                       max_tokens, timeout,
                                       model=model_resolver(primary))
            return text, {"provider": primary, "fall_back": False,
                          "errors": errors}
        except LLMError as primary_error:
            errors.append(f"{primary_error.provider}:{primary_error.category}")
            if not rest or primary_error.category in ("auth", "quota"):
                raise
            try:
                text = self._call_provider(rest[0], messages, temperature,
                                           max_tokens, timeout,
                                           model=model_resolver(rest[0]))
                return text, {"provider": rest[0], "fall_back": True,
                              "errors": errors}
            except LLMError as fallback_error:
                errors.append(
                    f"{fallback_error.provider}:{fallback_error.category}")
                raise LLMError(
                    fallback_error.category if fallback_error.category != "no_key"
                    else "network",
                    f"fallaron ambos proveedores: {errors}",
                    fallback_error.provider,
                ) from fallback_error

    def chat_image(self, image_data_url: str, prompt: str, *,
                   temperature: float = 0.2, max_tokens: int = 400,
                   timeout: float = 30.0) -> tuple[str, dict]:
        """Describe una imagen (captura de pantalla) con el modelo vision.

        Misma disciplina de techo que `chat`, pero con el `vision_model`
        de cada proveedor y el formato multimodal OpenAI-compatible. Si un
        modelo rechaza la imagen el fallo es honesto (categoria 'model').
        """
        messages = [{'role': 'user', 'content': [
            {'type': 'text', 'text': prompt},
            {'type': 'image_url', 'image_url': {'url': image_data_url}},
        ]}]

        def vision_model(provider_id: str) -> str:
            override = (self._settings.get('vision_model') or '').strip() \
                if self._settings else ''
            return override or PROVIDERS[provider_id].vision_model \
                or self._model_for(provider_id)

        return self.chat(messages, temperature=temperature,
                         max_tokens=max_tokens, timeout=timeout,
                         model_for=vision_model)

    def ping(self, provider_id: str | None = None) -> dict:
        """Real 'connectivity' check used by 'prueba el cerebro'."""
        started = time.monotonic()
        provider = provider_id or (
            self.configured_providers() or [None])[0]
        if provider is None:
            raise LLMError("no_key", "ninguna clave configurada")
        self._call_provider(
            provider,
            [{"role": "user", "content": "Responde solo: ok."}],
            temperature=0.0, max_tokens=12, timeout=10.0)
        return {"provider": provider,
                "model": self._model_for(provider),
                "latency_ms": int((time.monotonic() - started) * 1000)}

    # -- streaming (hablar la primera frase mientras el modelo escribe) --------
    def streamer(self, messages: list[dict], *, temperature: float = 0.3,
                 max_tokens: int = 400, timeout: float = 12.0,
                 browser_search: bool = False) -> "LLMStreamer":
        """Devuelve un iterador de trozos de texto (SSE OpenAI-compatible).

        Solo se entra aqui si el/los proveedor(es) lo permiten; si algo falla
        ANTES del primer trozo se cae al otro proveedor (techo: 2, igual que
        `chat`). Si falla A MITAD se levanta LLMStreamError con lo entregado:
        no se reinicia con otro proveedor para no duplicar la respuesta.

        `browser_search=True` activa la tool built-in del proveedor cuando el
        modelo la soporta (Groq gpt-oss): investigacion con web real.
        """
        return LLMStreamer(self, messages, temperature, max_tokens, timeout,
                           browser_search)


class LLMStreamer:
    """Iteracion perezosa de trozos + meta y parcial acumulado legibles.

    - `partial`: texto ya entregado (para honestidad/fallback).
    - `meta`: {"provider": ...} del proveedor que si contesto.
    """

    def __init__(self, client: "LLMClient", messages: list[dict],
                 temperature: float, max_tokens: int, timeout: float,
                 browser_search: bool = False) -> None:
        self._client = client
        self._messages = messages
        self._temperature = temperature
        self._max_tokens = max_tokens
        self._timeout = timeout
        self._browser_search = browser_search
        self.meta: dict = {}
        self.partial = ""

    def __iter__(self) -> Iterator[str]:
        ready = self._client.configured_providers()
        if not ready:
            raise LLMError("no_key", "ninguna clave configurada")
        last_error: LLMError | None = None
        for provider_id in ready[:2]:
            tools = None
            if self._browser_search:
                model = self._client._model_for(provider_id)
                if provider_id != "groq" or "gpt-oss" not in model:
                    last_error = LLMError(
                        "model",
                        "La búsqueda web documentada requiere Groq "
                        "con un modelo gpt-oss compatible.",
                        provider_id)
                    continue
                tools = [{"type": "browser_search"}]
            try:
                for delta in self._client._post_stream_once(
                        provider_id, self._messages, self._temperature,
                        self._max_tokens, self._timeout, tools=tools):
                    self.meta = {"provider": provider_id}
                    self.partial += delta
                    yield delta
                return
            except LLMError as exc:
                last_error = exc
                if self.partial:            # fallo a mitad del streaming
                    raise LLMStreamError(
                        exc.category, f"{exc}", exc.provider,
                        partial=self.partial) from exc
                log.warning("llm stream pre-start provider=%s category=%s: %s",
                            provider_id, exc.category, exc)
        assert last_error is not None
        raise last_error
