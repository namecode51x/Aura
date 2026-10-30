"""Local web UI server + bridge to the chat page (now browser-only).

Design rules:
    - stdlib only (http.server ThreadingHTTPServer): the AURA process keeps
      its idle RAM/CPU budget. La ventana WebView2 (pywebview) fue ELIMINADA:
      la página vive en el navegador del usuario o no vive (la barra rápida
      es la nativa PySide6, aura.qbar).
    - Loopback only (127.0.0.1). POSTs require the boot token sent by the
      page it served (same-origin read; no CORS headers at all). Foreign
      pages cannot drive or even read the assistant.
    - The bridge keeps the old ChatWindow API surface used by app.py
      (append / post / set_status / preload_history) so the controller
      logic stays untouched, plus open_or_wake() que abre el navegador.
    - post() serializes actions on ONE worker thread: db writes and
      broadcasts keep their order, idle cost is a blocked thread at 0% CPU.
"""

from __future__ import annotations

import json
import logging
import queue
import secrets as py_secrets
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, TypedDict
from urllib.parse import parse_qs, urlsplit

from aura import persona

log = logging.getLogger("aura.web")

if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
    _WEBUI_ROOT = Path(sys._MEIPASS) / "aura" / "webui"
else:
    _WEBUI_ROOT = Path(__file__).resolve().parent / "webui"

WEBUI_DIR = _WEBUI_ROOT
DEFAULT_PORT = 8737
SSE_KEEPALIVE_S = 15.0
MIME = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
}



class OAuthFlow(TypedDict):
    service: str
    redirect_uri: str
    expires_at: float


def _oauth_service_display(service: str) -> str:
    return {"notion": "Notion", "ticktick": "TickTick",
            "spotify": "Spotify"}.get(service, service)


class Broadcast:
    """Small SSE fan-out: subscriber queues, thread-safe. Zero idle CPU."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._clients: dict[int, queue.Queue] = {}
        self._seq = 0

    def register(self) -> tuple[int, queue.Queue]:
        with self._lock:
            self._seq += 1
            client_queue: queue.Queue = queue.Queue(maxsize=256)
            self._clients[self._seq] = client_queue
            return self._seq, client_queue

    def unregister(self, client_id: int) -> None:
        with self._lock:
            self._clients.pop(client_id, None)

    def has_clients(self) -> bool:
        with self._lock:
            return bool(self._clients)

    def send(self, event: str, payload: dict | None = None) -> None:
        with self._lock:
            targets = list(self._clients.values())
        if not targets:
            return
        item = (event, json.dumps(payload or {}))
        for client_queue in targets:
            try:
                client_queue.put_nowait(item)
            except queue.Full:      # slow client: drop oldest-style (skip)
                pass


class WebBridge:
    """What app.py uses instead of the old Tk ChatWindow."""

    def __init__(self, app, broadcast: Broadcast):
        self.app = app
        self.broadcast = broadcast
        self._actions: queue.Queue = queue.Queue()
        self._executor = threading.Thread(
            target=self._run_actions, name="aura-ui", daemon=True)
        self._executor.start()

    # -- compat surface (same names ChatWindow exposed) ----------------------
    def append(self, role: str, text: str) -> None:
        """Broadcast a live message (persistence stays with app.py)."""
        self.broadcast.send("msg", {"role": role, "text": text})

    def post(self, action) -> None:
        """Thread-safe: run `action` serialized on the UI worker thread."""
        self._actions.put(action)

    def set_status(self, text: str) -> None:
        self.broadcast.send("status", {"line": text})

    def preload_history(self, rows) -> None:
        """History loads via GET /api/state; nothing to push here."""

    def event(self, kind: str, title: str = "") -> None:
        """Task action confirmations -> success-check toasts in the UI."""
        self.broadcast.send("action", {"kind": kind, "title": title})

    def speaking(self, on: bool) -> None:
        """Drive the presence halo while TTS works."""
        self.broadcast.send("speaking", {"on": bool(on)})

    def listening(self, on: bool) -> None:
        """Drive the mic indicator while STT is listening."""
        self.broadcast.send("listening", {"on": bool(on)})

    def activity(self, item: dict) -> None:
        """Compact live activity feed (work steps, narration, proactive)."""
        self.broadcast.send("activity", dict(item or {}))

    def narration(self, line: str) -> None:
        """Live narration status line (separate from the hotkey status)."""
        self.broadcast.send("narration", {"line": line or ""})

    # -- "abrir chat": el navegador del usuario (SIN WebView2) -----------------
    def open_or_wake(self) -> None:
        """Abre la interfaz web de AURA en el NAVEGADOR predeterminado.

        La ventana WebView2 (pywebview + msedgewebview2.exe) fue ELIMINADA:
        no hay proceso satelite, no hay vigilante de ventana, no hay nada
        que despertar. La pagina sigue viva en loopback — se abre como una
        pestaña mas del navegador que el usuario ya tiene.
        """
        url = self._base_url()
        try:
            webbrowser.open(url, new=2)
        except Exception:
            log.warning("no se pudo abrir el navegador", exc_info=True)
            self.app.tray.notify("No pude abrir el navegador con la "
                                 "interfaz de AURA.")
            return
        self.post(lambda: self.app.db.audit("ui_open", "mode=browser_tab"))

    def window_action(self, action: str, height=None,
                      anchor: str = "top") -> None:
        """NO-OP: la ventana WebView2 ya no existe.

        El endpoint /api/window se queda por compatibilidad con pestañas
        ya abiertas (o en el navegador): acepta la orden y no hace nada.
        La barra real es la nativa PySide6 (aura.qbar) y no obedece aquí.
        """
        del action, height, anchor    # sin ventana: nada que hacer

    def _base_url(self) -> str:
        """URL loopback del web UI de esta sesión, con el puerto real."""
        port = DEFAULT_PORT
        server = getattr(getattr(self.app, "window", None), "server", None)
        if server is not None:
            port = server.bound_port
        return f"http://127.0.0.1:{port}/"

    # -- lifecycle -------------------------------------------------------------
    def shutdown(self) -> None:
        self._actions.put(None)
        self._executor.join(timeout=3)

    def _run_actions(self) -> None:
        while True:
            action = self._actions.get()
            if action is None:
                return
            try:
                action()
            except Exception:               # never kill the executor
                log.warning("ui action failed", exc_info=True)


class Handler(BaseHTTPRequestHandler):
    server: "WebServer"               # typed for our custom server class

    def log_message(self, fmt, *args):  # silence default per-request spam
        return

    # -- helpers -------------------------------------------------------------
    def _payload(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length > 64 * 1024:
                return {}
            return json.loads(self.rfile.read(length) or b"{}")
        except (ValueError, json.JSONDecodeError):
            return {}

    def _token_ok(self) -> bool:
        return (self.headers.get("X-AURA-Token")
                == self.server.token) and bool(self.server.token)

    def _send_json(self, data: dict, status: int = 200) -> None:
        body = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_204(self) -> None:
        self.send_response(204)
        self.end_headers()

    def _send_error_json(self, status: int, message: str) -> None:
        self._send_json({"error": message}, status)

    def _serve_static(self, relative: str) -> None:
        target = (WEBUI_DIR / relative).resolve()
        if (not str(target).startswith(str(WEBUI_DIR))
                or not target.is_file()):
            self._send_error_json(404, "no existe")
            return
        body = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type",
                         MIME.get(target.suffix, "application/octet-stream"))
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _state(self) -> dict:
        app = self.server.bridge.app
        return {
            "version": app.version,
            "hotkey": app.settings.get("hotkey"),
            "brain_ready": app.brain_ready,
            "voice_muted": bool(app.settings.get("voice_muted_user")),
            "user_name": app.settings.get("user_name", ""),
            "persona_prompt": app.settings.get("persona_prompt", ""),
            "status": app.status_line,
            "ui_mode": app.settings.get("ui_mode", "window"),
            "theme": app.settings.get("theme", "night"),
            "voice_color": app.settings.get("voice_color", "#f2b36b"),
            "edge_voice": app.settings.get("edge_voice", "es-MX-DaliaNeural"),
            "tts_engine": app.settings.get("tts_engine", "edge"),
            "grants": app.settings.get("grants", {}),
            "edge_speed": app.settings.get("edge_speed", 1.0),
            "edge_pitch": app.settings.get("edge_pitch", 0.0),
            "tts_volume": app.settings.get("tts_volume", 1.0),
            "voice_input_mode": app.settings.get(
                "voice_input_mode", "push_to_talk"),
            "voice_hotkey": app.settings.get("voice_hotkey", "Ctrl+Alt+K"),
            "followup_window_seconds": app.settings.get(
                "followup_window_seconds", 8),
            "wake_word_enabled": bool(
                app.settings.get("wake_word_enabled", False)),
            "wake_word_sensitivity": app.settings.get(
                "wake_word_sensitivity", 0.5),
            "power_commands_enabled": bool(
                app.settings.get("power_commands_enabled", True)),
            "search_provider": app.settings.get("search_provider", "groq"),
            "overlay_style": app.settings.get("overlay_style", "waveform"),
            "overlay_position": app.settings.get("overlay_position", "center"),
            "connection_wave_enabled": app.settings.get(
                "connection_wave_enabled", True),
            "connection_wave_play_on": app.settings.get(
                "connection_wave_play_on", "every_start"),
            "connection_wave_duration": app.settings.get(
                "connection_wave_duration", "normal"),
            "connection_wave_origin": app.settings.get(
                "connection_wave_origin", "bar_position"),
            "connection_wave_monitors": app.settings.get(
                "connection_wave_monitors", "all"),
            "connection_wave_sound": app.settings.get(
                "connection_wave_sound", False),
            "connection_wave_status_text": app.settings.get(
                "connection_wave_status_text", False),
            "spotify_integration_enabled": bool(app.settings.get(
                "spotify_integration_enabled", True)),
            "spotify_ui_automation": bool(app.settings.get(
                "spotify_ui_automation", False)),
            "spotify_uri_variant": app.settings.get(
                "spotify_uri_variant", "simple"),
            "messages": [
                {"role": row["role"], "text": row["text"], "ts": row["ts"]}
                for row in app.db.recent_messages(limit=40)
            ],
            "token": self.server.token,
        }

    # -- routes ---------------------------------------------------------------
    def do_GET(self):
        parsed = urlsplit(self.path)
        path = parsed.path
        if path.startswith("/oauth/callback/"):
            service = path.rsplit("/", 1)[-1]
            if service in ("notion", "ticktick", "spotify"):
                self._oauth_callback(service, parse_qs(parsed.query))
            else:
                self._send_error_json(404, "no existe")
            return
        if path in ("/", "/index.html"):
            self._serve_static("index.html")
        elif path == "/style.css":
            self._serve_static("style.css")
        elif path == "/app.js":
            self._serve_static("app.js")
        elif path == "/logo.ico":          # favicon: logo real de AURA
            self._serve_static("logo.ico")
        elif path == "/api/state":
            self._send_json(self._state())
        elif path == "/api/stream":
            self._serve_stream()
        elif path == "/api/api_key":
            self._send_json({
                "providers": self.server.bridge.app.secrets.status(),
                "brain_ready": self.server.bridge.app.brain_ready})
        elif path == "/api/integrations":
            self._integration_status(self.server.bridge.app)
        elif path == "/api/pronunciations":
            self._send_json({"items": self.server.bridge.app.
                             _pronunciation_store().entries()})
        else:
            self._send_error_json(404, "no existe")

    def do_POST(self):
        bridge = self.server.bridge
        path = self.path.split("?", 1)[0]
        if not self._token_ok():
            # Con AURA_DEBUG=1 se ve qué llamada llegó sin credencial: la
            # página pide el token a /api/state antes de cualquier POST, así
            # que aquí solo debería caer una página vieja o de otro origen.
            log.debug("POST %s rechazado: token invalido", path)
            self._send_error_json(403, "token invalido")
            return
        payload = self._payload()
        if path == "/api/send":
            text = (payload.get("text") or "").strip()
            if not text:
                self._send_error_json(400, "texto vacio")
                return
            if len(text) > 4000:
                self._send_error_json(400, "texto muy largo")
                return
            bridge.app.handle_user_text(text)
            self._send_204()          # 204 after delivery: no client race
        elif path == "/api/voice_stop":
            bridge.app.stop_voice()
            self._send_204()
        elif path == "/api/test_voice":
            # Audicion de voz: texto opcional (max 300, se normaliza para
            # hablar), la frase de siempre si no se mando nada.
            sample = (payload.get("text") or "").strip()
            if len(sample) > 300:
                self._send_error_json(400, "texto muy largo")
                return
            spoken = (persona.spoken_version(sample, max_sentences=2)
                      if sample
                      else "Hola, soy Aura. ¿Se escucha bien mi voz?")
            bridge.app.tts.say(spoken or
                               "Hola, soy Aura. ¿Se escucha bien mi voz?")
            self._send_204()
        elif path == "/api/persona_reset":
            bridge.app.reset_persona()
            self._send_204()
        elif path == "/api/pronunciations":
            self._pronunciations(bridge, payload)
            return
        elif path == "/api/window":
            # NO-OP honesto: la ventana WebView2 fue eliminada (la barra es
            # nativa). El endpoint queda para no romper pestañas del
            # navegador que mandan sus ordenes de ventana de siempre.
            bridge.window_action((payload.get("action") or "").strip(),
                                 height=payload.get("height"),
                                 anchor=(payload.get("anchor") or "top").strip())
            self._send_204()
        elif path == "/api/stt_toggle":
            listening = bool(payload.get("listening"))
            if listening:
                bridge.app.toggle_listening()
            else:
                # si ya está apagado, toggle_listening lo enciende; manejar estado
                if bridge.app._listening:
                    bridge.app.toggle_listening()
            self._send_204()
        elif path == "/api/settings":
            key = payload.get("key")
            value = payload.get("value")
            if not key:
                self._send_error_json(400, "clave requerida")
                return
            allowed = {"ui_mode", "theme", "voice_color", "hotkey", "voice_muted_user",
                       "tts_engine", "edge_voice", "edge_speed", "edge_pitch",
                       "tts_volume", "tts_slow_for_clarity",
                       "voice_reply_style", "persona_sociability",
                       "persona_humor",
                       "overlay_enabled", "overlay_style",
                       "overlay_position", "overlay_color", "overlay_screen",
                       "user_name", "persona_prompt", "voice_input_mode",
                       "voice_hotkey", "push_to_talk_enabled",
                       "wake_word_enabled", "wake_word_sensitivity",
                       "followup_window_seconds", "power_commands_enabled",
                       "search_provider", "acknowledgements",
                       "connection_wave_enabled", "connection_wave_play_on",
                       "connection_wave_duration", "connection_wave_origin",
                       "connection_wave_monitors", "connection_wave_sound",
                       "connection_wave_status_text"}
            if key not in allowed:
                self._send_error_json(400, "clave no permitida")
                return
            enums = {"overlay_style": ("waveform", "orb"),
                     "overlay_position": ("center", "taskbar"),
                     "overlay_screen": ("primary", "cursor"),
                     "tts_engine": ("edge", "sapi", "kokoro",
                                    "elevenlabs", "openai", "piper"),
                     "voice_reply_style": ("short", "chatty"),
                     "persona_sociability": ("reserved", "normal",
                                             "expressive"),
                     "persona_humor": ("off", "light", "normal"),
                     "voice_input_mode": ("off", "push_to_talk",
                                          "wake_word"),
                     "search_provider": ("groq",),
                     "connection_wave_play_on": (
                         "every_start", "windows_sign_in", "reconnection",
                         "never"),
                     "connection_wave_duration": ("short", "normal"),
                     "connection_wave_origin": ("bar_position", "center"),
                     "connection_wave_monitors": ("all", "cursor")}
            ranges = {"edge_speed": (0.5, 2.0), "edge_pitch": (-50.0, 50.0),
                      "tts_volume": (0.0, 1.0),
                      "wake_word_sensitivity": (0.0, 1.0),
                      "followup_window_seconds": (1, 60)}
            if key in enums and value not in enums[key]:
                self._send_error_json(400, "valor no permitido")
                return
            if key == "voice_input_mode" and value == "wake_word":
                self._send_error_json(
                    400, "la activacion por palabra todavia no esta disponible")
                return
            if key in ranges:
                try:
                    lo, hi = ranges[key]
                    value = max(lo, min(hi, float(value)))
                except (TypeError, ValueError):
                    self._send_error_json(400, "numero invalido")
                    return
            if key == "overlay_enabled":
                if not isinstance(value, bool):
                    self._send_error_json(400, "se esperaba un booleano")
                    return
                value = bool(value)
            if key in ("voice_muted_user", "push_to_talk_enabled",
                       "wake_word_enabled", "power_commands_enabled",
                       "tts_slow_for_clarity",
                       "connection_wave_enabled", "connection_wave_sound",
                       "connection_wave_status_text") \
                    and not isinstance(value, bool):
                self._send_error_json(400, "se esperaba un booleano")
                return
            if key == "persona_prompt":
                if not isinstance(value, str) or not value.strip() \
                        or len(value) > 12000:
                    self._send_error_json(400, "personalidad invalida")
                    return
                value = value.strip()
            if key in ("user_name", "voice_hotkey"):
                if not isinstance(value, str) or len(value) > 80:
                    self._send_error_json(400, "texto invalido")
                    return
                value = value.strip()
            if key == "acknowledgements":
                if not isinstance(value, list) or len(value) > 12 \
                        or any(not isinstance(item, str)
                               or not item.strip() or len(item) > 80
                               for item in value):
                    self._send_error_json(400, "respuestas breves invalidas")
                    return
                value = [item.strip() for item in value]
            if key == "edge_voice":
                value = str(value or "").strip()[:64]
            bridge.app.settings.set(key, value)
            bridge.app.settings.save()
            if key == "tts_engine":
                bridge.app.tts.reset_engine()   # el siguiente texto usa el motor nuevo
            # notificar a los clientes SSE del cambio de tema/modo/color
            if key in ("theme", "voice_color", "ui_mode"):
                bridge.broadcast.send("settings", {key: value})
            self._send_204()
        elif path == "/api/api_key":
            self._api_key(bridge, payload)
        elif path == "/api/integrations":
            self._integrations(bridge, payload)
        else:
            self._send_error_json(404, "no existe")

    def _integration_status(self, app) -> None:
        try:
            configured = app.settings.get("integrations", {})
            providers = {}
            for name, id_key in (
                    ("notion", "notion_data_source_id"),
                    ("ticktick", "ticktick_project_id")):
                authorized = bool(app.secrets.get_integration_secret(name))
                providers[name] = {
                    "connected": bool(
                        configured.get(name)
                        and authorized
                        and (name != "notion" or configured.get(id_key))),
                    "target_id": configured.get(id_key, ""),
                    "authorized": authorized,
                    "oauth_ready": bool(
                        app.secrets.get_integration_oauth_client(name)),
                    "redirect_uri": self.server.oauth_redirect_uri(name),
                    "pending": self.server.oauth_is_pending(name),
                }
            self._send_json({
                "providers": providers,
                "sync_paused": bool(app.settings.get("sync_paused")),
                "sync_interval_seconds": app.settings.get(
                    "sync_interval_seconds", 300),
            })
        except Exception:
            log.warning("integration status failed", exc_info=True)
            self._send_error_json(500, "no se pudo leer el estado de integraciones")

    def _oauth_callback(self, service: str, query: dict[str, list[str]]) -> None:
        state = (query.get("state") or [""])[0]
        flow = self.server.consume_oauth_state(state, service)
        if flow is None:
            self._send_oauth_result(
                False, "Este enlace de autorización venció o ya se utilizó. "
                "Vuelve a AURA e inténtalo de nuevo.")
            return
        provider_error = (query.get("error") or [""])[0]
        if provider_error:
            self._send_oauth_result(
                False, "No se concedió acceso. Puedes cerrar esta pestaña y "
                "volver a AURA.")
            return
        code = (query.get("code") or [""])[0]
        if not code or len(code) > 4096:
            self._send_oauth_result(
                False, "El servicio no devolvió un código de autorización. "
                "Vuelve a AURA e inténtalo de nuevo.")
            return
        try:
            from aura.integration_oauth import exchange_code

            client = self.server.bridge.app.secrets.get_integration_oauth_client(
                service)
            if not client:
                raise RuntimeError("OAuth client configuration was removed")
            tokens = exchange_code(
                service, client[0], client[1], code, flow["redirect_uri"])
            app = self.server.bridge.app
            app.secrets.set_integration_oauth_tokens(
                service, tokens["access_token"], tokens.get("refresh_token", ""),
                tokens.get("expires_in"))
            integration_settings = dict(app.settings.get("integrations", {}))
            if service == "spotify":
                integration_settings[service] = True
            else:
                target_id = integration_settings.get(
                    "notion_data_source_id" if service == "notion"
                    else "ticktick_project_id", "")
                integration_settings[service] = bool(
                    target_id if service == "notion" else True)
            app.settings.set("integrations", integration_settings)
            app.db.audit("integration_connect", f"service={service} oauth=true")
            if service in ("notion", "ticktick"):
                # Cierre de la conexion por cuenta: el token ya quedo
                # guardado; AURA pregunta por el CHAT cual base/lista
                # sincronizar (eleccion por nombre, sin IDs a mano).
                try:
                    app.after_integration_oauth(service)
                except Exception:
                    log.warning("post-connect setup failed for %s", service,
                                exc_info=True)
        except Exception as exc:
            from aura.integration_oauth import OAuthError

            if isinstance(exc, OAuthError):
                message = str(exc)
            else:
                log.warning("%s OAuth callback failed", service, exc_info=True)
                message = (
                    "AURA no pudo completar la conexión. Revisa la "
                    "configuración y vuelve a intentarlo.")
            self._send_oauth_result(False, message)
            return
        self._send_oauth_result(
            True, f"{_oauth_service_display(service)} ya está "
            "autorizado. Puedes cerrar esta pestaña y volver a AURA.")
    def _send_oauth_result(self, success: bool, message: str) -> None:
        from html import escape

        title = "Conexión completada" if success else "No se pudo conectar"
        color = "#8fd6a4" if success else "#ff8f8f"
        body = (
            "<!doctype html><html lang=\"es\"><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width\">"
            "<meta name=\"color-scheme\" content=\"dark\">"
            f"<title>{title} · AURA</title>"
            "<style>body{margin:0;background:#10141d;color:#eaf1fb;"
            "font:16px/1.6 'Segoe UI',sans-serif;display:grid;"
            "min-height:100vh;place-items:center}.result{max-width:34rem;"
            "padding:2rem}h1{font-size:1.4rem;color:"
            f"{color}" 
            "}</style><main class=\"result\"><h1>"
            f"{title}</h1><p>{escape(message)}</p></main></html>"
        ).encode("utf-8")
        self.send_response(200 if success else 400)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'none'; "
                         "style-src 'unsafe-inline'")
        self.end_headers()
        self.wfile.write(body)

    def _integrations(self, bridge, payload: dict) -> None:
        app = bridge.app
        service = (payload.get("integration") or "").strip().lower()
        action = (payload.get("action") or "save").strip().lower()
        if action == "sync":
            threading.Thread(
                target=app._sync_integrations,
                name="aura-sync", daemon=True).start()
            self._send_json({"ok": True}, status=202)
            return
        if service not in ("notion", "ticktick"):
            self._send_error_json(400, "integracion invalida")
            return
        if action == "save_target":
            target_id = str(payload.get("target_id") or "").strip()
            max_target_length = 128 if service == "notion" else 100
            if len(target_id) > max_target_length:
                self._send_error_json(400, "ID demasiado largo")
                return
            integration_settings = dict(
                app.settings.get("integrations", {}))
            target_key = ("notion_data_source_id" if service == "notion"
                          else "ticktick_project_id")
            integration_settings[target_key] = target_id
            authorized = bool(app.secrets.get_integration_secret(service))
            integration_settings[service] = bool(
                authorized and (service != "notion" or target_id))
            try:
                app.settings.set("integrations", integration_settings)
            except Exception:
                log.warning("%s integration target save failed",
                            service, exc_info=True)
                self._send_error_json(500, "no se pudo guardar el destino")
                return
            self._send_json({"ok": True, "providers":
                             self._integration_snapshot(app)})
            return
        if action == "configure_oauth":
            client_id = str(payload.get("client_id") or "").strip()
            client_secret = str(payload.get("client_secret") or "").strip()
            if not client_id or len(client_id) > 256:
                self._send_error_json(400, "client ID invalido")
                return
            if len(client_secret) < 8 or len(client_secret) > 4096:
                self._send_error_json(400, "client secret invalido")
                return
            integration_settings = dict(
                app.settings.get("integrations", {}))
            target_key = ("notion_data_source_id" if service == "notion"
                          else "ticktick_project_id")
            if "target_id" in payload:
                target_id = str(payload.get("target_id") or "").strip()
                max_target_length = 128 if service == "notion" else 100
                if len(target_id) > max_target_length:
                    self._send_error_json(400, "ID demasiado largo")
                    return
                integration_settings[target_key] = target_id
            authorized = bool(app.secrets.get_integration_secret(service))
            integration_settings[service] = bool(
                authorized and (
                    service != "notion"
                    or integration_settings.get(target_key)))
            try:
                app.secrets.set_integration_oauth_client(
                    service, client_id, client_secret)
                app.settings.set("integrations", integration_settings)
            except Exception:
                log.warning("%s OAuth configuration save failed",
                            service, exc_info=True)
                self._send_error_json(
                    500, "no se pudo guardar la configuración OAuth")
                return
            self._send_json({"ok": True, "providers":
                             self._integration_snapshot(app)})
            return
        if action == "oauth_start":
            client = app.secrets.get_integration_oauth_client(service)
            if not client:
                self._send_error_json(
                    400, "primero guarda el Client ID y el Client Secret")
                return
            flow = None
            try:
                flow, authorize_url = self.server.begin_oauth(
                    service, client[0])
                if not webbrowser.open(authorize_url, new=2):
                    self.server.consume_oauth_state(flow["state"], service)
                    self._send_error_json(
                        500, "no se pudo abrir el navegador predeterminado")
                    return
            except Exception:
                if flow is not None:
                    self.server.consume_oauth_state(flow["state"], service)
                log.warning("%s OAuth flow could not start",
                            service, exc_info=True)
                self._send_error_json(
                    500, "no se pudo iniciar el inicio de sesión")
                return
            self._send_json({"ok": True, "waiting": True})
            return
        if action == "test":
            try:
                app.integration_sync.validate(service)
            except Exception as exc:
                from aura.integrations import IntegrationError

                if isinstance(exc, IntegrationError):
                    self._send_error_json(502, str(exc))
                else:
                    log.warning("%s integration test failed", service,
                                exc_info=True)
                    self._send_error_json(500, "fallo la prueba de conexion")
                return
            app.db.audit("integration_test", f"service={service} ok=true")
            self._send_json({"ok": True})
            return
        integration_settings = dict(app.settings.get("integrations", {}))
        if action == "delete":
            try:
                removed = app.secrets.delete_integration_secret(service)
            except Exception:
                log.warning("%s integration credential deletion failed",
                            service, exc_info=True)
                self._send_error_json(500, "no se pudo borrar la credencial")
                return
            integration_settings[service] = False
            app.settings.set("integrations", integration_settings)
            app.db.audit("integration_disconnect", f"service={service}")
            self._send_json({"ok": True, "removed": removed,
                             "providers": self._integration_snapshot(app)})
            return
        if action != "save":
            self._send_error_json(400, "accion invalida")
            return
        token = (payload.get("token") or "").strip()
        if len(token) < 8 or len(token) > 4096:
            self._send_error_json(400, "token invalido; revisa el pegado")
            return
        target_id = str(payload.get("target_id") or "").strip()
        max_target_length = 128 if service == "notion" else 100
        if service == "notion" and not target_id:
            self._send_error_json(400, "el ID de la fuente de datos es requerido")
            return
        if len(target_id) > max_target_length:
            self._send_error_json(400, "ID demasiado largo")
            return
        target_key = ("notion_data_source_id" if service == "notion"
                      else "ticktick_project_id")
        integration_settings[target_key] = target_id
        integration_settings[service] = True
        try:
            app.secrets.delete_integration_secret(service)
            app.secrets.set_integration_secret(service, token)
            app.settings.set("integrations", integration_settings)
        except Exception:
            log.warning("%s integration credential save failed",
                        service, exc_info=True)
            self._send_error_json(500, "no se pudo guardar la credencial")
            return
        app.db.audit("integration_connect", f"service={service}")
        self._send_json({"ok": True, "providers": self._integration_snapshot(app)})

    @staticmethod
    def _integration_snapshot(app) -> dict:
        configured = app.settings.get("integrations", {})
        return {
            service: {
                "connected": bool(
                    configured.get(service)
                    and app.secrets.get_integration_secret(service)
                    and (service != "notion"
                         or configured.get("notion_data_source_id"))),
                "authorized": bool(
                    app.secrets.get_integration_secret(service)),
                "oauth_ready": bool(
                    app.secrets.get_integration_oauth_client(service)),
                "target_id": configured.get(
                    "notion_data_source_id" if service == "notion"
                    else "ticktick_project_id", ""),
            }
            for service in ("notion", "ticktick")
        }

    def _pronunciations(self, bridge, payload: dict) -> None:
        """GET: lista del diccionario; POST: alta/baja (Ajustes)."""
        app = bridge.app
        action = (payload.get("action") or "").strip().lower()
        if action in ("", "list"):
            self._send_json({"items": app._pronunciation_store().entries()})
            return
        term = (payload.get("term") or "").strip()
        spoken = (payload.get("spoken") or "").strip()
        if action == "set":
            if not term or not spoken:
                self._send_error_json(400, "faltan term y spoken")
                return
            try:
                app._pronunciation_store().set_term(term, spoken)
            except ValueError as exc:
                self._send_error_json(400, str(exc))
                return
            app.db.audit("pronunciation", "set_term")
            self._send_json({"ok": True})
            return
        if action == "delete":
            deleted = app._pronunciation_store().delete_term(term)
            app.db.audit("pronunciation", "delete_term")
            self._send_json({"ok": True, "deleted": bool(deleted)})
            return
        self._send_error_json(400, "accion no permitida")

    def _api_key(self, bridge, payload: dict) -> None:
        """Guarda o borra una clave de IA desde el panel de ajustes.

        Es el mismo camino que el comando de chat ('guarda la clave de ...'):
        la clave va SOLO al Credential Manager y de vuelta viajan booleanos.
        """
        provider = (payload.get("provider") or "").strip().lower()
        if provider not in ("groq", "openrouter", "elevenlabs", "openai"):
            self._send_error_json(400, "proveedor invalido")
            return
        store = bridge.app.secrets
        if payload.get("delete"):
            try:
                removed = store.delete_key(provider)
            except ValueError as exc:
                self._send_error_json(400, str(exc))
                return
            except Exception:
                log.warning("api_key delete failed", exc_info=True)
                self._send_error_json(500, "no se pudo borrar la clave")
                return
            bridge.app.db.audit("api_key_delete",
                                f"provider={provider} removed={removed}")
            bridge.broadcast.send("settings",
                                  {"brain_ready": bridge.app.brain_ready})
            self._send_json({"providers": store.status(),
                             "brain_ready": bridge.app.brain_ready,
                             "removed": removed})
            return
        key = (payload.get("key") or "").strip()
        if len(key) < 8:
            self._send_error_json(400, "clave muy corta; revisa el pegado")
            return
        try:
            store.set_key(provider, key)
        except ValueError as exc:
            self._send_error_json(400, str(exc))
            return
        except Exception:
            log.warning("api_key save failed", exc_info=True)
            self._send_error_json(500, "no se pudo guardar la clave")
            return
        bridge.app.db.audit("api_key_set", f"provider={provider}")
        bridge.broadcast.send("settings", {"brain_ready": bridge.app.brain_ready})
        self._send_json({"providers": store.status(),
                         "brain_ready": bridge.app.brain_ready})

    # -- SSE ------------------------------------------------------------------
    def _serve_stream(self):
        bridge = self.server.bridge
        client_id, subscriber = bridge.broadcast.register()
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "keep-alive")
            self.end_headers()
            # initial snapshot so the UI paints before the state fetch finishes
            hello = {"ok": True}
            self.wfile.write(
                f"event: hello\ndata: {json.dumps(hello)}\n\n".encode())
            self.wfile.flush()
            while True:
                try:
                    event, data = subscriber.get(timeout=SSE_KEEPALIVE_S)
                except queue.Empty:
                    self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
                    continue
                self.wfile.write(
                    f"event: {event}\ndata: {data}\n\n".encode("utf-8"))
                self.wfile.flush()
        except (ConnectionAbortedError, ConnectionResetError, OSError):
            pass
        finally:
            bridge.broadcast.unregister(client_id)
            log.info("sse client disconnected")


class WebServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, bridge: WebBridge, port: int):
        self.bridge = bridge
        self.token = py_secrets.token_hex(16)
        self._oauth_lock = threading.Lock()
        self._oauth_flows: dict[str, OAuthFlow] = {}
        super().__init__(("127.0.0.1", port), Handler)

    def oauth_redirect_uri(self, service: str) -> str:
        return (f"http://localhost:{self.bound_port}"
                f"/oauth/callback/{service}")

    def begin_oauth(
            self, service: str, client_id: str) -> tuple[dict[str, str], str]:
        from aura.integration_oauth import authorization_url

        state = py_secrets.token_urlsafe(32)
        redirect_uri = self.oauth_redirect_uri(service)
        flow = {"state": state, "redirect_uri": redirect_uri}
        with self._oauth_lock:
            now = time.time()
            self._oauth_flows = {
                key: pending for key, pending in self._oauth_flows.items()
                if pending["expires_at"] > now and pending["service"] != service
            }
            self._oauth_flows[state] = {
                "service": service, "redirect_uri": redirect_uri,
                "expires_at": now + 600}
        return flow, authorization_url(
            service, client_id, redirect_uri, state)

    def consume_oauth_state(self, state: str,
                            service: str) -> OAuthFlow | None:
        if not state or len(state) > 128:
            return None
        with self._oauth_lock:
            flow = self._oauth_flows.get(state)
            if not flow or flow["service"] != service:
                return None
            del self._oauth_flows[state]
        if flow["expires_at"] <= time.time():
            return None
        return flow

    def oauth_is_pending(self, service: str) -> bool:
        with self._oauth_lock:
            now = time.time()
            expired = [key for key, flow in self._oauth_flows.items()
                       if flow["expires_at"] <= now]
            for key in expired:
                del self._oauth_flows[key]
            return any(flow["service"] == service
                       for flow in self._oauth_flows.values())

    def handle_error(self, request, client_address) -> None:
        """El navegador corta conexiones todo el rato (cierra la barra, se
        recarga, deja de escuchar el stream): no es un error nuestro y no
        debe llenar el log de trazas."""
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionError, TimeoutError)):
            log.debug("client gone (%s)", client_address)
            return
        super().handle_error(request, client_address)

    @property
    def bound_port(self) -> int:
        return self.server_address[1]


class WebUiServer:
    """Lifecycle wrapper used by AuraApp: thread + bridge ownership."""

    def __init__(self, app):
        self._app = app
        self.broadcast = Broadcast()
        self.bridge = WebBridge(app, self.broadcast)

    def start(self) -> None:
        port = int(self._app.settings.get("web_port") or DEFAULT_PORT)
        try:
            self.server = WebServer(self.bridge, port)
        except OSError as exc:
            log.error("web ui could not bind port %s: %s", port, exc)
            raise
        self._thread = threading.Thread(
            target=self.server.serve_forever,
            name="aura-web", daemon=True,
            kwargs={"poll_interval": 0.5})
        self._thread.start()
        log.info("web ui listening on 127.0.0.1:%s", self.server.bound_port)

    def stop(self) -> None:
        if getattr(self, "server", None) is not None:
            self.server.shutdown()
            self.server.server_close()
            self._thread.join(timeout=4)
        self.bridge.shutdown()

    # pass-throughs so app code reads naturally against self.window
    def __getattr__(self, name):
        return getattr(self.bridge, name)


if TYPE_CHECKING:  # pragma: no cover
    from aura.app import AuraApp as _App  # noqa: F401
