"""Adapt Aura's existing local controller to the Electron JSON IPC channel."""

from __future__ import annotations

import json
import logging
import queue
import sys
import threading
from pathlib import Path
import sys

if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
    repository = Path(sys._MEIPASS)
else:
    repository = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(repository))
sys.stdout = sys.stderr

from aura import brain as brain_module  # noqa: E402
from aura.integrations import integration_task_sources  # noqa: E402
from aura import singleinstance  # noqa: E402
from aura.app import AuraApp  # noqa: E402

output = sys.__stdout__
if output is not None:
    output.reconfigure(encoding="utf-8")
output_lock = threading.Lock()


def emit(event: dict[str, object]) -> None:
    with output_lock:
        output.write(json.dumps(event, ensure_ascii=False) + "\n")
        output.flush()


class ElectronWindowBridge:
    """Implements the controller's window contract without starting a web server."""

    def __init__(self, _controller: AuraApp) -> None:
        self._actions: queue.Queue[object] = queue.Queue()
        self._stopped = threading.Event()
        self._dispatcher = threading.Thread(
            target=self._dispatch, name="aura-electron-events", daemon=True)
        self._dispatcher.start()

    def post(self, action) -> None:
        self._actions.put(action)

    def append(self, role: str, text: str) -> None:
        normalized_role = "assistant" if role == "aura" else (
            "system" if role in {"system", "error"} else "user")
        emit({"type": "message", "role": normalized_role, "text": text})

    def speaking(self, speaking: bool) -> None:
        emit({"type": "state", "state": "speaking" if speaking else "idle"})

    def event(self, name: str, *args, **_kwargs) -> None:
        if name == "voice_call_state" and args and args[0] in {
                "inactive", "waiting", "listening", "thinking", "speaking",
                "paused"}:
            emit({"type": "voice-call-state", "state": args[0]})

    def __getattr__(self, name: str):
        if name in {
            "activity", "event", "listening", "narration", "open_integrations",
            "open_or_wake", "set_status",
        }:
            return lambda *_args, **_kwargs: None
        raise AttributeError(name)

    def stop(self) -> None:
        self._stopped.set()
        self._actions.put(None)
        self._dispatcher.join(timeout=1)

    def _dispatch(self) -> None:
        while not self._stopped.is_set():
            action = self._actions.get()
            if action is None:
                return
            try:
                action()
            except Exception:
                logging.getLogger("aura.electron").exception(
                    "Electron event dispatch failed")


class ElectronSecretOverlay:
    """Keep desktop-provider keys in memory; OS credential entries stay fallback-safe."""

    PROVIDERS = frozenset({"groq", "openrouter"})

    def __init__(self, base):
        self._base = base
        self._values: dict[str, str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        if service == "AURA Desktop" and username in self.PROVIDERS:
            if username in self._values:
                return self._values[username] or None
        return self._base.get_password(service, username)

    def set_password(self, service: str, username: str, password: str) -> None:
        if service == "AURA Desktop" and username in self.PROVIDERS:
            self._values[username] = password
            return
        self._base.set_password(service, username, password)

    def delete_password(self, service: str, username: str) -> None:
        if service == "AURA Desktop" and username in self.PROVIDERS:
            self._values[username] = ""
            return
        self._base.delete_password(service, username)


def stream_spoken_sentences(original):
    def emit_sentences(reply, sentences):
        for sentence in original(reply, sentences):
            emit({"type": "delta", "text": sentence})
            yield sentence
    return emit_sentences


def integration_statuses(controller) -> dict[str, dict[str, bool]]:
    config = controller.settings.get("integrations", {}) or {}
    statuses = {}
    for service in ("notion", "ticktick", "gmail", "google_calendar"):
        statuses[service] = {
            "connected": bool(controller.secrets.get_integration_secret(service)),
            "configured": bool(config.get(service)),
        }
    return statuses


def integration_task_snapshot(controller) -> dict[str, object]:
    tasks = []
    for row in controller.db.query(
            "SELECT * FROM tasks ORDER BY "
            "(due_utc IS NULL), due_utc, status, updated_at DESC"):
        mapping = controller.db.query_one(
            "SELECT * FROM task_mapping WHERE local_task_id=?",
            (row["id"],))
        notion_id = str(mapping["notion_page_id"] or "") if mapping else ""
        ticktick_id = str(mapping["ticktick_task_id"] or "") if mapping else ""
        sources = integration_task_sources(notion_id, ticktick_id)
        source = sources[0] if len(sources) == 1 else "aura"
        tasks.append({
            "id": int(row["id"]),
            "title": str(row["title"] or ""),
            "description": str(row["description"] or ""),
            "project": str(row["project"] or ""),
            "dueUtc": row["due_utc"],
            "dueDisplay": str(row["due_display"] or ""),
            "status": str(row["status"] or "pending"),
            "source": source,
            "sources": sources,
            "notionUrl": str(mapping["notion_url"] or "") if mapping else "",
            "tickTickTaskId": ticktick_id,
            "tickTickListId": str(mapping["ticktick_list_id"] or "") if mapping else "",
            "needsRetry": bool(mapping and mapping["needs_retry"]),
            "lastError": str(mapping["last_error"] or "") if mapping else "",
            "updatedAt": float(row["updated_at"] or 0),
        })
    sync_row = controller.db.query_one(
        "SELECT * FROM sync_state WHERE key=?", ("all",))
    sync = {
        "lastSuccess": float(sync_row["last_success"]) if sync_row and sync_row["last_success"] else None,
        "lastError": str(sync_row["last_error"] or "") if sync_row else "",
    }
    return {
        "tasks": tasks,
        "sync": sync,
        "integrations": integration_statuses(controller),
    }


def handle_integration_tasks_action(controller, request: dict) -> None:
    request_id = request.get("requestId")
    action = request.get("action")
    if not isinstance(request_id, str) or len(request_id) != 32:
        emit({"type": "integration-tasks-result",
              "requestId": str(request_id or ""),
              "snapshot": integration_task_snapshot(controller),
              "error": "Solicitud de tareas inválida."})
        return
    error = ""
    try:
        if action == "sync":
            if not controller._sync_integrations(False):
                sync_state = integration_task_snapshot(controller)["sync"]
                if controller.settings.get("sync_paused"):
                    error = "La sincronización está pausada."
                else:
                    error = str(sync_state["lastError"]) or (
                        "La sincronización no pudo completarse.")
        elif action == "complete":
            task_id = request.get("taskId")
            if type(task_id) is not int or task_id < 1:
                raise ValueError("Identificador de tarea inválido.")
            row = controller.db.query_one(
                "SELECT * FROM tasks WHERE id=?", (task_id,))
            if row is None:
                raise ValueError("La tarea ya no existe.")
            done = controller.tasks.complete(task_id)
            if done.status != "completed":
                raise RuntimeError("La tarea no quedó marcada como completada.")
            if controller.integration_sync.configured_adapters():
                controller.integration_sync.sync()
        elif action != "snapshot":
            raise ValueError("Acción de tareas inválida.")
    except Exception as exc:
        logging.getLogger("aura.electron").exception(
            "Desktop integration task action failed")
        error = str(exc)[:500]
    emit({
        "type": "integration-tasks-result",
        "requestId": request_id,
        "snapshot": integration_task_snapshot(controller),
        "error": error,
    })


def streaming_credential_status(controller) -> dict[str, bool]:
    return {
        "twitch": controller.secrets.get_twitch_app_client() is not None,
        "kick": controller.secrets.get_kick_app_client() is not None,
    }


def handle_streaming_credential_action(controller, request: dict) -> None:
    request_id = request.get("requestId")
    platform = request.get("platform")
    action = request.get("action")
    error = ""
    try:
        if (not isinstance(request_id, str)
                or len(request_id) != 32
                or any(char not in "0123456789abcdef" for char in request_id)
                or platform not in {"twitch", "kick"}
                or action not in {"save", "delete"}):
            raise ValueError("La solicitud de credenciales de streaming no es válida.")
        if action == "save":
            client_id = request.get("clientId")
            client_secret = request.get("clientSecret")
            if (not isinstance(client_id, str)
                    or not isinstance(client_secret, str)):
                raise ValueError("Las credenciales deben ser texto.")
            if platform == "twitch":
                if (not 3 <= len(client_id.strip()) <= 256
                        or not 8 <= len(client_secret.strip()) <= 512
                        or any(char in client_id + client_secret
                               for char in "\r\n\0")):
                    raise ValueError("Client ID o Client Secret de Twitch inválidos.")
                controller.secrets.set_twitch_app_client(
                    client_id, client_secret)
            else:
                controller.secrets.set_kick_app_client(
                    client_id, client_secret)
        elif platform == "twitch":
            controller.secrets.delete_twitch_app_client()
        else:
            controller.secrets.delete_kick_app_client()
        statuses = streaming_credential_status(controller)
    except Exception as exc:
        logging.getLogger("aura.electron").exception(
            "Streaming platform credentials could not be updated")
        try:
            statuses = streaming_credential_status(controller)
        except Exception:
            statuses = {"twitch": False, "kick": False}
        error = str(exc) if isinstance(exc, ValueError) else (
            "Windows no pudo guardar las credenciales de streaming en el "
            "Administrador de credenciales.")
    emit({
        "type": "streaming-credential-result",
        "requestId": request_id,
        "status": statuses,
        "error": error,
    })


def handle_integration_action(controller, request: dict) -> None:
    request_id = request.get("requestId")
    service = request.get("service")
    action = request.get("action")
    if (not isinstance(request_id, str) or len(request_id) != 32
            or service not in {"notion", "ticktick", "gmail", "google_calendar"}
            or action not in {"connect-notion", "connect-ticktick",
                              "connect-google", "disconnect"}
            or (service == "notion" and action != "connect-notion" and action != "disconnect")
            or (service == "ticktick" and action != "connect-ticktick" and action != "disconnect")
            or (service in {"gmail", "google_calendar"}
                and action not in {"connect-google", "disconnect"})):
        emit({"type": "error", "text": "La solicitud de integración no es válida."})
        return

    error = ""
    try:
        if action == "connect-notion":
            token = request.get("token")
            if not isinstance(token, str) or not 20 <= len(token.strip()) <= 512:
                raise ValueError("El token de Notion no tiene un formato válido.")
            if not controller._connect_notion_token(token.strip()):
                error = (getattr(controller, "_notion_connection_error", "")
                         or "Notion no pudo validar o guardar el token.")
        elif action == "connect-ticktick":
            client_id = request.get("clientId")
            client_secret = request.get("clientSecret")
            access_token = request.get("accessToken")
            refresh_token = request.get("refreshToken", "")
            expires_in = request.get("expiresIn")
            if (not isinstance(client_id, str) or len(client_id) < 8
                    or not isinstance(client_secret, str)
                    or len(client_secret) < 8
                    or not isinstance(access_token, str)
                    or len(access_token.strip()) < 8
                    or not isinstance(refresh_token, str)
                    or (expires_in is not None
                        and (type(expires_in) is not int or expires_in < 0))):
                raise ValueError("Las credenciales devueltas por TickTick no son válidas.")
            controller.secrets.set_integration_oauth_client(
                "ticktick", client_id, client_secret)
            controller.secrets.set_integration_oauth_tokens(
                "ticktick", access_token, refresh_token, expires_in)
            controller.after_integration_oauth("ticktick")
        elif action == "connect-google":
            client_id = request.get("clientId")
            client_secret = request.get("clientSecret")
            access_token = request.get("accessToken")
            refresh_token = request.get("refreshToken", "")
            expires_in = request.get("expiresIn")
            if (not isinstance(client_id, str) or not 8 <= len(client_id) <= 256
                    or not isinstance(client_secret, str)
                    or len(client_secret) > 512
                    or not isinstance(access_token, str)
                    or len(access_token.strip()) < 8
                    or not isinstance(refresh_token, str)
                    or (expires_in is not None
                        and (type(expires_in) is not int or expires_in < 0))):
                raise ValueError("Las credenciales devueltas por Google no son válidas.")
            controller.secrets.set_integration_oauth_client(
                service, client_id, client_secret)
            controller.secrets.set_integration_oauth_tokens(
                service, access_token, refresh_token, expires_in)
            config = dict(controller.settings.get("integrations", {}) or {})
            config[service] = True
            controller.settings.set("integrations", config)
            controller._google_briefing_cache = None
            controller.db.audit("integration_oauth",
                                f"service={service} connected=true")
            controller._chat_message(
                "system", f"{controller._integration_display(service)} quedó conectado en modo de solo lectura.",
                speak=False)
        else:
            controller.secrets.delete_integration_secret(service)
            controller.secrets.delete_integration_oauth_client(service)
            config = dict(controller.settings.get("integrations", {}) or {})
            config[service] = False
            controller.settings.set("integrations", config)
            controller._google_briefing_cache = None
            controller._pending_integration_pick = None
            controller.db.audit("integration_oauth",
                                f"service={service} disconnected=true")
            display = controller._integration_display(service)
            controller._chat_message(
                "system", f"Listo, ya no estoy conectado a tu {display}.",
                speak=True)
    except Exception:
        logging.getLogger("aura.electron").exception(
            "Desktop integration action failed: %s", service)
        error = (
            "No se pudo completar la conexión con Notion. Comprueba el token "
            "y que la integración tenga acceso a tus páginas."
            if service == "notion"
            else ("No se pudo completar la conexión con TickTick. Comprueba sus "
                  "credenciales y vuelve a autorizarla."
                  if service == "ticktick" else
                  f"No se pudo completar la conexión con {service}. Revisa la app OAuth de Google y vuelve a autorizarla.")
        )

    statuses = integration_statuses(controller)
    emit({"type": "integration-status", "statuses": statuses})
    emit({
        "type": "integration-result",
        "requestId": request_id,
        "service": service,
        "status": statuses[service],
        "error": error,
    })


def main() -> int:
    singleinstance.acquire = lambda: True
    brain_module.StreamReply._spoken_sentences = stream_spoken_sentences(
        brain_module.StreamReply._spoken_sentences)
    controller = AuraApp(window_factory=ElectronWindowBridge)
    controller.secrets._backend = ElectronSecretOverlay(controller.secrets._keyring())
    base_prompt = controller.settings.get("aura_x1200_base_prompt")
    if not isinstance(base_prompt, str) or not base_prompt.strip():
        from aura import config
        base_prompt = str(controller.settings.get("persona_prompt") or config.DEFAULT_PERSONA_PROMPT)
        controller.settings.set("aura_x1200_base_prompt", base_prompt)

    def apply_preferences(preferences: object) -> None:
        if not isinstance(preferences, dict):
            raise ValueError("Preferencias de Aura no válidas.")
        name = "Aura"
        personality = preferences.get("personality")
        system_prompt = preferences.get("systemPrompt")
        voice_engine = preferences.get("voiceEngine")
        voice_id = preferences.get("voiceId")
        speech_language = preferences.get("speechLanguage")
        speech_rate = preferences.get("speechRate")
        speech_volume = preferences.get("speechVolume")
        ai_provider = preferences.get("aiProvider")
        local_model_url = preferences.get("localModelUrl")
        local_model = preferences.get("localModel")
        if personality not in {"casual", "formal", "playful"}:
            raise ValueError("Personalidad de Aura no válida.")
        if not isinstance(system_prompt, str) or len(system_prompt) > 4000:
            raise ValueError("Prompt de Aura no válido.")
        if voice_engine not in {"edge", "kokoro", "sapi"} or not isinstance(voice_id, str):
            raise ValueError("Configuración de voz no válida.")
        if speech_language not in {"es", "en", "auto"}:
            raise ValueError("El idioma de transcripción no es válido.")
        if (type(speech_rate) not in {int, float} or not 0.5 <= speech_rate <= 2
                or type(speech_volume) not in {int, float}
                or not 0 <= speech_volume <= 1):
            raise ValueError("Velocidad o volumen de voz no válidos.")
        if ai_provider not in {"groq", "openrouter", "local"}:
            raise ValueError("El proveedor de IA no es válido.")
        if (not isinstance(local_model_url, str) or len(local_model_url) > 256
                or not isinstance(local_model, str) or len(local_model) > 120):
            raise ValueError("La configuración del modelo local no es válida.")
        llm_settings = dict(controller.settings.get("llm", {}) or {})
        llm_settings.update({
            "provider": ai_provider,
            "local_base_url": local_model_url.strip(),
            "local_model": local_model.strip(),
        })
        if ai_provider == "local":
            from aura.llm import _local_base_url
            if not _local_base_url({"get": lambda key, default=None:
                                     llm_settings if key == "llm" else default}):
                raise ValueError(
                    "El modelo local debe usar HTTP en localhost o 127.0.0.1 y la ruta /v1.")
            if not local_model.strip():
                raise ValueError("Indica el nombre de un modelo local instalado.")

        custom_prompt = system_prompt.strip()
        base = base_prompt.strip()
        if custom_prompt:
            base = f"{base}\n\nINSTRUCCIONES PERSONALIZADAS:\n{custom_prompt}"
        tone = {
            "casual": "Habla de forma casual, cercana y natural.",
            "formal": "Mantén un trato formal, claro y respetuoso.",
            "playful": "Usa un tono amistoso y algo juguetón, sin distraerte de la tarea.",
        }[personality]
        controller.settings.set(
            "persona_prompt",
            f"{base.strip()}\n\nTe llamas {name}. Tu nombre es fijo y siempre es Aura; "
            f"si te piden otro nombre, conserva Aura. {tone}",
        )
        controller.settings.set("tts_engine", voice_engine)
        controller.settings.set("voice_id", None if voice_id == "default" else voice_id)
        controller.settings.set("edge_voice", voice_id if voice_engine == "edge" else "")
        controller.settings.set("kokoro_voice", voice_id if voice_engine == "kokoro" else "ef_dora")
        controller.settings.set("edge_speed", float(speech_rate))
        controller.settings.set("kokoro_speed", float(speech_rate))
        controller.settings.set("voice_rate", float(speech_rate))
        controller.settings.set("tts_volume", float(speech_volume))
        controller.settings.set("voice_volume", float(speech_volume))
        controller.stt.language = "" if speech_language == "auto" else speech_language
        controller.settings.set("stt_language", controller.stt.language)
        controller.settings.set("llm", llm_settings)

    original_handle_user_text = controller.handle_user_text

    def handle_user_text(text: str, voice: bool = False) -> None:
        if controller._speaking:
            controller.tts.stop()
        emit({"type": "state", "state": "thinking"})
        original_handle_user_text(text, voice=voice)

    controller.handle_user_text = handle_user_text

    original_brain_step = controller._brain_step

    def brain_step(text: str, voice: bool = False) -> None:
        original_brain_step(text, voice=voice)
        if not controller._speaking:
            emit({"type": "state", "state": "idle"})

    controller._brain_step = brain_step
    history = [
        {
            "role": "assistant" if row["role"] == "aura" else (
                "system" if row["role"] == "system" else "user"),
            "text": row["text"],
        }
        for row in controller.db.recent_messages(60)
    ]
    emit({"type": "ready", "messages": history})
    emit({"type": "voice-call-state",
          "state": controller.voice_call.state.value})
    emit({"type": "integration-status",
          "statuses": integration_statuses(controller)})
    try:
        emit({"type": "streaming-credential-status",
              "status": streaming_credential_status(controller)})
    except Exception:
        logging.getLogger("aura.electron").exception(
            "Streaming credential status could not be loaded")
        emit({"type": "streaming-credential-status-error",
              "message": "No se pudo leer el estado de credenciales de streaming."})
    for line in sys.stdin:
        try:
            request = json.loads(line)
        except json.JSONDecodeError:
            emit({"type": "error", "text": "No pude leer el mensaje recibido."})
            continue
        if not isinstance(request, dict):
            emit({"type": "error", "text": "El mensaje recibido no es válido."})
            continue
        if request.get("type") == "stop":
            break
        if request.get("type") == "speak":
            text = request.get("text")
            if not isinstance(text, str) or not text.strip() or len(text) > 500:
                emit({"type": "error", "text": "El texto para la prueba de voz no es válido."})
                continue
            controller.tts.say(text.strip())
            continue
        if request.get("type") == "preferences":
            try:
                apply_preferences(request.get("preferences"))
            except Exception:
                logging.getLogger("aura.electron").exception(
                    "Desktop preferences could not be applied")
                emit({"type": "error", "text": "No se pudieron aplicar los ajustes de Aura."})
            continue
        if request.get("type") == "secret-set":
            provider = request.get("provider")
            key = request.get("key")
            if provider not in ElectronSecretOverlay.PROVIDERS or not isinstance(key, str):
                emit({"type": "error", "text": "La clave del proveedor no tiene un formato válido."})
                continue
            try:
                controller.secrets.set_key(provider, key)
            except Exception:
                logging.getLogger("aura.electron").exception(
                    "Encrypted API key could not be installed in memory")
                emit({"type": "error", "text": "No se pudo activar la clave guardada."})
            continue
        if request.get("type") == "secret-delete":
            provider = request.get("provider")
            if provider not in ElectronSecretOverlay.PROVIDERS:
                emit({"type": "error", "text": "El proveedor de la clave no es válido."})
                continue
            controller.secrets._backend.delete_password("AURA Desktop", provider)
            continue
        if request.get("type") == "integration-action":
            handle_integration_action(controller, request)
            continue
        if request.get("type") == "integration-tasks-action":
            handle_integration_tasks_action(controller, request)
            continue
        if request.get("type") == "streaming-credential-action":
            handle_streaming_credential_action(controller, request)
            continue
        if request.get("type") != "message":
            emit({"type": "error", "text": "Tipo de mensaje desconocido."})
            continue
        text = request.get("text")
        voice = request.get("voice", False)
        if not isinstance(text, str) or not text.strip() or len(text) > 8000:
            emit({"type": "error", "text": "El mensaje no tiene un formato válido."})
            continue
        if not isinstance(voice, bool):
            emit({"type": "error", "text": "El origen del mensaje no es válido."})
            continue
        if text.strip().lower().rstrip("!") in controller.SETTINGS_COMMANDS:
            controller._chat_message("user", text.strip(), speak=False)
            controller._chat_message(
                "system",
                "El comando /settings ya no está disponible. Continúa usando "
                "el panel de control de Aura.",
                speak=False,
            )
            continue
        try:
            controller.handle_user_text(text, voice=voice)
        except Exception:
            logging.getLogger("aura.electron").exception(
                "Aura conversation turn failed")
            emit({
                "type": "error",
                "text": "No pude procesar ese mensaje; inténtalo de nuevo.",
            })
    controller._shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
