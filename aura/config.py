"""Application paths and persistent settings (JSON file, no secrets here)."""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any, Dict

from aura import launcher_defaults, stt as stt_mod, workmode
from aura.persona import (DEFAULT_ACKNOWLEDGEMENTS, DEFAULT_PERSONA_PROMPT,
                          LEGACY_DEFAULT_PERSONA_PROMPT)

APP_DIR_NAME = "AURA Desktop"
DEFAULT_UPDATE_MANIFEST_URL = (
    "https://github.com/namecode51x/Aura/releases/latest/download/"
    "manifest.json")

# Data directory: %LOCALAPPDATA%\AURA Desktop (fallback: ./aura_data for dev/tests)
_test_data_dir: Path | None = None


def data_dir() -> Path:
    if _test_data_dir is not None:
        return _test_data_dir
    local_appdata = os.environ.get("LOCALAPPDATA")
    if local_appdata:
        return Path(local_appdata) / APP_DIR_NAME
    return Path.cwd() / "aura_data"


def set_data_dir_for_tests(path: Path | None) -> None:
    """Point the whole app (settings, db, logs) at a temporary directory."""
    global _test_data_dir
    _test_data_dir = path


def db_path() -> Path:
    return data_dir() / "aura.db"


def settings_path() -> Path:
    return data_dir() / "settings.json"


def log_path() -> Path:
    return data_dir() / "logs" / "aura.log"


DEFAULT_SETTINGS: Dict[str, Any] = {
    # ---- general -----------------------------------------------------------
    "ui_language": "es",                # es | en   (later phases)
    "timezone": "America/Santiago",
    "ui_mode": "window",                # window | fullscreen | taskbar
    "theme": "night",                   # night | amber | ocean | forest | rose
    "voice_color": "#f2b36b",           # color del halo / animación de voz
    # ---- hotkey -----------------------------------------------------------
    # Format: "Ctrl+Alt+J". Parts: Ctrl/Alt/Shift/Win + key (letter, digit, F1..F24).
    "hotkey": "Ctrl+Alt+J",
    # Freno de emergencia global: corta voz, narración y cola proactiva.
    "stop_hotkey": "Ctrl+Alt+Shift+J",
    # ---- barra nativa tipo "spotlight" (PySide6, la que abre el atajo) ----
    # La barra es NATIVA (aura.qbar, pintada con QPainter): compacta por
    # defecto y el usuario la ajusta desde el panel de ajustes (/settings)
    # o aqui; bar_height ya no existe (es fija, una sola linea).
    "bar_width": 440,                   # ancho de la barra en px logicos
    # ---- Spotify (playlists del usuario) ----------------------------------
    # La integracion se puede apagar; la automatizacion de la interfaz
    # (boton "Play" del cliente) va APAGADA por defecto: es el paso que
    # mueve el mouse/invoke en la ventana de Spotify.
    "spotify_integration_enabled": True,
    "spotify_ui_automation": False,
    "spotify_uri_variant": "simple",     # simple | play | user
    "spotify_user": "",                  # usuario de Spotify (sesgo)
    # ---- startup ----------------------------------------------------------
    "autostart": False,
    "start_hidden": False,
    # ---- startup connection wave ------------------------------------------
    "connection_wave_enabled": True,
    "connection_wave_play_on": "every_start",  # every_start | windows_sign_in | reconnection | never
    "connection_wave_duration": "normal",      # short (1.8 s) | normal (2.5 s)
    "connection_wave_origin": "bar_position",  # bar_position | center
    "connection_wave_monitors": "all",         # all | cursor
    "connection_wave_sound": False,
    "connection_wave_status_text": False,
    "connection_wave_last_played_at": 0.0,
    "connection_wave_last_connection_ok": None,
    # ---- voice ---------------------------------------------------------------
    "voice_enabled": False,
    "voice_rate": 1.0,
    "voice_volume": 1.0,
    "voice_id": None,                   # never hardcode voice names
    "tts_engine": "edge",               # edge | sapi | kokoro (edge = voz neuronal por defecto)
    "edge_voice": "",                   # vacio: detectar voz es-* dinamicamente
    "edge_speed": 1.0,                  # 0.5 .. 2.0
    "edge_pitch": 0.0,                  # Hz sobre la voz base, -50 .. 50
    "tts_volume": 1.0,                  # 0 .. 1
    "tts_warmup": False,  # Precarga del motor de voz: costaba ~170 MB privados SIEMPRE residente; off arranca ligero (la 1ra frase tarda ~5 s una vez por sesion). Kokoro se libera en idle igualmente (tts_idle_release_seconds)                 # carga el motor al arrancar: la primera frase no espera
    "tts_idle_release_seconds": 240.0,  # 4 min sin hablar antes de soltar el motor (recrear Kokoro cuesta ~5 s); antes 600 — retenia el modelo pesado en RAM 10 min
    "voice_call_idle_end_seconds": 300.0,
    "voice_call_turn_silence_seconds": 0.8,
    # ---- voz natural (suena y conversa mejor; fase actual) ------------------
    # Texto hablado: normalizacion + diccionario de pronunciacion (SQLite).
# Solo el camino del oido usa esto: la charla escrita queda intacta.
    "voice_reply_style": "short",       # short | chatty (modo charla)
    "persona_sociability": "normal",    # reserved | normal | expressive
    "persona_humor": "off",             # off | light | normal
    # Preset "habla clara": un pelin mas lento y separado a proposito.
    "tts_slow_for_clarity": False,
    # ---- provedores de voz extra (activos con su clave/modelo) --------------
    "elevenlabs_voice": "21m00Tcm4TlvDq8ikWAM",   # Rachel, voz publica de ElevenLabs
    "elevenlabs_model": "eleven_multilingual_v2",
    "openai_voice": "nova",             # voices: nova, alloy, echo, fable, onyx, shimmer
    "piper_voice": "",                  # ej: es_ES-fetherston-low; vacio = usar el unico modelo descargado
    # ---- permisos de acceso (aura/access.py) --------------------------------
    "grants": {                         # nada abierto de antemano: tu firms
        "open_apps_full": False,
        "screen_vision": False,
        "screen_watch": False,
    },
    "private_apps": [],                 # nunca capturar ni comentar estas ventanas
    "screen_watch_seconds": 8.0,        # cada cuanto mira el modo vigia

    # ---- agente acotado (aura/agent.py) -----------------------------------
    # Topes duros por tarea: el agente se detiene y lo dice al alcanzarlos.
    "agent_max_steps": 6,               # pasos maximos por tarea
    "agent_max_calls": 8,               # llamadas maximas al modelo
    "agent_max_seconds": 70,            # tiempo maximo por tarea
    "agent_max_tokens": 14000,          # presupuesto de tokens por tarea
    "skill_enabled": {},                # skills habilitadas; faltantes = activas
    "skill_confirmations": {},          # confirmacion por skill; faltantes = activa
    "skill_permissions": [],            # permisos concedidos explicitamente
    "advanced_mode_enabled": True,      # PowerShell solo tras mostrar y confirmar
    # ---- cerebro ------------------------------------------------------------
    "llm_streaming": True,              # hablar la primera frase mientras el cerebro escribe
    # ---- animacion de audio (overlay sin ventana) ---------------------------
    "overlay_enabled": True,
    "overlay_style": "waveform",        # waveform | orb
    "overlay_position": "center",       # center | taskbar (compacto, a la izquierda)
    "overlay_color": "#FFB25B",
    "overlay_screen": "primary",        # primary | cursor (monitor donde esta el mouse)
    "kokoro_voice": "ef_dora",          # es voices: ef_dora (f), em_alex (m), em_santa (m)
    "kokoro_speed": 1.0,                # 0.5 .. 2.0
    "push_to_talk_enabled": True,
    "wake_word_enabled": True,          # compatibility mirror of input mode
    "wake_word_sensitivity": 0.5,
    "followup_window_seconds": 8,
    "voice_input_mode": "wake_word",    # hands-free; say "Aura" to speak
    "voice_hotkey": "Ctrl+Alt+K",
    # ---- oído (STT) -------------------------------------------------------
    # Prompt corto de vocabulario: Whisper lo usa como texto previo y acierta
    # más con nombres propios. Vacío = sin sesgo. Para máxima precisión con
    # acentos fuertes o ruido, `stt_model` acepta "whisper-large-v3" (algo
    # más lento y caro que turbo, pero con menor tasa de error).
    "stt_model": stt_mod.GROQ_MODEL,
    "stt_language": "es",
    "stt_context_prompt": stt_mod.DEFAULT_CONTEXT_PROMPT,
    "stt_pause_threshold": 0.7,        # segundos de silencio que cierran frase
    "power_commands_enabled": True,
    # ---- sesión de trabajo ("es hora de trabajar" / "finalizar tarea") ----
    # Abre el entorno y cierra lo que distrae; editable aquí sin tocar código.
    # El cierre es SUAVE (WM_CLOSE): una app con cambios sin guardar puede
    # preguntar antes de cerrarse.
    "work_session": dict(workmode.DEFAULT_WORK_SESSION),
    "persona_prompt": DEFAULT_PERSONA_PROMPT,
    "acknowledgements": list(DEFAULT_ACKNOWLEDGEMENTS),
    # ---- memoria de conversaciones (permanente y LOCAL) ---------------------
    # La tabla `messages` guarda toda la charla; `messages_fts` la indexa para
    # recuperar fragmentos cuando vengan al caso (presupuesto amplio y acotado).
    "memory": {
        "enabled": True,        # recuperar charlas pasadas en cada mensaje
        "history_turns": 20,    # turnos recientes en RAM (user + aura)
        "history_chars": 14000, # presupuesto de ventana activa reciente
        "max_message_chars": 2000,  # tope por mensaje en la ventana activa
        "recall_items": 8,      # conversaciones maximas por mensaje
        "recall_chars": 4000,   # presupuesto para turnos relacionados
        "auto_facts": True,     # aprender hechos y resumir hilo (usa el cerebro)
        "fact_batch": 4,        # cada cuantos turnos revisa/resume la charla
        "context_tokens": 1200, # presupuesto para hechos y resumenes
        "embeddings_enabled": True,  # retrieval hibrido local (BM25 + vectores)
    },
    # ---- narracion del trabajo en curso (Parte A) ---------------------------
    # silent = nada | minimal = inicio de trabajos largos + resultado final |
    # normal = hallazgos importantes + pasos clave | chatty = mas comentario.
    # Las frases salen de plantillas (cero llamadas al LLM).
    "narration": {
        "verbosity": "normal",
        "min_gap_seconds": 7.0,      # separacion minima entre lineas de un trabajo
        "max_midtask_lines": 4,      # tope de lineas a mitad de tarea
        "start_expected_seconds": 3.0,   # no narro arranques instantaneos
        "stale_after_seconds": 55.0,     # "sigo en eso" si el trabajo calla
        "stale_max": 1,
        "speak_trivial_finals": False,
    },
    # ---- presencia local; solo hay un temporizador de siguiente transición --
    "presence": {
        "enabled": True,
        "attentive_after_seconds": 120.0,
        "rest_after_seconds": 600.0,
    },
    # Recordatorios voluntarios de hidratación: se habilitan explícitamente.
    # No fijan un objetivo médico ni miden mililitros.
    "hydration": {
        "enabled": False,
        "wake_time": "08:00",
        "sleep_time": "22:00",
        "prompts_per_day": 4,
    },
    # La cola solo usa tareas que el usuario agregó y solo se procesa en
    # AUSENTE-TRABAJANDO. Los límites son techos duros del ejecutor.
    "autonomous_work": {
        "enabled": True,
        "max_hourly_runs": 4,
        "max_daily_runs": 12,
        "max_task_seconds": 70.0,
        "max_llm_calls": 8,
        "max_tokens": 14000,
        "keep_awake": False,
    },
    # ---- voz proactiva (Parte B): APAGADA hasta que el usuario la active ----
    # Ningun disparador corre con esto en false. Ver aura/proactive.py.
    "proactive": {
        "enabled": False,               # first-run notice explains; never auto-on
        "onboarded": False,             # one-time, privacy-first explanation
        "talkativeness": "normal",       # less | normal | more
        "daily_cap": 8,
        "hourly_cap": 4,
        "min_gap_seconds": 900.0,
        "ignored_interventions": 0,
        "checkin_declined_until": 0.0,
        "checkin_decline_cooldown_seconds": 3600.0,
        "delivery_history": [],
        "recent_phrase_hashes": [],
        "quiet_hours": {"enabled": True, "start": "22:30", "end": "07:30"},
        "dnd_until": 0.0,
        "away_threshold_seconds": 600.0,
        "followup_seconds": 10.0,
        "fullscreen_suppression": True,
        "sound_cue": False,
        "voice_volume": 1.0,
        "gmail_interval_minutes": 15,
        "gmail_vip_rules": [],
        "muted_triggers": [],
        "delivered": {},
        "watches": [],
        "triggers": {
            "reminders": {"enabled": True, "speak": True},
            "background_results": {"enabled": True, "speak": True},
            "integration_signals": {"enabled": True, "speak": True},
            "screen_context": {"enabled": True, "speak": True},
            "gmail_vip": {"enabled": False, "speak": False},
            "daily_briefing": {"enabled": True, "speak": True,
                               "time": "08:00", "llm_summary": False},
            "return_away": {"enabled": True, "speak": True},
            "wellness": {"enabled": False, "speak": True,
                         "interval_minutes": 90, "max_per_day": 3},
        },
    },
    "search_provider": "groq",
    # ---- integrations (all OFF until the user connects them) ---------------
    "integrations": {
        "notion": False,
        "ticktick": False,
        "spotify": False,
        "gmail": False,
        "google_calendar": False,
        "microsoft_calendar": False,
        "google_drive": False,
        "github": False,
        "notion_data_source_id": "",
        # pagina (no base de datos) donde caen las notas de "apunta en notion"
        "notion_notes_page_id": "",
        "ticktick_project_id": "",
    },
    # ---- MCP servers ------------------------------------------------------
    # Configuración por el usuario: cada servidor se identifica por `id`,
    # usa un transporte stdio o HTTP, y solo se habilita si `enabled` es true.
    # Aura no instala ni crea servidores por sí sola.
    "mcp_servers": [],
    # Alertas de directos: lista de streamers y deduplicación live/offline.
    "streamer_alerts": {
        "enabled": False,
        "watchers": [],
        "last_alerted": {},
    },
    # URL HTTPS del puente OAuth oficial de Aura; se asigna al publicar
    # el Worker y nunca contiene credenciales.
    "ticktick_oauth_broker_url": "",
    # ---- sync --------------------------------------------------------------
    "sync_interval_seconds": 300,       # low frequency polling default 5 min
    "sync_paused": False,
    # ---- LLM (model IDs are config, never hardcoded truths; phase 6) -------
    "llm": {
        "provider": "groq",             # groq | openrouter | local
        "groq_model": None,
        "openrouter_model": None,
        "local_base_url": "http://127.0.0.1:1234/v1",
        "local_model": "local-model",
        # No keys in this file. Keys go to Windows Credential Manager (keyring).
    },
    # ---- apps allowlist (built by launcher_defaults.on_first_run) ----------
    "apps": [],
    "brave_allowlist_migrated": False,
    # ---- updates ----------------------------------------------------------
    "update": {
        "enabled": True,
        "url": DEFAULT_UPDATE_MANIFEST_URL,
        "auto_download": True,          # stage on check; swap on next boot
        "check_seconds": 21600,         # 6 h between automatic checks
        "last_check": 0.0,
        "last_seen_version": "",
    },
}


class Settings:
    """Thread-safe JSON settings persisted under the data directory."""

    def __init__(self, path: Path | None = None):
        self._path = path or settings_path()
        self._lock = threading.RLock()
        self._values = json.loads(json.dumps(DEFAULT_SETTINGS))  # deep copy
        self.load()

    # -- persistence ---------------------------------------------------------
    def load(self) -> None:
        migrated_recall_defaults = False
        migrated_timezone = False
        with self._lock:
            if self._path.exists():
                try:
                    data = json.loads(self._path.read_text(encoding="utf-8"))
                except (ValueError, OSError):
                    # Corrupted settings: keep defaults, leave the file for inspection.
                    data = {}
                for key, value in data.items():
                    if key == "jarvis_mode":
                        continue
                    if key == "persona_prompt" \
                            and value == LEGACY_DEFAULT_PERSONA_PROMPT:
                        value = DEFAULT_PERSONA_PROMPT
                    if key in DEFAULT_SETTINGS and isinstance(value, dict):
                        self._values[key].update(value)
                    else:
                        self._values[key] = value
                update = self._values.get("update")
                if (isinstance(update, dict)
                        and update.get("enabled", True)
                        and not str(update.get("url", "") or "").strip()):
                    update["url"] = DEFAULT_UPDATE_MANIFEST_URL
                memory = self._values.get("memory")
                if isinstance(memory, dict):
                    raw_mem = data.get("memory") if isinstance(data.get("memory"), dict) else {}
                    if (memory.get("recall_items") in (4, 6)
                            and memory.get("recall_chars") in (1200, 2400)):
                        memory["recall_items"] = 8
                        memory["recall_chars"] = 4000
                        if raw_mem.get("fact_batch") in (None, 6):
                            memory["fact_batch"] = 4
                        if raw_mem.get("context_tokens") in (None, 384):
                            memory["context_tokens"] = 1200
                        if raw_mem.get("embeddings_enabled") in (None, False):
                            memory["embeddings_enabled"] = True
                        migrated_recall_defaults = True
                    elif raw_mem:
                        if raw_mem.get("fact_batch") == 6:
                            memory["fact_batch"] = 4
                            migrated_recall_defaults = True
                        if raw_mem.get("context_tokens") == 384:
                            memory["context_tokens"] = 1200
                            migrated_recall_defaults = True
                if self._values.get("timezone") == "America/Santo_Domingo":
                    self._values["timezone"] = "America/Santiago"
                    migrated_timezone = True
        if migrated_recall_defaults or migrated_timezone:
            self.save()

    def save(self) -> None:
        with self._lock:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._path.with_suffix(".tmp")
            tmp.write_text(
                json.dumps(self._values, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
            os.replace(tmp, self._path)

    # -- access --------------------------------------------------------------
    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            return self._values.get(key, default)

    def set(self, key: str, value: Any) -> None:
        with self._lock:
            self._values[key] = value
        self.save()

    def delete(self, key: str) -> None:
        with self._lock:
            self._values.pop(key, None)
        self.save()

    def all_values(self) -> Dict[str, Any]:
        with self._lock:
            return dict(self._values)

    def ensure_first_run_defaults(self) -> None:
        """Build the apps allowlist on first run (user-editable in settings.json)."""
        with self._lock:
            if not self._values.get("apps"):
                self._values["apps"] = launcher_defaults.discover()
                first = self._path  # mark first-run flag for future migrations
                _ = first
            self.save()
