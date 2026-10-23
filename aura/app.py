"""Application controller: wires settings, DB, launcher, router, hotkey, tray, UI.

Phase 2 additions: local task store with Spanish dates + memory seeding.
Everything touching integrations/TTS/LLM still returns honest Spanish
"not connected yet" messages instead of fake success.
"""

from __future__ import annotations

import argparse
import logging
import os
import re
import sqlite3
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

from aura import access
from aura import brain as brain_mod
from aura import audio as audio_mod
from aura import config, db, dates_es, hotkey, launcher, launcher_defaults, \
    integrations as integrations_mod, llm, mediasess, memory, prompt, router, \
    screen as screen_mod, spotaut, spotify_api as spotify_api_mod, \
    spotify_library as spotify_library_mod, \
    spotify_play as spotify_play_mod, spotify_uia as spotify_uia_mod, \
    persona, secrets as secrets_mod, singleinstance, \
    stt as stt_mod, tasks, tts, tray, updater as updater_mod, webserver
from aura.version import VERSION

# Ruido de charla en pedidos de musica: 'en spotify bro' / 'porfa'.
_MUSIC_NOISE_RE = re.compile(
    r"\ben\s+(?:mi\s+)?spotify\b|\bbro\b|\bporfa(?:vor)?\b|\bpls\b|"
    r"\bplease\b", re.IGNORECASE)


def clean_music_query(query: str) -> str:
    """"coding sesion en spotify bro" -> "coding sesion" (busqueda real)."""
    text = _MUSIC_NOISE_RE.sub(" ", query or "")
    return re.sub(r"\s+", " ", text).strip(" ,.?!:;")

# pedido de UNA LISTA del usuario ('playlist', 'lista', 'sesion'):
# sus listas privadas nunca salen en la web -> ruta teclado primero.
_PLAYLISTY_RE = re.compile(
    r"\b(?:mi\s+)?(?:playlist|lista|sesion|session|album)\b", re.IGNORECASE)

# Comandos de la biblioteca de playlists de Spotify (todo offline).
_SPOTIFY_SAVE_RE = re.compile(
    r"^\s*guarda\s+(?:esta\s+)?playlist\s+como\s+(?P<alias>.+?)\s*$",
    re.IGNORECASE)
_SPOTIFY_LIST_RE = re.compile(
    r"^\s*(?:mis\s+playlists|list(?:a|ame)?\s+(?:mis\s+)?playlists|"
    r"que\s+playlists\s+tengo)\s*[.?]?\s*$", re.IGNORECASE)
_SPOTIFY_RENAME_RE = re.compile(
    r"^\s*renombra\s+(?P<old>\S+)\s+a\s+(?P<new>.+?)\s*$", re.IGNORECASE)
_SPOTIFY_DELETE_RE = re.compile(
    r"^\s*(?:borra|elimina|quita)\s+(?:mi\s+)?playlist\s+(?P<alias>.+?)\s*$",
    re.IGNORECASE)
_SPOTIFY_CLIENT_RE = re.compile(
    r"^\s*spotify\s+(?:cliente|client)\s+(\S+)\s+(\S+)\s*$", re.IGNORECASE)
_SPOTIFY_DIAG_RE = re.compile(
    r"^\s*(?:diagnostico|diagnóstico)\s+(?:de\s+)?spotify\s*\.?\??$",
    re.IGNORECASE)
_SPOTIFY_STATUS_RE = re.compile(
    r"^\s*estado\s+de\s+spotify\s*\.?\??$", re.IGNORECASE)
_SPOTIFY_FORGET_RE = re.compile(
    r"^\s*(?:borra|elimina|olvida|quita)\s+(?:las\s+)?credenciales\s+"
    r"(?:de\s+)?spotify\s*\.?\??$", re.IGNORECASE)
_SPOTIFY_CONNECT_RE = re.compile(
    r"^\s*(?:conecta|conectar|autoriza|autorizar|vincula)\s+spotify\s*\.?\??$",
    re.IGNORECASE)
_SPOTIFY_DISCONNECT_RE = re.compile(
    r"^\s*(?:desconecta|desconectar|desvincula|salir\s+de)\s+spotify\s*\.?\??$",
    re.IGNORECASE)
_SPOTIFY_FAVORITES_RE = re.compile(
    r"^\s*(?:mis\s+favoritos|que\s+tengo\s+guardado|"
    r"lo\s+que\s+(?:tengo\s+)?(?:guardado|saved))\s*[.?]?\s*$",
    re.IGNORECASE)
# -- integraciones POR CUENTA (Notion/TickTick: OAuth como Spotify) ----------
# spotify tiene su bloque propio; estos cubren solo notion/ticktick
_INTEGRATION_CLIENT_RE = re.compile(
    r"^\s*(notion|ticktick)\s+(?:cliente|client)\s+(\S+)\s+(\S+)\s*$",
    re.IGNORECASE)
_INTEGRATION_CONNECT_RE = re.compile(
    r"^\s*(?:conecta|conectar|autoriza|autorizar|vincula)\s+"
    r"(notion|ticktick)\s*\.?\??$", re.IGNORECASE)
_INTEGRATION_DISCONNECT_RE = re.compile(
    r"^\s*(?:desconecta|desconectar|desvincula|salir\s+de)\s+"
    r"(notion|ticktick)\s*\.?\??$", re.IGNORECASE)
_INTEGRATION_FORGET_RE = re.compile(
    r"^\s*(?:borra|elimina|olvida|quita)\s+(?:las\s+)?credenciales\s+"
    r"(?:de\s+)?(notion|ticktick)\s*\.?\??$", re.IGNORECASE)
# 'busca la playlist X y guardala como Y' -> buscar por web + guardar
_SPOTIFY_SEARCH_SAVE_RE = re.compile(
    r"^\s*busca\s+(?P<q>.+?)\s+y\s+guarda(?:la|lo|me\s+lo)?\s+como\s+"
    r"(?P<alias>[^,]+?)\s*[.?]?\s*$", re.IGNORECASE)
# interruptores de la integracion (rapidos, sin LLM)
_SPOTIFY_UIA_ON_RE = re.compile(
    r"^\s*(?:activa|activa(?:r|me)?|prende|enciende)\s+"
    r"(?:la\s+)?automatizacion\s+(?:de\s+)?spotify\s*\.?\??$", re.IGNORECASE)
_SPOTIFY_UIA_OFF_RE = re.compile(
    r"^\s*(?:desactiva|desactiva(?:r|me)?|apaga|desconecta)\s+"
    r"(?:la\s+)?automatizacion\s+(?:de\s+)?spotify\s*\.?\??$", re.IGNORECASE)

def _title_matches(status: dict | None, query: str) -> bool:
    """True si el titulo sonando comparte palabras con el pedido."""
    if not status:
        return False
    words = {w for w in re.findall(r"[a-z0-9]+", (query or "").lower())
             if len(w) > 2 and w not in ("cancion", "playlist", "pon",
                                         "ponme", "reproduce", "escucha",
                                         "lista", "album", "musica")}
    title = (status.get("title") or "").lower()
    artist = (status.get("artist") or "").lower()
    return any(w in title or w in artist for w in words)

def _as_status(status) -> dict | None:
    """Shim de test/mokcs: solo dicts reales de mediasess cuentan."""
    return status if isinstance(status, dict) else None


def setup_logging() -> None:
    log_dir = config.log_path().parent
    log_dir.mkdir(parents=True, exist_ok=True)
    root_logger = logging.getLogger()
    # AURA_DEBUG=1 enseña el detalle fino (ventana, red, atajos) sin tocar el
    # código: el log normal se queda en INFO.
    root_logger.setLevel(logging.DEBUG if os.environ.get("AURA_DEBUG")
                         else logging.INFO)
    if not root_logger.handlers:
        handler = logging.FileHandler(config.log_path(), encoding="utf-8")
        handler.setFormatter(logging.Formatter(
            "%(asctime)s %(levelname)s %(name)s: %(message)s"))
        root_logger.addHandler(handler)
    if sys.stdout:  # console dev runs get realtime output too
        stream = logging.StreamHandler(sys.stdout)
        stream.setFormatter(logging.Formatter("[%(levelname)s] %(message)s"))
        root_logger.addHandler(stream)


HELP_TEXT = (
    "Comandos rapidos que ya funcionan (sin IA, sin internet):\n"
    "  - abre <app>            ej: abre Brave, abre VS Code o Discord\n"
    "  - agrega <cosa>         ej: agrega gym manana a las 6 (fechas opcionales)\n"
    "  - mis tareas / pendientes\n"
    "  - completa <tarea o numero>\n"
    "  - pasa <tarea> para <dia>   ej: pasa gym para el domingo\n"
    "  - silenciate / unmute   controlan la voz de Aura\n"
    "  - usa edge              voz neuronal gratis (viaja por internet)\n"
    "  - usa kokoro            cambia a la voz neural Kokoro (setup aparte)\n"
    "  - usa la voz de windows  vuelve a la voz SAPI del sistema\n"
    "  - detente / stop talking   cortan el habla al instante\n"
    "  - guarda la clave de groq <clave>   conecta el cerebro IA (Credential Manager)\n"
    "  - guarda la clave de github <token>   updates de repo privado (Credential Manager)\n"
    "  - guarda que prefiero X en tu memoria   recuerdos aprobados y locales\n"
    "  - que recuerdas de mi / que hiciste hoy / olvida X de tu memoria\n"
    "  - estado del cerebro / prueba el cerebro\n"
    "  - permite abrir todo      permiso para abrir CUALQUIER app/carpeta/archivo\n"
    "  - permite abrir <app>     agrega esa app a la lista (sin abrir todo)\n"
    "  - permite ver mi pantalla / ... en vivo    yo mirando tu pantalla\n"
    "  - mira mi pantalla / que ves     describo lo que hay (con permiso)\n"
    "  - mira mi pantalla y dime X      respondo TU pregunta mirando la pantalla\n"
    "  - deja de mirar           apaga el modo vigia\n"
    "  - investiga sobre <tema>  busco en internet y te lo explico (con cerebro)\n"
    "  - bloquea el pc           bloquea la sesion de Windows al instante\n"
    "  - apaga mi pc             te pregunto y con 'confirmo el apagado' lo hago\n"
    "  - cancela el apagado      anula un apagado pendiente\n"
    "  - revoca todo             quita todos mis permisos de golpe\n"
    "  - estado de permisos      lista lo que tengo activo\n"
    "  - busca actualizaciones    revisa el manifest configurado\n"
    "  - actualiza ahora          descarga la version nueva y la deja lista\n"
    "  - sincroniza ahora      sincroniza tareas conectadas en Ajustes\n"
    "  - conecta notion / ticktick   autorizacion POR CUENTA (una ventana del\n"
    "                            propio servicio y listo; 'notion cliente <id>\n"
    "                            <secreto>' las credenciales de tu app, 1 vez)\n"
    "  - conecta spotify       autorizo a Aura para buscar y guardar en tus favoritos\n"
    "  - agrega la playlist X a mis favoritos   busca en Spotify y la guarda\n"
    "  - mis favoritos         lo que tienes guardado en Spotify\n"
    "  - ayuda\n"
    "Con clave de IA lo conversacional se responde de verdad (y se habla);\n"
    "sin clave TAMBIEN contesto por voz que necesito para conectarla.\n"
    "Mis respuestas se hablan en español si hay voz instalada (botón ⏹ abajo)."
)
_KEYS_YES = ("si", "sí", "creala igual", "duplica", "dale", "ok")
_KEYS_NO = ("no", "cancelar", "mejor no", "dejalo", "ignora")


class AuraApp:
    def __init__(self) -> None:
        self._arg_parser = argparse.ArgumentParser(prog="AURA Desktop")
        self._arg_parser.add_argument("--show-window", action="store_true")
        self._arg_parser.add_argument("--windows-sign-in", action="store_true",
                                      help=argparse.SUPPRESS)
        self._arg_parser.add_argument("--smoke", type=int, metavar="SECONDS")
        self._arg_parser.add_argument("--demo", action="store_true",
                                      help="conversacion scripted de prueba")
        self._arg_parser.add_argument("--say", metavar="TEXT",
                                      help="hace hablar una frase al arrancar "
                                           "(prueba de voz automática)")
        self.arg_parser = self._arg_parser
        self.args = self._arg_parser.parse_args()

        setup_logging()
        self.log = logging.getLogger("aura.app")

        if not singleinstance.acquire():
            self._notify_already_running()
            raise SystemExit(0)

        self.db = db.Database(config.db_path())
        self.settings = config.Settings()
        apps = self.settings.get("apps") or launcher_defaults.discover()
        apps, brave_migrated = launcher_defaults.migrate_brave_allowlist(
            apps, bool(self.settings.get("brave_allowlist_migrated")))
        if apps != self.settings.get("apps"):
            self.settings.set("apps", apps)
        if brave_migrated and not self.settings.get("brave_allowlist_migrated"):
            self.settings.set("brave_allowlist_migrated", True)
        self.settings.save()

        self.memory = memory.MemoryStore(self.db)
        self.memory.seed_builtin_rules()
        self.tasks = tasks.TaskStore(self.db)
        self.apps = launcher.LauncherModule(self.settings.get("apps"),
                                            audit=self._audit)
        self._task_options: list[tasks.Task] = []
        self._pending_dup: dict | None = None
        self._screen_watcher: "screen_mod.ScreenWatcher | None" = None
        self._screen_lock = threading.Lock()   # 1 vision a la vez

        self.secrets = secrets_mod.SecretStore()
        self.integration_sync = integrations_mod.IntegrationSync(
            self.db, self.tasks, self.settings, self.secrets)
        self.brain = brain_mod.Brain(
            llm.LLMClient(self.secrets, self.settings),
            memory_store=self.memory, secret_store=self.secrets,
            settings=self.settings)
        self.updater = updater_mod.Updater(self)

        self.hotkey_worker = None
        self.voice_hotkey_worker = None
        self.tray = tray.Tray(self)
        self.version = VERSION
        self._status = ""
        self._shutdown_event = threading.Event()
        self.window = webserver.WebUiServer(self)
        self.tts = tts.SpeechWorker(self.settings,
                                    on_status=self._on_speaking_status,
                                    on_fallback=self._voice_fallback_note)
        self.stt = stt_mod.STTListener(
            backend="groq", secrets=self.secrets)
        self._listening = False
        self._followup_timer: threading.Timer | None = None
        self._pending_power: tuple[float, str] | None = None
        self._power_scheduled = False
        self._power_countdown_timers: list[threading.Timer] = []
        self._acknowledgements = persona.AcknowledgementPicker(
            self.settings.get("acknowledgements"))
        self.db.audit("app_start", "version=" + VERSION)
        # Biblioteca de playlists de Spotify (misma DB) + semilla sin
        # duplicar: el usuario puede anadir las suyas con un comando.
        self.spotify_library = spotify_library_mod.SpotifyLibrary(
            db_path=str(config.db_path()))
        self._pending_spotify: list[dict] = []
        self._pending_spotify_action = "play"
        self._pending_spotify_delete: str | None = None
        self._pending_spotify_save: tuple[str, str] | None = None
        self._pending_integration_pick: dict | None = None
        self._spotify_seed_library()

    # -- state read by the web UI ----------------------------------------------
    @property
    def status_line(self) -> str:
        return self._status

    @property
    def brain_ready(self) -> bool:
        return self.brain.llm.has_brain()

    # -- lifecycle -------------------------------------------------------------
    def run(self) -> None:
        audio_mod.play_start_sound()
        self.log.info("Aura Desktop %s starting (show_window=%s, smoke=%s, demo=%s)",
                      VERSION, self.args.show_window, self.args.smoke,
                      self.args.demo)
        try:
            self.window.start()            # local web ui (loopback only)
        except Exception:
            self.log.exception("web ui start failed")
            raise
        self._start_bar()              # barra nativa (antes del atajo)
        self._start_hotkey()
        self._start_connection_wave_check()
        self._start_overlay()          # animacion de voz (proceso aparte)
        self.tray.start()
        self._late(1500, self._log_hotkey_registration)
        self._late(25000, self._trim_resident_memory)
        if self.settings.get("tts_warmup", True):
            self._late(2500, self._warm_voice)
        if self.args.show_window:
            self._late(400, self.show_chat)
        if self.args.demo:
            self._schedule_demo()
        if self.args.say:
            self._late(900, self._say_greeting)
        if self.args.smoke:
            self._late(self.args.smoke * 1000, self.shutdown_from_tray)
        if not self.args.smoke and not self.args.demo:
            # periodic update check: one daemon thread every `check_seconds`
            self._late(4500, self._update_periodic)
            self._late(15000, self._integrations_periodic)

        # main thread parks here; worker threads wake it on exit
        self._shutdown_event.wait()
        self._shutdown()

    def _trim_resident_memory(self) -> None:
        """Recorta la RAM residente tras el boot (25 s: onda y barra listas).

        PySide6+numpy dejan paginas sucias (buffers de supersample de la
        sombra, tiles del wave) que el recolector suelta pero el working
        set no devuelve: el usuario ve memoria inflada en Task Manager.
        gc + SetProcessWorkingSetSize(-1,-1) la devuelve al sistema.
        """
        import gc

        gc.collect()
        if os.name == "nt":
            try:
                import ctypes

                kernel32 = ctypes.windll.kernel32
                kernel32.SetProcessWorkingSetSize(
                    kernel32.GetCurrentProcess(), -1, -1)
                self.log.info("resident memory trimmed after boot")
            except Exception:
                self.log.warning("working set trim failed", exc_info=True)

    def _start_overlay(self) -> None:
        """Lanza el overlay de audio: proceso aparte, invisible hasta que Aura habla.

        Recibe los niveles FFT por UDP local (127.0.0.1:8738). Si Aura se cierra,
        el overlay se apaga solo (vigila --parent-pid).
        """
        self._overlay_proc = None
        if not self.settings.get("overlay_enabled", True):
            return
        import subprocess

        cmd = [sys.executable]
        if getattr(sys, "frozen", False):
            cmd += ["--overlay"]
        else:
            cmd += ["-m", "aura.overlay_visualizer"]
        cmd += ["--parent-pid", str(os.getpid())]
        try:
            self._overlay_proc = subprocess.Popen(
                cmd, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            self.log.info("overlay de audio lanzado (pid=%s)",
                          self._overlay_proc.pid)
        except Exception:
            self.log.warning("no pude lanzar el overlay de audio",
                             exc_info=True)

    def _warm_voice(self) -> None:
        """Carga el motor de voz en segundo plano (tts.py: hilo de voz).

        Así la PRIMERA frase no espera los ~5 s que cuesta cargar Kokoro
        (o el arranque en frío de edge). Se puede apagar con
        'tts_warmup': false en settings.json.
        """
        try:
            self.tts.warm()
            self.log.info("tts warm-up pedido (motor=%s)",
                          self.settings.get("tts_engine"))
        except Exception:
            self.log.warning("tts warm-up failed", exc_info=True)

    def _late(self, delay_ms: int, action, *args) -> None:
        """One-shot scheduler (used to live on the Tk event loop)."""
        timer = threading.Timer(delay_ms / 1000, action, args=args)
        timer.daemon = True
        timer.start()
        return timer

    def _schedule_demo(self) -> None:
        """Scripted end-to-end test of the fast path (no app launching)."""
        script = [
            "agrega probar la integracion de vyncs manana a las 2 pm",
            "agrega gym",
            "agrega gym",          # duplicate -> dedup prompt
            "no",
            "mis tareas",
            "completa gym",
            "pasa probar la integracion de vyncs para el domingo",
            "completa lo que no existe",
            "cual es el clima de hoy",
        ]
        for step, text in enumerate(script):
            self._late(800 + 700 * step, self.handle_user_text, text)

    def _start_bar(self) -> None:
        """Barra rapida NATIVA (PySide6): se crea oculta y vive en su hilo.

        El atajo la abre al instante (sin proceso ni WebView2); Enter manda
        el texto al MISMO camino de siempre (handle_user_text). Si Qt no
        pudiera arrancar NO cae a ninguna ventana web: avisa por bandeja y
        el usuario decide (tray -> Abrir chat) si quiere la ventana.
        """
        self.bar = None
        try:
            from aura import qbar

            controller = qbar.BarController(
                self.handle_user_text,
                bar_w=self.settings.get("bar_width"),
                on_connection_wave_started=self._connection_wave_started,
                on_setting=self._apply_native_setting,
                get_setting=self._get_native_setting,
                open_web=self.open_web_settings)
            if controller.start():
                self.bar = controller
                self.log.info("barra nativa lista (PySide6)")
            else:
                self.log.warning("barra nativa no disponible; sin barra "
                                 "web de respaldo (WebView2 eliminado). "
                                 "Rescate manual: tray -> Abrir chat.")
        except Exception:
            self.log.warning("barra nativa fallo al arrancar", exc_info=True)
            self.bar = None

    def _start_hotkey(self) -> None:
        combo = self.settings.get("hotkey")

        def on_activate() -> None:
            self.log.info("hotkey trigger: %s received",
                          self.settings.get("hotkey"))
            bar = getattr(self, "bar", None)
            if bar is not None and bar.ready:
                bar.toggle()
            else:
                # NUNCA abrimos la ventana web como barra: AURA no lanza
                # WebView2 por si sola. Aviso honesto en bandeja.
                self.log.info("hotkey: barra nativa aun no lista; sin "
                              "fallback web")
                self.tray.notify("La barra esta arrancando, damela "
                                 "un par de segundos.")

        def on_error(message: str) -> None:
            self.log.error("hotkey: %s", message)
            self.tray.notify(message)
            self.set_status("Atajo no disponible")
        self.hotkey_worker = hotkey.HotkeyWorker(combo, on_activate, on_error)
        self.hotkey_worker.start()
        voice_mode = self.settings.get("voice_input_mode", "push_to_talk")
        if voice_mode == "push_to_talk" \
                and self.settings.get("push_to_talk_enabled", True):
            voice_combo = self.settings.get("voice_hotkey", "Ctrl+Alt+K")

            def on_voice_error(message: str) -> None:
                self.log.error("voice hotkey: %s", message)
                self.tray.notify(message)

            self.voice_hotkey_worker = hotkey.HotkeyWorker(
                voice_combo, self.toggle_listening, on_voice_error)
            self.voice_hotkey_worker.start()

    def _log_hotkey_registration(self) -> None:
        combo = self.settings.get("hotkey")
        ok = self.hotkey_worker.registered_ok
        self.log.info("hotkey registration check: combo=%s registered=%s",
                      combo, ok)
        if ok:
            self.set_status("Atajo: " + combo)

    def _start_connection_wave_check(self) -> None:
        mode = self.settings.get("connection_wave_play_on", "every_start")
        if (not self.settings.get("connection_wave_enabled", True)
                or mode == "never"
                or (mode == "windows_sign_in"
                    and not self.args.windows_sign_in)):
            return
        self._connection_check_thread = threading.Thread(
            target=self._check_connection_and_play_wave,
            name="aura-startup-connection", daemon=True)
        self._connection_check_thread.start()

    def _check_connection_and_play_wave(self) -> None:
        from aura import connection_wave

        hotkey_worker = self.hotkey_worker
        deadline = time.monotonic() + 15.0
        while (hotkey_worker is not None
               and hotkey_worker.is_alive()
               and not hotkey_worker.registered_ok
               and time.monotonic() < deadline
               and not self._shutdown_event.is_set()):
            time.sleep(0.05)
        if hotkey_worker is None or not hotkey_worker.registered_ok:
            self.log.info("connection wave skipped reason=hotkey_not_registered")
            return

        try:
            connected = self.brain.llm.check_connection(timeout=3.0)
        except Exception:
            self.log.warning("startup provider check failed", exc_info=True)
            connected = False

        previous = self.settings.get("connection_wave_last_connection_ok")
        previous = None if previous is None else bool(previous)
        self.settings.set("connection_wave_last_connection_ok", connected)
        play, reason = connection_wave.decide_play(
            self.settings.all_values(), connection_ok=connected,
            previous_connection_ok=previous,
            windows_sign_in=bool(self.args.windows_sign_in),
            now=time.time(),
            fullscreen=connection_wave.foreground_is_fullscreen())
        if not play:
            self.log.info("connection wave skipped reason=%s", reason)
            return
        bar = getattr(self, "bar", None)
        if bar is None or not bar.ready or self._shutdown_event.is_set():
            self.log.info("connection wave skipped reason=qt_bar_unavailable")
            return
        wave_settings = self.settings.all_values()
        wave_settings["voice_muted_user"] = bool(
            self.settings.get("voice_muted_user", False))
        bar.play_connection_wave(wave_settings)
        self.log.info("connection wave started")

    def _connection_wave_started(self, started_at: float) -> None:
        self.settings.set("connection_wave_last_played_at", started_at)

    def shutdown_from_tray(self) -> None:
        self._shutdown_event.set()

    def _shutdown(self) -> None:
        self.log.info("shutting down")
        if self._screen_watcher is not None:
            try:
                self._screen_watcher.stop()
            except Exception:
                self.log.warning("screen watcher stop ignored", exc_info=True)
        if self.hotkey_worker:
            self.hotkey_worker.stop()
        if self.voice_hotkey_worker:
            self.voice_hotkey_worker.stop()
        self._cancel_followup_timer()
        self._cancel_power_countdown_timers()
        bar = getattr(self, "bar", None)
        if bar is not None:
            try:
                bar.stop()
            except Exception:
                self.log.warning("bar stop ignored", exc_info=True)
        try:
            self.window.stop()
        except Exception:
            self.log.warning("web ui shutdown ignored", exc_info=True)
        try:
            self.tts.shutdown()
        except Exception:
            self.log.warning("tts shutdown ignored", exc_info=True)
        proc = getattr(self, "_overlay_proc", None)
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                self.log.warning("overlay shutdown ignored", exc_info=True)
        try:
            self.stt.stop_continuous()
        except Exception:
            self.log.warning("stt stop ignored", exc_info=True)
        try:
            self.tray.stop()
        finally:
            self.db.audit("app_exit")
            self.db.close()
        singleinstance.release()

    # -- tray actions -----------------------------------------------------------
    def open_web_settings(self) -> None:
        """Abre la web de ajustes (ahoran: Notion / TickTick / claves API).

        Es la puerta desde la barra nativa y la bandeja: la web SI tiene
        las secciones de integraciones; el panel nativo la enlaza.
        """
        port = int(self.settings.get("web_port") or 8737)
        url = f"http://localhost:{port}/#settings"
        try:
            import webbrowser

            if not webbrowser.open(url, new=2):
                raise RuntimeError("no navegador")
            self.db.audit("web_settings_open", "ok=true")
        except Exception:
            self.log.warning("ajustes web no se pudieron abrir", exc_info=True)
            self.tray.notify(f"Abre manualmente: {url}")

    def show_chat(self) -> None:
        self.window.open_or_wake()

    def show_help(self) -> None:
        self.show_chat()
        self.window.append("system", HELP_TEXT)

    def tray_sync_now(self) -> None:
        self.show_chat()
        threading.Thread(target=self._sync_integrations,
                         name="aura-sync", daemon=True).start()

    def tray_sync_toggle(self) -> None:
        paused = bool(self.settings.get("sync_paused"))
        self.settings.set("sync_paused", not paused)

    def _integrations_periodic(self) -> None:
        try:
            if (not self.settings.get("sync_paused")
                    and self.integration_sync.configured_adapters()):
                threading.Thread(
                    target=self._sync_integrations,
                    args=(True,), name="aura-sync", daemon=True).start()
        except Exception:
            self.log.warning("integration status check failed", exc_info=True)
        interval = max(60, int(self.settings.get(
            "sync_interval_seconds", 300)))
        self._late(interval * 1000, self._integrations_periodic)

    def _sync_integrations(self, quiet: bool = False) -> None:
        if self.settings.get("sync_paused"):
            if not quiet:
                self._chat_message("system", "La sincronizacion esta pausada.")
            return
        if not quiet:
            self._chat_message("system", "Sincronizando tareas...")
        try:
            result = self.integration_sync.sync()
        except integrations_mod.IntegrationError as exc:
            self.log.warning("task sync incomplete: %s", exc)
            self.db.audit("sync_error", str(exc)[:500])
            if not quiet:
                self._chat_message("system", str(exc))
            else:
                self.tray.notify("Error de sincronizacion: " + str(exc)[:180])
            return
        except Exception:
            self.log.exception("task sync failed")
            self.db.audit("sync_error", "error interno; revisa el log local")
            if not quiet:
                self._chat_message(
                    "system", "No pude completar la sincronizacion. "
                    "Revisa el log local para ver el detalle.")
            else:
                self.tray.notify(
                    "Error interno de sincronizacion; revisa el log de AURA.")
            return
        self.db.audit("sync_success", result)
        if not quiet:
            self._chat_message("system", result)

    def tray_check_updates(self) -> None:
        self.show_chat()
        threading.Thread(target=self._update_step, args=("check",),
                         name="aura-update", daemon=True).start()

    # -- updates ---------------------------------------------------------------
    def _update_periodic(self) -> None:
        threading.Thread(target=self._update_step, args=("check", True),
                         name="aura-update", daemon=True).start()
        self._late(self.updater.interval_seconds() * 1000,
                   self._update_periodic)

    def _update_step(self, step: str,
                     quiet_when_current: bool = False) -> None:
        if step == "check":
            reply = self.updater.check_now(
                quiet_when_current=quiet_when_current)
        else:
            reply = self.updater.install_now()
        self._finish_update_step(reply)

    def _finish_update_step(self, reply) -> None:
        if reply.toast:
            self.tray.notify(reply.toast)
        if reply.message:
            self._chat_message("system", reply.message)

    def _audit(self, event: str, detail: str) -> None:
        self.db.audit(event, detail)

    def _chat_message(self, role: str, text: str, *, speak: bool | None = None,
                      say_text: str | None = None) -> None:
        def deliver() -> None:
            self.db.add_message(role, text)
            self.window.append(role, text)
        self.window.post(deliver)
        # Con streaming la voz ya salio frase a frase (speak=False): aqui
        # queda solo la persistencia y el chequeo del historial.
        want = (role == "aura") if speak is None else speak
        if want:
            # say_text: se PERSISTE el texto largo pero se HABLA el corto
            # (los avisos de "guarda la clave" en letra completa son para
            # leer, no para oirlos enteros).
            self.tts.say(say_text or persona.spoken_version(text))

    def _on_speaking_status(self, speaking: bool) -> None:
        if speaking:
            self._cancel_followup_timer()
        elif self._listening:
            self._arm_followup_window()
        self.window.speaking(speaking)
        self.set_status("🔊 hablando…" if speaking
                        else "Atajo: " + self.settings.get("hotkey"))

    def set_status(self, text: str) -> None:
        self._status = text
        self.window.set_status(text)

    def stop_voice(self) -> None:
        """Stop button / hotkey helper: cancel current speech now."""
        self.tts.stop()
        self.db.audit("speech_stop", "user")

    # -- micrófono (voz -> texto) -------------------------------------------
    def toggle_listening(self) -> None:
        """Enciende/apaga la escucha continua del micrófono."""
        if self._listening:
            self._cancel_followup_timer()
            self.stt.stop_continuous()
            self._listening = False
            self.window.listening(False)
            self._chat_message("system", "Micrófono apagado.")
            return
        mode = self.settings.get("voice_input_mode", "push_to_talk")
        if mode == "off":
            self._chat_message("system", "La entrada de voz está apagada en Ajustes.")
            return
        if mode == "wake_word":
            self._chat_message(
                "system",
                "El modo de palabra de activación todavía no está disponible. "
                "No activé el micrófono.")
            return
        if not self.stt.available():
            self._chat_message("system", self.stt.init_error())
            return
        self.stt.start_continuous(
            on_text=self._on_stt_text,
            on_error=self._on_stt_error)
        self._listening = True
        self.window.listening(True)
        self._chat_message(
            "system", "Micrófono encendido. Habla cuando quieras.")

    def _on_stt_text(self, text: str) -> None:
        """El micrófono reconoció una frase: se muestra y se procesa."""
        self._chat_message("user", text)
        self.handle_user_text(text)
        self._arm_followup_window()

    def _on_stt_error(self, message: str) -> None:
        """Error honesto del reconocimiento de voz (no se silencia)."""
        if message.startswith("Para transcribir voz") \
                or message.startswith("Groq rechazó la clave"):
            self._listening = False
            self.window.listening(False)
        self._chat_message("system", f"Voz: {message}")

    def _arm_followup_window(self) -> None:
        self._cancel_followup_timer()
        if not self._listening:
            return
        try:
            seconds = float(self.settings.get("followup_window_seconds", 8))
        except (TypeError, ValueError):
            seconds = 8.0
        seconds = max(1.0, min(60.0, seconds))
        timer = threading.Timer(seconds, self._pause_after_followup)
        timer.daemon = True
        self._followup_timer = timer
        timer.start()

    def _cancel_followup_timer(self) -> None:
        timer = self._followup_timer
        self._followup_timer = None
        if timer is not None:
            timer.cancel()

    def _pause_after_followup(self) -> None:
        if not self._listening:
            return
        self._listening = False
        self.stt.stop_continuous()
        self.window.listening(False)
        self._chat_message(
            "system", "Pausé el micrófono. Usa Ctrl+Alt+K para volver a hablar.")

    # -- voice engine switching -------------------------------------------------
    def _set_voice_engine(self, engine: str) -> None:
        engine = (engine or "").strip().lower()
        if engine == "kokoro":
            from aura import kokoro_engine

            if not kokoro_engine.models_present() \
                    or not kokoro_engine.deps_present():
                self._chat_message(
                    "system",
                    "Kokoro no esta lista todavia en esta maquina: "
                    + kokoro_engine.setup_instructions()
                    + ". Sigo hablando con la voz de Windows.")
                return
            self.settings.set("tts_engine", "kokoro")
            voice = self.settings.get("kokoro_voice") or "ef_dora"
            self.tts.reset_engine()
            self._chat_message(
                "aura",
                "Listo, cambio a la voz Kokoro («" + voice + "»). La "
                "primera frase carga el modelo y tarda unos segundos; en "
                "reposo queda liviana igual.")
            self.db.audit("voice_engine", "kokoro")
            return
        if engine == "edge":
            self.settings.set("tts_engine", "edge")
            self.tts.reset_engine()
            self._chat_message(
                "aura",
                "Listo, cambio a la voz neuronal (viaja por internet; si no "
                "hay red caigo a la voz de Windows).")
            self.db.audit("voice_engine", "edge")
            return
        self.settings.set("tts_engine", "sapi")
        self.tts.reset_engine()
        self._chat_message("aura", "Vuelta a la voz de Windows.")
        self.db.audit("voice_engine", "sapi")

    def _voice_fallback_note(self, message: str) -> None:
        """La voz falló: aviso honesto (tts.py ya nombra el motor real)."""
        if getattr(self, "_voice_note_sent", False):
            return
        self._voice_note_sent = True
        self._chat_message("system", message)

    # -- chat input ------------------------------------------------------------
    def handle_user_text(self, raw: str) -> None:
        cleaned = prompt.strip_wake_prefix(raw).strip()

        # /settings y primos: comando de UI, no viaja al cerebro (la barra
        # nativa no pasa por el JS de la ventana vieja).
        if self.SETTINGS_COMMANDS and \
                cleaned.lower().rstrip("!") in self.SETTINGS_COMMANDS:
            self._audit("intent_decision",
                        "intent=settings_panel decision=fast_path")
            self._open_settings_panel()
            return

        secret = self.brain.secret_command(cleaned)
        memory_request = memory.parse_memory_command(cleaned)
        displayed_input = cleaned
        if (memory_request is not None and memory_request.action in
                ("save", "save_then_act", "forget")
                and memory.is_sensitive_content(memory_request.content)):
            displayed_input = "Solicitud de memoria con contenido sensible omitido."
        self._chat_message(
            "user", self._mask_secret_command(cleaned) if secret.handled
            else displayed_input)

        if secret.handled:
            if secret.thread_needed:
                self.window.append(
                    "system", "Probando el cerebro contra el proveedor...")
                threading.Thread(target=self._run_brain_test,
                                 name="aura-brain-test",
                                 daemon=True).start()
                return
            self._chat_message("system", secret.message)
            return

        if memory_request is not None:
            continue_request = self._handle_memory_command(memory_request)
            if not continue_request:
                return
            cleaned = memory_request.remaining_text

        if getattr(self, "_pending_integration_pick", None) is not None:
            self._handle_integration_pick(cleaned)
            self._audit("intent_decision",
                        "intent=integration_pick decision=fast_path")
            return

        if self._pending_spotify and self._spotify_pick_candidate(cleaned):
            self._audit("intent_decision",
                        "intent=spotify_choice decision=fast_path")
            return

        if self._spotify_library_command(cleaned):
            self._audit("intent_decision",
                        "intent=spotify_library decision=fast_path")
            return

        if self._integration_account_command(cleaned):
            self._audit("intent_decision",
                        "intent=integration_account decision=fast_path")
            return

        if self._pending_dup is not None:
            self._handle_pending_dup_answer(cleaned)
            return
        if self._pending_power is not None:
            answer = prompt.normalize(cleaned)
            if answer in {"si", "si confirmo", "confirmo"}:
                threading.Thread(target=self._power_confirm,
                                 name="aura-power", daemon=True).start()
                return
            if answer in {"no", "no gracias", "mejor no"}:
                action = self._pending_power[1]
                self._pending_power = None
                self._audit("power", f"{action} confirmation declined")
                self._chat_message("aura", "Dale, no haré nada.")
                return

        update = self.updater.command(cleaned)
        if update.handled:
            self._audit("intent_decision", "intent=updates decision=fast_path")
            if update.thread_needed:
                threading.Thread(target=self._update_step,
                                 args=(update.thread_step,),
                                 name="aura-update", daemon=True).start()
            else:
                self._finish_update_step(update)
            return

        command = router.route(cleaned)
        if command is not None:
            self._audit("intent_decision",
                        f"intent={command.intent} decision=fast_path")
            threading.Thread(target=self._execute, args=(command,),
                             name="aura-handler", daemon=True).start()
            return

        self._audit("intent_decision", "intent=unknown decision=needs_llm")
        threading.Thread(target=self._brain_step, args=(cleaned,),
                         name="aura-brain", daemon=True).start()

    @staticmethod
    def _mask_secret_command(text: str) -> str:
        return re.sub(r"(clave de (?:groq|openrouter|elevenlabs|openai|"
                      r"github))\s*[:;\s]*\s*\S+",
                      r"\1 ***", text, flags=re.IGNORECASE)

    def _handle_memory_command(self, request: memory.MemoryCommand) -> bool:
        """Handle explicit memory requests; return whether normal routing continues."""
        if request.action in ("save", "save_then_act"):
            try:
                item_id, created = self.memory.remember(request.content)
            except ValueError as exc:
                self._chat_message("aura", str(exc))
                return False
            if request.action == "save_then_act":
                saved = "Anoté el pedido en tu memoria" if created \
                    else "Ese pedido ya estaba en tu memoria"
                self._chat_message(
                    "aura", f"{saved}: «{request.content}». Ahora voy a intentarlo.")
                return True
            if created:
                self._chat_message(
                    "aura", f"Listo, lo guardé en tu memoria (#{item_id}): "
                    f"«{request.content}».")
            else:
                self._chat_message(
                    "aura", f"Ya lo tenía guardado en tu memoria: "
                    f"«{request.content}».")
            return False

        if request.action == "list":
            items = self.memory.items(active_only=True)
            approved = [item for item in items if item.approved]
            actions = self.memory.recent_actions(limit=10)
            if not approved and not actions:
                self._chat_message(
                    "aura", "Todavía no tengo recuerdos guardados. Puedes "
                    "decirme: «guarda que prefiero X en tu memoria».")
                return False
            lines = [
                f"{index}. [{item.kind}] {item.content}"
                for index, item in enumerate(approved[:20], start=1)
            ]
            remaining = len(approved) - len(lines)
            if remaining:
                lines.append(f"… y {remaining} más.")
            if actions:
                lines.append("Cambios recientes confirmados:")
                lines.extend(f"- {action.summary}" for action in actions)
            self._chat_message(
                "aura", "Esto tengo guardado:\n" + "\n".join(lines))
            return False

        if request.action == "activity":
            since = None
            if request.content == "today":
                local_now = datetime.now().astimezone()
                since = local_now.replace(
                    hour=0, minute=0, second=0, microsecond=0
                ).timestamp()
            actions = self.memory.recent_actions(limit=10, since=since)
            if not actions:
                self._chat_message(
                    "aura", "Todavía no tengo cambios de tareas confirmados "
                    "en mi memoria.")
                return False
            lines = [f"- {action.summary}" for action in actions]
            self._chat_message(
                "aura", "Estos son los cambios recientes que confirmé:\n"
                + "\n".join(lines))
            return False

        if request.action == "search":
            facts = self.memory.search_items(request.content, limit=10)
            actions = self.memory.relevant_actions(request.content, limit=10)
            if not facts and not actions:
                self._chat_message(
                    "aura", f"No tengo guardado nada sobre «{request.content}».")
                return False
            lines = [f"- [{item.kind}] {item.content}" for item in facts]
            lines.extend(f"- {item.summary}" for item in actions)
            self._chat_message(
                "aura", f"Esto recuerdo de «{request.content}»:\n"
                + "\n".join(lines))
            return False

        if request.action == "forget":
            removed = self.memory.forget_matching(request.content)
            if removed:
                self._chat_message(
                    "aura", f"Olvidé {removed} recuerdo(s) relacionado(s) con "
                    f"«{request.content}».")
            else:
                self._chat_message(
                    "aura", f"No encontré un recuerdo que coincida con "
                    f"«{request.content}».")
            return False

        self.log.error("unknown memory command action: %s", request.action)
        self._chat_message("system", "No pude procesar ese comando de memoria.")
        return False

    def _bar_thinking(self, on: bool) -> None:
        """Marca de 'pensando' en la barra nativa (barata y segura en hilo)."""
        bar = getattr(self, "bar", None)
        if bar is not None and bar.ready:
            try:
                bar.set_thinking(on)
            except Exception:
                pass

    def _brain_step(self, text: str) -> None:
        """LLM second pass in a worker thread; the UI never blocks.

        Modo streaming (settings 'llm_streaming', default true): el cerebro
        escribe y cada frase completa se habla AL MOMENTO con SentenceBuffer
        (Aura empieza a hablar en la primera frase, no cuando termina). La
        ruta clasica queda de respaldo: si el streaming falla o esta apagado
        se usa handle_fallback como siempre.
        """
        self._bar_thinking(True)
        result = None
        spoken = 0          # frases ya habladas en vivo por el stream
        try:
            if self.settings.get("llm_streaming", True) \
                    and self.brain.llm.has_brain():
                reply = self.brain.stream_reply(text)
                for sentence in reply.sentences:
                    self.tts.say(persona.spoken_version(
                        sentence, max_sentences=1))
                    spoken += 1
                result = reply.result
        except Exception:
            self.log.warning("brain streaming failed; ruta clasica",
                             exc_info=True)
            result = None
        if result is None:
            if spoken:
                # el stream cayo a mitad y ya hablo frases: no repetir todo
                result = brain_mod.FallbackResult(
                    message="La respuesta se cortó a mitad; lo que ya dije "
                            "queda. Prítame otra vez para terminar.",
                    spoken=brain_mod.spoken_stream_cut(),
                    source="llm_error", audit="brain_stream_crash")
            else:
                result = self.brain.handle_fallback(text)
        if result.audit:
            self._audit("intent_decision", result.audit)
        if result.command is not None:
            self._bar_thinking(False)
            self._execute(result.command)
            return
        # El detalle largo SIEMPRE queda en el chat; pero ahora el texto de
        # voz corto (result.spoken) se HABLA: antes los errores del cerebro
        # y el "sin clave" eran mudos y parecia que Aura era sorda.
        role = "aura" if result.source == "llm" else "system"
        if spoken:
            # ya se habla en vivo: solo persistencia + historial, sin voz
            self.window.post(
                lambda: (self.db.add_message(role, result.message),
                         self.window.append(role, result.message)))
        else:
            self._chat_message(role, result.message,
                               say_text=result.spoken or None,
                               speak=True if result.spoken else None)
        self._bar_thinking(False)

    def _run_brain_test(self) -> None:
        message = self.brain.test_brain()
        self._audit("brain_test", message.splitlines()[0])
        self._chat_message("aura", message)

    # -- investigar (cerebro + busqueda web real cuando esta conectado) --------
    def _research(self, topic: str) -> None:
        if not topic:
            self._chat_message("aura",
                               "Sobre que quieres que investigue? "
                               "Digame: investiga sobre <tema>.")
            return
        self.set_status("🔎 investigando: " + topic[:42])
        self._bar_thinking(True)
        reply = self.brain.research_reply(topic)
        spoken = 0
        try:
            for sentence in reply.sentences:
                self.tts.say(persona.spoken_version(
                    sentence, max_sentences=1))
                spoken += 1
        except Exception:
            self.log.warning("research speak failed", exc_info=True)
        result = reply.result
        if result is None:            # por seguridad: nunca sin resultado
            result = brain_mod.FallbackResult(
                message="La investigación no terminó bien; inténtalo de nuevo.",
                source="llm_error", audit="research_no_result")
        if result.audit:
            self._audit("intent_decision", result.audit)
        role = "aura" if result.source == "llm" else "system"
        if spoken:
            self.window.post(
                lambda: (self.db.add_message(role, result.message),
                         self.window.append(role, result.message)))
        else:
            self._chat_message(role, result.message,
                               say_text=result.spoken or None,
                               speak=True if result.spoken else None)
        self._bar_thinking(False)
        self.set_status("Atajo: " + self.settings.get("hotkey"))

    # -- energia del PC: acciones fijas de Windows (jamas shell arbitraria) ----
    POWER_CONFIRM_WINDOW_S = 120.0    # pedir confirmacion expira en 2 min
    POWER_GRACE_S = 30                # periodo fijo tras la confirmacion

    def _power_off(self, mins: str = "") -> None:
        self._power_request("shutdown")

    def _power_request(self, action: str) -> None:
        if not self.settings.get("power_commands_enabled", True):
            self._chat_message(
                "aura", "Los comandos de energía están desactivados en Ajustes.")
            return
        if self._power_scheduled:
            self._chat_message(
                "aura", "Ya hay una cuenta regresiva activa. Di «cancela» "
                "antes de pedir otra acción.")
            return
        if action not in {"shutdown", "restart", "sleep"}:
            raise ValueError("power action is not allowlisted")
        self._pending_power = (time.monotonic(), action)
        label = {"shutdown": "apague", "restart": "reinicie",
                 "sleep": "suspenda"}[action]
        self._chat_message(
            "aura",
            f"No puedo detectar si tienes trabajo sin guardar. ¿Seguro que "
            f"{label} la PC? Di «sí» para confirmar o «no» para dejarlo.")
        self._audit("power", f"{action} pedido; esperando confirmacion")

    def _power_confirm(self, expected_action: str | None = None) -> None:
        pend = getattr(self, "_pending_power", None)
        if pend is None or time.monotonic() - pend[0] > self.POWER_CONFIRM_WINDOW_S:
            self._pending_power = None
            self._chat_message(
                "aura",
                "No hay ningun apagado esperando confirmacion. Pidemelo "
                "otra vez: 'apaga mi pc'.")
            return
        action = pend[1]
        if expected_action is not None and action != expected_action:
            self._chat_message(
                "aura", "La confirmación no coincide con lo que pediste. "
                "Di «sí» si quieres confirmar la acción pendiente.")
            return
        if not self.settings.get("power_commands_enabled", True):
            self._pending_power = None
            self._chat_message(
                "aura", "Los comandos de energía se desactivaron; no haré nada.")
            return
        if action == "sleep":
            try:
                proc = subprocess.run(
                    ["rundll32.exe", "powrprof.dll,SetSuspendState",
                     "0,1,0"],
                    capture_output=True, text=True, timeout=15)
            except (OSError, subprocess.SubprocessError) as exc:
                self._pending_power = None
                self.log.warning("sleep command failed", exc_info=True)
                self._chat_message("aura", "No pude suspender la PC: " + str(exc))
                return
            self._pending_power = None
            if proc.returncode == 0:
                self._audit("power", "sleep confirmado y ejecutado")
                self._chat_message("aura", "La PC entró en suspensión.")
            else:
                self._audit("power", f"sleep fallo rc={proc.returncode}")
                self._chat_message("aura", "Windows no pudo suspender la PC.")
            return
        switch = "/r" if action == "restart" else "/s"
        comment = ("Aura: reinicio pedido por ti" if action == "restart"
                   else "Aura: apagado pedido por ti")
        try:
            proc = subprocess.run(
                ["shutdown", switch, "/t", str(self.POWER_GRACE_S),
                 "/c", comment],
                capture_output=True, text=True, timeout=15)
        except (OSError, subprocess.SubprocessError) as exc:
            self.log.warning("shutdown command failed", exc_info=True)
            self._chat_message(
                "aura", "No pude programar la acción de energía: " + str(exc))
            self._pending_power = None
            return
        self._pending_power = None
        if proc.returncode == 1190:
            self._chat_message(
                "aura",
                "Ya había una acción de energía programada; no la toqué. "
                "Dime «cancela» si quieres anularla.")
            return
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "").strip()
            self._audit("power", f"{action} fallo rc={proc.returncode}")
            self._chat_message(
                "aura", "Windows no aceptó la acción de energía. " + err)
            return
        self._power_scheduled = True
        self._schedule_power_countdown(action)
        label = "reinicio" if action == "restart" else "apagado"
        self._chat_message(
            "aura",
            f"Windows confirmó el {label}: quedan treinta segundos. Si te "
            "arrepientes, di «cancela» y lo anulo.")
        self._audit("power", f"{action} programado t={self.POWER_GRACE_S}s")

    def _schedule_power_countdown(self, action: str) -> None:
        self._cancel_power_countdown_timers()
        label = "reinicio" if action == "restart" else "apagado"
        for delay, remaining in ((20, "diez"), (25, "cinco")):
            timer = threading.Timer(
                delay, self._power_countdown_notice,
                args=(action, remaining, label))
            timer.daemon = True
            self._power_countdown_timers.append(timer)
            timer.start()

    def _power_countdown_notice(self, action: str, remaining: str,
                               label: str) -> None:
        if self._power_scheduled:
            self._chat_message(
                "aura", f"Quedan {remaining} segundos para el {label}. "
                "Di «cancela» para detenerlo.")

    def _cancel_power_countdown_timers(self) -> None:
        for timer in getattr(self, "_power_countdown_timers", []):
            timer.cancel()
        self._power_countdown_timers = []

    def _power_cancel(self) -> None:
        if self._pending_power is not None and not self._power_scheduled:
            action = self._pending_power[1]
            self._pending_power = None
            self._audit("power", f"{action} confirmation cancelled")
            self._chat_message("aura", "Dale, no haré nada.")
            return
        try:
            proc = subprocess.run(
                ["shutdown", "/a"], capture_output=True, text=True, timeout=15)
        except (OSError, subprocess.SubprocessError) as exc:
            self.log.warning("shutdown abort failed", exc_info=True)
            self._audit("power", "cancelar fallo al invocar shutdown /a")
            self._chat_message("aura", "No pude abortar el apagado: "
                                        + str(exc))
            return
        if proc.returncode == 0:
            self._cancel_power_countdown_timers()
            self._power_scheduled = False
            self._pending_power = None
            self._chat_message("aura",
                               "Cancelado. Seguimos contigo.")
            self._audit("power", "shutdown cancelado por el usuario")
        else:
            self._audit("power", "cancelacion solicitada; sin accion pendiente")
            self._chat_message("aura",
                               "No habia ningun apagado pendiente para "
                               "cancelar.")

    def _power_lock(self) -> None:
        if not self.settings.get("power_commands_enabled", True):
            self._chat_message(
                "aura", "Los comandos de energía están desactivados en Ajustes.")
            return
        import ctypes
        ok = bool(ctypes.windll.user32.LockWorkStation())
        self._audit("power", "lock=%s" % ok)
        if ok:
            self._chat_message("aura", "Listo, equipo bloqueado.")
        else:
            self._chat_message("aura",
                               "No pude bloquear el equipo ahora mismo; "
                               "intentalo con Win+L.")

    def _handle_pending_dup_answer(self, cleaned: str) -> None:
        payload = self._pending_dup
        view = cleaned.lower().strip()
        if view in _KEYS_YES:
            self._pending_dup = None
            self._flow_create(payload["title"], dates_es.DueDate(
                payload["due_utc"], None, payload["has_time"],
                payload["due_display"]), force=True)
        elif view in _KEYS_NO:
            self._pending_dup = None
            self._chat_message("aura", "Ok, no la agrego.")
        else:
            self._pending_dup = None   # user moved on; fallback to routing
            command = router.route(cleaned)
            if command is not None:
                self._audit("intent_decision",
                            f"intent={command.intent} decision=fast_path")
                threading.Thread(target=self._execute, args=(command,),
                                 name="aura-handler", daemon=True).start()

    def _task_number_pick(self, text_digit: str) -> tasks.Task | None:
        try:
            idx = int(text_digit) - 1
        except ValueError:
            return None
        if 0 <= idx < len(self._task_options):
            return self._task_options[idx]
        return None

    def _execute(self, command: router.Command) -> None:
        intent = command.intent
        if intent == "open_app":
            self._open_app(command.arg,
                           extra_arg=command.slots.get("extra_args") or None)
        elif intent == "open_url":
            self._open_url(command.arg)
        elif intent == "open_folder":
            self._open_folder(command.arg)
        elif intent == "close_app":
            self._close_app(command.arg)
        elif intent == "media":
            self._media(command.arg)
        elif intent == "now_playing":
            self._now_playing()
        elif intent == "spotify_favorite":
            self._spotify_save_flow(
                command.arg,
                remove=(command.slots.get("action") == "remove"))
        elif intent == "spotify_search":
            self._spotify_search_and_play(command.arg)
        elif intent == "play_music":
            self._play_music(command.arg,
                             kind=command.slots.get("kind") or "")
        elif intent == "web_search":
            self._web_search(command.arg)
        elif intent == "create_task":
            due, cleaned = dates_es.parse_due(
                command.arg, self.settings.get("timezone"))
            title = cleaned.strip(" ,;.") or command.arg
            self._note_decision(command, title)
            self._flow_create(title, due)
        elif intent == "list_tasks":
            self._reply_pending_list()
        elif intent == "complete_task":
            self._flow_complete(command.arg)
        elif intent == "reschedule_task":
            rawdue = command.slots.get("due_raw", "")
            due, _ = dates_es.parse_due(rawdue, self.settings.get("timezone"))
            self._flow_reschedule(command.arg, due, rawdue)
        elif intent == "sync_now":
            self._sync_integrations()
        elif intent == "mute":
            want_muted = command.arg == "on"
            self.tts.set_muted(want_muted)
            msg = ("Voz silenciada (se recuerda entre sesiones)."
                   if want_muted else "Voz activada de nuevo.")
            self._chat_message("system", msg)
        elif intent == "stop_speech":
            self.tts.stop()
            self._chat_message("system", "Voz detenida.")
        elif intent == "help":
            self.show_help()
        elif intent == "set_voice_engine":
            self._set_voice_engine(command.arg)
        elif intent == "greet":
            self._chat_message("aura",
                               "¡Hey! Aquí estoy. ¿Qué hacemos?")
        elif intent == "how_are_you":
            self._chat_message("aura",
                               "Todo tranquilo por aquí, lista para ayudarte. "
                               "¿Y tú, cómo vas?")
        elif intent == "who_are_you":
            self._chat_message(
                "aura", "Soy Aura, tu asistente de escritorio. Puedo ayudarte "
                        "con tareas y abrir apps autorizadas; con la IA "
                        "conectada también puedo conversar e investigar.")
        elif intent == "research":
            self._research(command.arg)
        elif intent == "power_off":
            self._power_off(command.slots.get("mins"))
        elif intent == "power_restart":
            self._power_request("restart")
        elif intent == "power_sleep":
            self._power_request("sleep")
        elif intent == "power_confirm":
            self._power_confirm(expected_action="shutdown")
        elif intent == "power_cancel":
            self._power_cancel()
        elif intent == "power_lock":
            self._power_lock()
        elif intent == "grant":
            self._grant(command.arg)
        elif intent == "grant_app":
            self._grant_app(command.arg)
        elif intent == "revoke":
            self._revoke(command.arg)
        elif intent == "grants_status":
            self._chat_message("system", access.status_lines(
                self._grants(),
                "( estos permisos viven en tu settings.json y cada uso "
                "queda en el log local )"))
        elif intent == "screen_look":
            self._screen_look()
        elif intent == "screen_ask":
            self._screen_ask(command.arg)
        elif intent == "screen_watch":
            self._screen_watch()
        elif intent == "screen_stop":
            self._screen_stop()
        else:  # pragma: no cover
            self.log.warning("Unhandled intent: %s", intent)

    def _note_decision(self, command: "router.Command", title: str) -> None:
        self.db.execute(
            "INSERT INTO intent_log (ts, user_text, intent, decision, "
            "outcome) VALUES (?, ?, ?, ?, ?)",
            (time.time(), command.arg, command.intent,
             "fast_path", title))

    def _flow_create(self, title: str, due: dates_es.DueDate,
                     force: bool = False) -> None:
        normed = tasks.norm(title)
        similar = self.tasks.similar(normed)
        if similar is not None and not force:
            self._pending_dup = {
                "title": title,
                "due_utc": due.iso_utc,
                "has_time": due.has_time,
                "due_display": due.display,
            }
            self._chat_message(
                "aura",
                f"Ya tengo algo casi igual: «{similar.title}» "
                f"({similar.status}). ¿Te lo pongo de nuevo igual o mejor "
                "no? ( si / no )")
            return

        self._pending_dup = None
        task = self.tasks.create_raw(
            title,
            due_utc=due.iso_utc if due.iso_utc else None,
            has_time=due.has_time,
            due_display=due.display,
        )
        if task.title == title and task.status == "pending":
            self._record_task_change(
                "task_created", task, "pending",
                f"AURA creó la tarea «{task.title}»"
                + (f" para {due.display}" if due.iso_utc else "") + ".")
        when = f" para {due.display}" if due.iso_utc else ""
        pending_count = len(self.tasks.list_pending())
        self.window.event("task_created", task.title)
        self._chat_message(
            "aura",
            f"{self._acknowledgements.next()}. Ya quedó: «{task.title}»"
            f"{when} ( pendientes: {pending_count} ).")

    def _flow_complete(self, query: str) -> None:
        if query.strip().isdigit() and self._task_options:
            picked = self._task_number_pick(query.strip())
            if picked is None:
                self._chat_message("aura", "Ese numero no aplica a la lista "
                                   "de opciones anterior.")
                return
            task = picked
            self._task_options = []
        else:
            try:
                task = self.tasks.unique_match(query)
            except tasks.AmbiguousMatch as exc:
                self._task_options = list(exc.tasks)
                lines = [f"  {i + 1}. {t.title}"
                         for i, t in enumerate(exc.tasks)]
                self._chat_message(
                    "aura",
                    "Varias parecen ser esa:\n" + "\n".join(lines)
                    + "\nDime el numero ('completa 2') o el nombre.")
                return
            self._task_options = []
        if task is None:
            pend = self.tasks.list_pending()
            summary = ", ".join(f"«{t.title}»" for t in pend[:5]) or "( vacio )"
            self._chat_message(
                "aura",
                f"No encontré «{query}». Pendientes ahora: {summary}")
            return
        done = self.tasks.complete(task.id)
        if done.status == "completed":
            self._record_task_change(
                "task_completed", done, "completed",
                f"AURA completó la tarea «{done.title}».")
        self.window.event("task_done", done.title)
        self._chat_message("aura",
                           f"{self._acknowledgements.next()}. «{done.title}» "
                           "ya quedó completada en AURA.")

    def _flow_reschedule(self, target: str, due: dates_es.DueDate,
                         rawdue: str = "") -> None:
        if not due.iso_utc:
            self._chat_message(
                "aura",
                f"No entendi la fecha «{rawdue or target}»... dime otra vez "
                "como 'pasa gym para el viernes'.")
            return
        try:
            task = self.tasks.unique_match(target)
        except tasks.AmbiguousMatch as exc:
            self._task_options = list(exc.tasks)
            lines = [f"  {i + 1}. {t.title}" for i, t in enumerate(exc.tasks)]
            self._chat_message("aura", "¿Cual de estas?\n" + "\n".join(lines))
            return
        if task is None:
            self._chat_message("aura",
                               f"No hallé tarea «{target}» pendiente. "
                               "Ve tus pendientes con 'mis tareas'.")
            return
        previous = task.due_display or "sin fecha"
        moved = self.tasks.reschedule(task.id, due.iso_utc, due.has_time,
                                      due.display)
        if moved.due_utc == due.iso_utc and moved.status == "pending":
            self._record_task_change(
                "task_rescheduled", moved, "pending",
                f"AURA cambió «{moved.title}» a "
                f"{moved.due_display or moved.due_utc}.")
        self.window.event("task_rescheduled", moved.title)
        self._chat_message(
            "aura",
            f"{self._acknowledgements.next()}. «{moved.title}» pasa a "
            f"{moved.due_display or moved.due_utc} (antes: {previous}).")

    def _record_task_change(self, action: str, task: tasks.Task,
                            expected_status: str, summary: str) -> None:
        """Persist only a task change that can be re-read and verified."""
        row = self.tasks.db.query_one(
            "SELECT title, status, due_utc FROM tasks WHERE id=?", (task.id,))
        if row is None or row["title"] != task.title \
                or row["status"] != expected_status \
                or row["due_utc"] != task.due_utc:
            self.log.warning("verified task change was not added to memory")
            self._chat_message(
                "system", "La tarea cambió, pero no pude confirmarla en la "
                "memoria local.")
            return
        try:
            self.memory.record_action(
                action, task.title, summary, verified=True)
        except (ValueError, sqlite3.Error):
            self.log.warning("verified task change could not be remembered",
                             exc_info=True)
            self._chat_message(
                "system", "La tarea quedó actualizada, pero no pude guardar "
                "el cambio en la memoria local.")

    def _reply_pending_list(self) -> None:
        pend = self.tasks.list_pending()
        if not pend:
            self._chat_message(
                "aura", "Nada pendiente por ahora. Cáfe o descanso, tu elige.")
            return
        self._task_options = list(pend)
        lines = []
        for i, task in enumerate(pend[:8]):
            when = f" — {task.due_display}" if task.due_display else ""
            lines.append(f"  {i + 1}. {task.title}{when}")
        more = "" if len(pend) <= 8 else f"\n  ( y {len(pend) - 8} mas )"
        self._chat_message(
            "aura",
            f"Tienes {len(pend)} pendiente(s):\n" + "\n".join(lines) + more)

    def _open_app(self, alias: str, extra_arg: str | None = None) -> None:
        # 1) lista de siempre (no necesita permiso extra)
        if self.apps.resolve(alias) is not None:
            self._chat_message("aura", f"Abriendo {alias}...")

            def worker() -> None:
                try:
                    result = self.apps.launch(alias, extra_arg=extra_arg)
                except launcher.LauncherError as exc:
                    self.db.audit("intent_decision",
                                  "intent=open_app decision=not_in_allowlist")
                    self._chat_message("system", str(exc), speak=True)
                    return
                self._post_launch_result(result, alias)
            threading.Thread(target=worker, name="aura-launch",
                             daemon=True).start()
            return
        # 2) fuera de la lista: SOLO con el permiso explicito tuyo
        if access.is_granted(self._grants(), access.GRANT_OPEN_APPS_FULL):
            self._open_unrestricted(alias)
            return
        # 3) sin permiso: aviso honesto que dice COMO darlo (tambien en VOZ:
        #    si no hay ventana abierta el error visual se pierde)
        try:
            self.apps.launch(alias)
        except launcher.LauncherError as exc:
            self.db.audit("intent_decision",
                          "intent=open_app decision=not_in_allowlist")
            self._chat_message("system", str(exc), speak=True)

    _URL_RE = re.compile(r"^https?://\S+$", re.IGNORECASE)

    # /settings y primos (mismos aliases que en la webui)
    SETTINGS_COMMANDS = frozenset({
        "/settings", "/ajustes", "/config", "/opciones",
        "/configuracion", "/preferencias",
    })

    def _open_settings_panel(self) -> None:
        """Ajustes NATIVOS: la barra se expande con su panel propio.

        Cero WebView2 (la ventana web vieja fue eliminada). Si la barra
        nativa aun no arranco, se lo digo honesto en vez de fallar en
        silencio.
        """
        bar = getattr(self, "bar", None)
        if bar is not None and getattr(bar, "ready", False):
            bar.show_settings_panel()
            return
        self._chat_message(
            "system",
            "La barra nativa esta arrancando; dame unos segundos y "
            "vuelve a pedirme los ajustes.", speak=True)

    def _get_native_setting(self, key: str) -> Any:
        """Valor actual para el panel de ajustes de la barra."""
        try:
            if key.startswith("grants:"):
                grants = self.settings.get("grants") or {}
                return bool(grants.get(key.split(":", 1)[1], False))
            return self.settings.get(key)
        except Exception:
            return None

    RESTART_KEYS = frozenset({
        "hotkey", "voice_hotkey", "overlay_enabled", "overlay_style",
        "connection_wave_enabled", "connection_wave_sound",
        "connection_wave_play_on", "connection_wave_duration",
        "connection_wave_origin", "connection_wave_monitors", "tts_warmup",
    })

    def _apply_native_setting(self, full_key: str, value: Any) -> None:
        """Persiste un cambio hecho DESDE el panel de la barra (hilo Qt)."""
        key, _, sub = full_key.partition(":")
        try:
            old = self.settings.get(key)
            if sub:
                grants = dict(old or {})
                if bool(grants.get(sub, False)) == bool(value):
                    return
                grants[sub] = bool(value)
                self.settings.set(key, grants)
            else:
                if old == value:
                    return
                self.settings.set(key, value)
        except Exception:
            self.log.warning("guardar ajuste %s fallo", full_key,
                             exc_info=True)
            return
        self.window.post(lambda: self.db.audit(
            "settings_panel", f"{key}{('.' + sub) if sub else ''}={value}"))
        if key in self.RESTART_KEYS:
            self._chat_message(
                "system",
                "Guardado. Ese ajuste aplica cuando reinicies AURA.",
                speak=True)

    # -- Spotify: API real (playlists privadas + Me gusta) --------------------
    # -- Spotify: biblioteca del usuario, busqueda y reproduccion -----------
    def _spotify_enabled(self) -> bool:
        """La integracion de Spotify se puede apagar en Ajustes."""
        try:
            return bool(self.settings.get("spotify_integration_enabled", True))
        except AttributeError:
            return True

    def _spotify_ui_enabled(self) -> bool:
        """La automatizacion de la interfaz (boton Play) va APAGADA por
        defecto: se activa en Ajustes (spotify_ui_automation)."""
        try:
            return bool(self.settings.get("spotify_ui_automation", False))
        except AttributeError:
            return False

    def _spotify_variant(self) -> str:
        """Variante de URI que funciona en esta maquina (settings)."""
        try:
            variant = (self.settings.get("spotify_uri_variant") or "simple")
        except AttributeError:
            variant = "simple"
        return variant if variant in ("simple", "play", "user") else "simple"

    def _spotify_credentials(self) -> tuple[str, str]:
        """Client ID y secret de la app (Credential Manager, nunca logs)."""
        try:
            client = self.secrets.get_integration_oauth_client("spotify")
        except Exception:
            return ("", "")
        if not isinstance(client, (tuple, list)) or len(client) != 2:
            return ("", "")
        first, second = client
        if not isinstance(first, str) or not isinstance(second, str):
            return ("", "")
        return (first.strip(), second.strip())

    def _spotify_user_connected(self) -> bool:
        """True si el usuario ya autorizo a AURA (token de login)."""
        try:
            return bool(self.secrets.get_integration_secret("spotify"))
        except Exception:
            return False

    def _spotify_catalog(self) -> spotify_api_mod.SpotifyCatalog:
        client_id, client_secret = self._spotify_credentials()
        return spotify_api_mod.SpotifyCatalog(client_id, client_secret)

    def _spotify_library(self) -> spotify_library_mod.SpotifyLibrary:
        """Biblioteca de playlists del usuario (misma base de datos)."""
        library = getattr(self, "spotify_library", None)
        if library is None:
            library = spotify_library_mod.SpotifyLibrary(
                db_path=str(config.db_path()))
            self.spotify_library = library
        return library

    def _spotify_seed_library(self) -> None:
        """Siembra la biblioteca sin duplicar (al arrancar)."""
        try:
            result = self._spotify_library().seed()
            if result.get("added"):
                self.db.audit("spotify_library",
                              f"seeded={len(result['added'])}")
        except Exception:
            self.log.warning("no se pudo sembrar la biblioteca de Spotify",
                             exc_info=True)

    # -- busqueda difusa + eleccion ----------------------------------------
    def _spotify_resolve(self, clean: str,
                         catalog: bool = True) -> dict | None:
        """Resuelve el pedido a una playlist concreta.

        Devuelve {"kind": "library"|"search"|"track", ...} o None si no hay
        nada que hacer todavia (p. ej. hay que preguntarle al usuario).
        catalog=False: solo mira la biblioteca (sin red) — para decidir
        rapido si el pedido es una playlist o una cancion.
        """
        library = self._spotify_library()
        matches = library.match(clean)
        strong = [m for m in matches if m["score"] >= 0.8]
        if len(strong) == 1:
            return {"kind": "library", "playlist": strong[0],
                    "candidates": strong}
        if len(strong) > 1:
            return {"kind": "ask", "candidates": strong}
        if matches:
            # hay parecido pero no claro: se pregunta
            return {"kind": "ask", "candidates": matches[:3]}
        if not catalog:
            return None
        # catalogo de Spotify (solo lectura, sin login)
        if self._spotify_enabled() and self._spotify_credentials()[0]:
            catalog_api = self._spotify_catalog()
            try:
                results = catalog_api.search(clean, kind="playlist", limit=5)
            except spotify_api_mod.SpotifyError as exc:
                self.db.audit("spotify_search", f"error={exc}")
                results = []
            if results:
                return {"kind": "search", "candidates": results}
        return None

    def _spotify_ask_which(self, candidates: list[dict]) -> None:
        """Pregunta corta para desempatar."""
        names = []
        for item in candidates[:3]:
            label = item.get("display_name") or item.get("name") or ""
            owner = item.get("owner") or ""
            names.append(f"{label} ({owner})" if owner else label)
        self._pending_spotify = list(candidates)
        self._chat_message(
            "system",
            "¿" + " o ".join(names) + "?", speak=True)
        self.db.audit("spotify_choice", f"asked={len(candidates)}")

    def _spotify_pick_candidate(self, text: str) -> bool:
        """El usuario eligio uno de los candidatos (o dijo 'la primera')."""
        pending = getattr(self, "_pending_spotify", None)
        if not pending:
            return False
        raw = (text or "").strip().lower()
        first = bool(re.search(r"\b(la\s+primera|el\s+primero|primera)\b", raw))
        chosen = None
        if first:
            chosen = pending[0]
        else:
            for item in pending:
                label = (item.get("display_name") or item.get("name") or "")
                if label and label.lower() in raw:
                    chosen = item
                    break
        if chosen is None:
            for item in pending:
                label = (item.get("display_name")
                         or item.get("name") or "").lower()
                if label and (label in raw or raw in label):
                    chosen = item
                    break
        if chosen is None:
            return False
        self._pending_spotify = None
        action = getattr(self, "_pending_spotify_action", "play")
        if action == "save":
            self._spotify_save_item(chosen, remove=False)
            return True
        if action == "remove":
            self._spotify_save_item(chosen, remove=True)
            return True
        playlist_id = chosen.get("spotify_id") or chosen.get("id")
        name = chosen.get("display_name") or chosen.get("name") or ""
        self._play_spotify_playlist(playlist_id, name,
                                    source=chosen.get("kind", "search"))
        if playlist_id and spotify_library_mod.is_valid_id(playlist_id):
            self._spotify_offer_save(playlist_id, name)
        return True

    # -- reproduccion verificada -------------------------------------------
    def _play_spotify_playlist(self, playlist_id: str, display_name: str,
                               source: str = "library") -> None:
        """Abre la playlist en Spotify y la pone sonando (verificado)."""
        if not spotify_library_mod.is_valid_id(playlist_id or ""):
            self._chat_message(
                "system",
                "Ese id de playlist no es valido; no voy a abrir cosas "
                "raras.", speak=True)
            return
        self._chat_message(
            "system", f"Abriendo '{display_name or playlist_id}'...",
            speak=True)
        self.db.audit("music_play",
                      f"playlist={playlist_id} name={display_name!r} "
                      f"source={source}")

        def worker() -> None:
            result = spotify_play_mod.play_playlist(
                playlist_id, display_name,
                ui_automation=self._spotify_ui_enabled(),
                variant=self._spotify_variant(),
                launch=not spotaut.find_spotify_hwnd())
            if result.ok and result.status:
                title = result.status.get("title") or ""
                artist = result.status.get("artist") or ""
                self._chat_message(
                    "system",
                    f"Sonando: {title}" + (f" de {artist}" if artist else "")
                    + f". Puse tu playlist '{display_name}'.",
                    speak=True)
                self.db.audit("music_play",
                              f"verified={result.step} title={title}")
                try:
                    self._spotify_library().mark_played(playlist_id)
                except Exception:
                    pass
                return
            # fallo: se dice QUE paso, sin inventar
            self.db.audit("music_play",
                          f"failed={result.step} status={result.status}")
            self._chat_message(
                "system",
                f"Abri '{display_name or playlist_id}' en tu Spotify pero no "
                f"pude confirmar que este sonando ({result.message}).",
                speak=True)

        threading.Thread(target=worker, name="aura-spotify-play",
                         daemon=True).start()

    # -- integraciones por cuenta (Notion/TickTick: OAuth como Spotify) ------
    def _integration_display(self, service: str) -> str:
        return {"notion": "Notion", "ticktick": "TickTick"}.get(
            service, service.capitalize())

    def _integration_guidance(self, service: str) -> str:
        """Donde registrar la app (client id/secret) para conectar por cuenta."""
        if service == "notion":
            return ("Registra la app UNA vez en notion.so -> Mi integraciones "
                    "(nueva integracion publica) y copia el Client ID y el "
                    "Client Secret. Luego escribeme: "
                    f"notion cliente <id> <secreto>. Es lo mismo que AURA ya "
                    "te pide para Spotify: lo pegas una vez y nunca mas.")
        return ("Registra la app UNA vez en el portal de TickTick "
                "(developer.ticktick.com -> TickTick API) y copia el "
                "Client ID y el Secret. Luego escribeme: "
                f"ticktick cliente <id> <secreto>. Es lo mismo que AURA ya "
                "te pide para Spotify: lo pegas una vez y nunca mas.")

    def _set_integration_target(self, service: str, key: str,
                                value: str) -> None:
        cfg = dict(self.settings.get("integrations", {}))
        cfg[key] = value
        cfg[service] = True
        self.settings.set("integrations", cfg)

    def _integration_account_command(self, text: str) -> bool:
        """Alta/baja/conexion POR CUENTA de Notion y TickTick (con OAuth).

        Mirrors the spotify client flow: credentials once (Credential
        Manager), 'conecta X' opens the SERVICE'S OWN consent page (the
        browser window the service requires; AURA never opens a web UI),
        and the post-connection destination is chosen chatting, by name.
        """
        match = _INTEGRATION_CLIENT_RE.match(text)
        if match:
            service, client_id, client_secret = (
                match.group(1).lower(), match.group(2), match.group(3))
            display = self._integration_display(service)
            if len(client_id) < 8 or len(client_secret) < 8:
                self._chat_message(
                    "system",
                    f"Ese client id o ese secreto de {display} se ven muy "
                    "cortos; copialos tal cual del portal de "
                    "desarrollador.", speak=True)
                return True
            try:
                self.secrets.set_integration_oauth_client(
                    service, client_id, client_secret)
            except Exception:
                self.log.warning("%s client save failed", service,
                                 exc_info=True)
                self._chat_message(
                    "system",
                    "No pude guardar las credenciales (Credential "
                    "Manager).", speak=True)
                return True
            self.db.audit("integration_client", f"service={service} saved=true")
            self._chat_message(
                "system",
                f"Credenciales de {display} guardadas. Escribe "
                f"'conecta {service}' y en la ventana del propio {display} "
                "dale Permitir. Nunca mas pegar una API a mano.", speak=True)
            return True
        match = _INTEGRATION_CONNECT_RE.match(text)
        if match:
            service = match.group(1).lower()
            display = self._integration_display(service)
            client = self.secrets.get_integration_oauth_client(service)
            if not client:
                self.db.audit("integration_oauth", f"service={service} "
                              "started=false reason=no-client")
                self._chat_message(
                    "system",
                    f"Para conectar {display} por CUENTA (como conecta "
                    "Claude/ChatGPT, sin API a mano) primero necesito el "
                    "client id y el secret de tu app. " +
                    self._integration_guidance(service), speak=True)
                return True
            try:
                server = getattr(self.window, "server", None)
                if server is None:
                    raise RuntimeError("web ui sin servidor")
                import webbrowser
                _flow, url = server.begin_oauth(service, client[0])
                if not webbrowser.open(url, new=2):
                    raise RuntimeError("no navegador")
            except Exception:
                self.log.warning("%s oauth start failed", service,
                                 exc_info=True)
                self._chat_message(
                    "system",
                    f"No pude abrir la ventana de autorizacion de {display}; "
                    "intentalo otra vez.", speak=True)
                return True
            self.db.audit("integration_oauth", f"service={service} started=true")
            self._chat_message(
                "system",
                f"Te abri la ventana del propio {display} para que des "
                "Permitir. Al volver te pregunto aqui mismo, por el chat, "
                "que base/lista quieres sincronizar.", speak=True)
            return True
        match = _INTEGRATION_DISCONNECT_RE.match(text)
        if match:
            service = match.group(1).lower()
            display = self._integration_display(service)
            try:
                self.secrets.delete_integration_secret(service)
                self.secrets.delete_integration_oauth_client(service)
            except Exception:
                self.log.warning("%s disconnect failed", service,
                                 exc_info=True)
            cfg = dict(self.settings.get("integrations", {}))
            cfg[service] = False
            self.settings.set("integrations", cfg)
            self._pending_integration_pick = None
            self.db.audit("integration_oauth",
                          f"service={service} disconnected=true")
            self._chat_message(
                "system",
                f"Listo, ya no estoy conectado a tu {display}.", speak=True)
            return True
        match = _INTEGRATION_FORGET_RE.match(text)
        if match:
            service = match.group(1).lower()
            display = self._integration_display(service)
            try:
                removed = self.secrets.delete_integration_oauth_client(service)
            except Exception:
                self.log.warning("%s client delete failed", service,
                                 exc_info=True)
                self._chat_message("system",
                                   "No pude borrar las credenciales.",
                                   speak=True)
                return True
            self.db.audit("integration_client",
                          f"service={service} deleted="
                          f"{str(bool(removed)).lower()}")
            self._chat_message(
                "system",
                "Credenciales borradas." if removed
                else "No tenia credenciales guardadas.", speak=True)
            return True
        return False

    def after_integration_oauth(self, service: str) -> None:
        """Paso final del 'conectar por cuenta' (lo llama el webserver).

        La ventana del servicio ya concedio permiso y el token quedo
        guardado: solo falta el DESTINO. Lo pregunto por el chat desde
        un catalogo en vivo (bases puestas a disposicion en Notion,
        listas de TickTick), eleccion por nombre, sin IDs a mano.
        """
        display = self._integration_display(service)
        token = self.secrets.get_integration_secret(service)
        if not token:
            self._chat_message(
                "system",
                f"{display} quedo autorizado, pero no encontre el token de "
                f"acceso; escribe 'conecta {service}' otra vez.", speak=True)
            return
        key = ("notion_data_source_id" if service == "notion"
               else "ticktick_project_id")
        try:
            if service == "notion":
                options = integrations_mod.list_notion_data_sources(token)
            else:
                options = integrations_mod.list_ticktick_projects(token)
        except Exception as exc:
            self.log.warning("%s catalog failed post-oauth", service,
                             exc_info=True)
            self._chat_message(
                "system",
                f"{display} quedo autorizado y guardado. No pude ver su "
                f"catalogo ({str(exc)[:120]}); intenta 'sincroniza ahora' "
                "y te digo exactamente lo que falta.", speak=True)
            return
        tasks = [o for o in options if o.get("kind") == "TASK"]
        if service == "ticktick" and tasks:
            options = tasks
        integrations = dict(self.settings.get("integrations", {}))
        if not options:
            if service == "notion":
                self._chat_message(
                    "system",
                    f"{display} quedo autorizado, pero no me compartiste "
                    "ninguna base de datos. En la ventana de Notion existe "
                    "el paso 'Seleccion de paginas': escribe "
                    f"'conecta {service}' otra vez y elige ahi tu base de "
                    "tareas; despues la elijo yo por nombre.", speak=True)
            else:
                self._chat_message(
                    "system",
                    "Listo: puedo sincronizar tu lista por defecto de "
                    "TickTick (la de tareas). Prueba 'sincroniza ahora'.",
                    speak=True)
            return
        current = str(integrations.get(key) or "")
        if len(options) == 1:
            option = options[0]
            self._set_integration_target(service, key, option["id"])
            self.db.audit("integration_target",
                          f"service={service} auto=only-one")
            self._chat_message(
                "system",
                f"Listo: {display} conectado ({option['name']}). Prueba "
                "'sincroniza ahora'.", speak=True)
            return
        if current:
            self._chat_message(
                "system",
                f"{display} quedo autorizado; mantengo la configuracion "
                "que ya tenias. ", speak=True)
            return
        shown = options[:8]
        lines = "\n".join(f"{i + 1}. {o['name']}"
                          for i, o in enumerate(shown))
        self._pending_integration_pick = {
            "service": service, "key": key, "options": options}
        self._chat_message(
            "system",
            f"{display} quedo conectado. Que destino sincronizo?\n"
            f"{lines}"
            + ("\n(tengo mas; respondeme por nombre)"
               if len(options) > len(shown) else "")
            + "\nResponde con el numero o el nombre (o 'ninguna' para "
              "dejarlo sin destino).", speak=True)

    def _handle_integration_pick(self, cleaned: str) -> None:
        """Respuesta del usuario al 'que destino sincronizo?'."""
        pending = self._pending_integration_pick
        if not pending:
            return
        normalized = prompt.normalize(cleaned)
        if normalized in {"no", "ninguna", "ninguno", "cancela", "cancelar",
                          "deja asi", "dejalo", "nada"}:
            self._pending_integration_pick = None
            display = self._integration_display(pending["service"])
            self._chat_message(
                "system",
                f"Vale, {display} queda autorizado pero sin destino; escribe "
                f"'conecta {pending['service']}' cuando quieras elegir.",
                speak=True)
            return
        chosen: dict | None = None
        digits = re.match(r"^\s*(?:la\s+|el\s+)?(?:lista\s+|opcion\s+|base\s+)?"
                          r"(\d+)", cleaned, re.IGNORECASE)
        if digits:
            index = int(digits.group(1)) - 1
            if 0 <= index < len(pending["options"]):
                chosen = pending["options"][index]
        else:
            candidate = prompt.normalize(cleaned)
            for option in pending["options"]:
                name = prompt.normalize(option.get("name", ""))
                if name and (name == candidate or name in candidate
                             or candidate in name):
                    chosen = option
                    break
        if not chosen or not chosen.get("id"):
            self._chat_message(
                "system",
                "No te entendi: respondeme el numero o el nombre de la "
                "lista (o 'ninguna').", speak=True)
            return
        self._pending_integration_pick = None
        self._set_integration_target(pending["service"], pending["key"],
                                     chosen["id"])
        self.db.audit("integration_target",
                      f"service={pending['service']} pick=true")
        self._chat_message(
            "system",
            f"Listo: uso '{chosen['name']}'. Prueba 'sincroniza ahora'.",
            speak=True)

    # -- comandos de biblioteca ---------------------------------------------
    def _spotify_library_command(self, text: str) -> bool:
        """Comandos de la biblioteca de playlists del usuario.

        'guarda esta playlist como gym'   (toma el link del portapapeles)
        'mis playlists'                    lista la biblioteca
        'renombra coding a programar'      cambia un alias
        'borra mi playlist gym'            pide confirmacion y borra
        'spotify cliente <id> <secreto>'   credenciales de la app
        'diagnostico de spotify'           prueba real en este equipo
        """
        raw = (text or "").strip()
        # respuesta a "¿La guardo como X?" / "¿Borro X?"
        pending_save = getattr(self, "_pending_spotify_save", None)
        if pending_save:
            if re.match(r"^\s*(si|sí|claro|dale|guarda|si porfa)\s*[.!]?$",
                        raw, re.IGNORECASE):
                playlist_id, name = pending_save
                self._pending_spotify_save = None
                try:
                    self._spotify_library().add(
                        name or playlist_id, playlist_id, name or "")
                except ValueError:
                    pass
                self.db.audit("spotify_library", f"saved={name}")
                self._chat_message(
                    "system", f"Guardada como '{name}'.", speak=True)
                return True
            if re.match(r"^\s*(no|nada|mejor no|dejalo)\s*[.!]?$", raw,
                        re.IGNORECASE):
                self._pending_spotify_save = None
                self._chat_message("system", "No la guardo entonces.",
                                   speak=True)
                return True
        match = _SPOTIFY_SAVE_RE.match(raw)
        if match:
            alias = match.group(1).strip()
            link = self._clipboard_text()
            playlist_id = spotify_library_mod.parse_spotify_id(link)
            if not playlist_id:
                self._chat_message(
                    "system",
                    "No veo un link de playlist en el portapapeles. Copia "
                    "el link de Spotify (o el spotify:playlist:...) y "
                    "repiteme el comando.", speak=True)
                return True
            try:
                self._spotify_library().add(alias, playlist_id, "")
            except ValueError as exc:
                self._chat_message("system", str(exc), speak=True)
                return True
            self.db.audit("spotify_library", f"saved={alias}")
            self._chat_message(
                "system",
                f"Guardada como '{alias}'. Ya te la pongo cuando digas "
                f"'{alias}'.", speak=True)
            return True
        if _SPOTIFY_LIST_RE.match(raw):
            playlists = self._spotify_library().playlists()
            if not playlists:
                self._chat_message(
                    "system", "Tu biblioteca de playlists esta vacia.",
                    speak=True)
                return True
            lines = []
            for item in playlists:
                name = item["display_name"] or item["aliases"][0]
                lines.append(f"  - {name} ({', '.join(item['aliases'])})")
            self._chat_message(
                "system",
                "Tus playlists:\n" + "\n".join(lines), speak=False)
            self._chat_message(
                "system",
                f"Tenes {len(playlists)} playlists guardadas.",
                speak=True)
            return True
        match = _SPOTIFY_RENAME_RE.match(raw)
        if match:
            old, new = match.group(1).strip(), match.group(2).strip()
            if self._spotify_library().rename(old, new):
                self.db.audit("spotify_library", f"renamed={old}->{new}")
                self._chat_message(
                    "system", f"Listo: ahora es '{new}'.", speak=True)
            else:
                self._chat_message(
                    "system", f"No tengo ninguna playlist '{old}'.",
                    speak=True)
            return True
        match = _SPOTIFY_DELETE_RE.match(raw)
        if match:
            alias = match.group(1).strip()
            if not self._spotify_library().match(alias):
                self._chat_message(
                    "system", f"No tengo ninguna playlist '{alias}'.",
                    speak=True)
                return True
            self._pending_spotify_delete = alias
            self._chat_message(
                "system",
                f"¿Seguro que borro '{alias}' de tu biblioteca? "
                "La playlist de Spotify no se borra, solo mi lista.",
                speak=True)
            return True
        if self._pending_spotify_delete:
            if re.match(r"^\s*(si|sí|claro|dale|borrala|borrar)\s*[.!]?$",
                        raw, re.IGNORECASE):
                alias = self._pending_spotify_delete
                self._pending_spotify_delete = None
                self._spotify_library().delete(alias)
                self.db.audit("spotify_library", f"deleted={alias}")
                self._chat_message(
                    "system", f"Borrada '{alias}'.", speak=True)
            else:
                self._pending_spotify_delete = None
                self._chat_message("system", "No borro nada entonces.",
                                   speak=True)
            return True
        match = _SPOTIFY_CLIENT_RE.match(raw)
        if match:
            client_id, client_secret = match.group(1), match.group(2)
            if len(client_id) < 8 or len(client_secret) < 8:
                self._chat_message(
                    "system",
                    "Ese client id o ese secreto se ven muy cortos; "
                    "copialos tal cual del panel de Spotify.", speak=True)
                return True
            try:
                self.secrets.set_integration_oauth_client(
                    "spotify", client_id, client_secret)
            except Exception:
                self.log.warning("spotify client save failed", exc_info=True)
                self._chat_message(
                    "system",
                    "No pude guardar las credenciales (Credential Manager).",
                    speak=True)
                return True
            self.db.audit("spotify_client", "saved=true")
            self._chat_message(
                "system",
                "Credenciales de la app guardadas. Escribe 'conecta "
                "spotify' para autorizarme a tocar tu biblioteca.",
                speak=True)
            return True
        if _SPOTIFY_CONNECT_RE.match(raw):
            if not self._spotify_credentials()[0]:
                self._chat_message(
                    "system",
                    "Primero necesito el Client ID y el Client Secret de "
                    "una app de Spotify (developer.spotify.com). "
                    "Escribeme: spotify cliente id secreto.", speak=True)
                return True
            try:
                server = getattr(self.window, "server", None)
                if server is None:
                    raise RuntimeError("web ui sin servidor")
                import webbrowser
                _flow, url = server.begin_oauth(
                    "spotify", self._spotify_credentials()[0])
                if not webbrowser.open(url, new=2):
                    raise RuntimeError("no navegador")
            except Exception:
                self.log.warning("spotify oauth start failed", exc_info=True)
                self._chat_message(
                    "system",
                    "No pude abrir el navegador para autorizar Spotify; "
                    "intentalo otra vez.", speak=True)
                return True
            self.db.audit("spotify_oauth", "started=true")
            self._chat_message(
                "system",
                "Te abri el navegador: autoriza a Spotify y en un segundo "
                "ya puedo buscar y guardar en tus favoritos.", speak=True)
            return True
        if _SPOTIFY_DISCONNECT_RE.match(raw):
            try:
                self.secrets.delete_integration_secret("spotify")
                self.secrets.delete_integration_oauth_client("spotify")
            except Exception:
                self.log.warning("spotify disconnect failed", exc_info=True)
            self.db.audit("spotify_oauth", "disconnected=true")
            self._chat_message(
                "system", "Listo, ya no estoy conectado a tu Spotify.",
                speak=True)
            return True
        if _SPOTIFY_FAVORITES_RE.match(raw):
            self._spotify_saved_list()
            return True
        match = _SPOTIFY_SEARCH_SAVE_RE.match(raw)
        if match:
            self._spotify_search_and_save(
                match.group("q").strip(), match.group("alias").strip())
            return True
        if _SPOTIFY_FORGET_RE.match(raw):
            try:
                self.secrets.delete_integration_secret("spotify")
                removed = self.secrets.delete_integration_oauth_client(
                    "spotify")
            except Exception:
                self.log.warning("spotify client delete failed",
                                 exc_info=True)
                self._chat_message(
                    "system", "No pude borrar las credenciales.", speak=True)
                return True
            self.db.audit("spotify_client",
                          f"deleted={str(bool(removed)).lower()}")
            self._chat_message(
                "system",
                "Credenciales borradas." if removed
                else "No tenia credenciales guardadas.", speak=True)
            return True
        if _SPOTIFY_DIAG_RE.match(raw):
            self._spotify_diagnostics()
            return True
        if _SPOTIFY_UIA_ON_RE.match(raw):
            self.settings.set("spotify_ui_automation", True)
            self.db.audit("spotify_settings", "ui_automation=true")
            self._chat_message(
                "system",
                "Listo: AURA ya puede pulsar el boton de play en tu "
                "Spotify cuando hace falta.", speak=True)
            return True
        if _SPOTIFY_UIA_OFF_RE.match(raw):
            self.settings.set("spotify_ui_automation", False)
            self.db.audit("spotify_settings", "ui_automation=false")
            self._chat_message(
                "system",
                "Listo: la automatizacion del boton queda apagada.",
                speak=True)
            return True
        if _SPOTIFY_STATUS_RE.match(raw):
            client_id, _secret = self._spotify_credentials()
            playlists = len(self._spotify_library().playlists())
            if client_id:
                self._chat_message(
                    "system",
                    f"Spotify con credenciales de app ({playlists} "
                    "playlists en tu biblioteca).", speak=True)
            else:
                self._chat_message(
                    "system",
                    f"Tengo {playlists} playlists en tu biblioteca; para "
                    "buscar nuevas necesito el Client ID y el Secret de "
                    "una app de Spotify.", speak=True)
            return True
        return False

    def _clipboard_text(self) -> str:
        """Texto del portapapeles (para 'guarda esta playlist como X').

        En 64 bits hay que fijar el restype de GetClipboardData: sin eso
        el puntero se trunca y el texto sale vacio.
        """
        try:
            import ctypes
            import ctypes.wintypes as wt
            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
            user32.OpenClipboard.restype = wt.BOOL
            user32.GetClipboardData.restype = wt.HANDLE
            user32.GetClipboardData.argtypes = [wt.UINT]
            kernel32.GlobalLock.restype = ctypes.c_void_p
            kernel32.GlobalLock.argtypes = [wt.HANDLE]
            kernel32.GlobalUnlock.argtypes = [wt.HANDLE]
            if not user32.OpenClipboard(None):
                return ""
            try:
                handle = user32.GetClipboardData(13)      # CF_UNICODETEXT
                if not handle:
                    return ""
                pointer = kernel32.GlobalLock(handle)
                if not pointer:
                    return ""
                try:
                    text = ctypes.c_wchar_p(pointer).value or ""
                finally:
                    kernel32.GlobalUnlock(handle)
                return text.strip()
            finally:
                user32.CloseClipboard()
        except Exception:
            self.log.debug("no se pudo leer el portapapeles", exc_info=True)
            return ""

    # -- flujo de playlist: resolver, buscar y poner -----------------------
    def _spotify_playlist_flow(self, clean: str,
                               resolved: dict | None = None) -> None:
        """Pide una playlist y la pone sonando (verificado).

        Orden:
        1) biblioteca del usuario (match difuso, sin acentos/typos);
        2) su 'Me gusta' (si lo pidio y hay automatizacion activada);
        3) catalogo de Spotify (busqueda de solo lectura) — se muestran
           los resultados y se sigue a la reproduccion;
        4) si no hay nada: se pide el link, con honestidad.
        """
        if resolved is None:
            resolved = self._spotify_resolve(clean)
        if resolved is None and self._wants_liked_songs(clean) \
                and self._spotify_ui_enabled():
            if self._play_liked_songs():
                return
            resolved = None
        if resolved is None:
            self.db.audit("music_play", f"query={clean} resolved=none")
            if self._spotify_enabled() and not self._spotify_credentials()[0]:
                self._chat_message(
                    "system",
                    f"No tengo ninguna playlist que se parezca a '{clean}' y "
                    "aun no puedo buscar en Spotify (necesito el Client ID "
                    "y el Client Secret de una app). Si me pegas el link lo "
                    "guardo y lo pongo.", speak=True)
                return
            self._chat_message(
                "system",
                f"No tengo ninguna playlist que se parezca a '{clean}'. "
                "Si me pegas el link de Spotify la guardo y la pongo; "
                "o escribe 'guarda esta playlist como <alias>' con el link "
                "en el portapapeles.", speak=True)
            return
        kind = resolved.get("kind")
        if kind == "ask":
            self._spotify_ask_which(resolved.get("candidates") or [])
            return
        if kind == "library":
            playlist = resolved["playlist"]
            self._play_spotify_playlist(
                playlist["spotify_id"],
                playlist.get("display_name") or playlist.get("matched_alias")
                or clean,
                source="library")
            self._spotify_offer_save(
                playlist["spotify_id"],
                playlist.get("display_name") or "")
            return
        if kind == "search":
            candidates = resolved.get("candidates") or []
            lines = []
            for index, item in enumerate(candidates[:5], start=1):
                owner = item.get("owner") or ""
                name = item.get("name") or ""
                lines.append(f"  {index}. {name}"
                             + (f" - {owner}" if owner else ""))
            self._chat_message(
                "system",
                f"Encontre {len(candidates)} playlists parecidas:\n"
                + "\n".join(lines), speak=False)
            self._chat_message(
                "system",
                f"Encontre {len(candidates)} playlists parecidas a "
                f"'{clean}'. Dime 'la primera' o el nombre exacto.",
                speak=True)
            self._pending_spotify = list(candidates)
            return
        # ningun caso conocido: no se inventa
        self._chat_message(
            "system",
            f"No se que poner con '{clean}'.", speak=True)

    def _wants_liked_songs(self, clean: str) -> bool:
        """True si el pedido es por su 'Me gusta' / canciones guardadas."""
        return bool(spotify_api_mod.wants_liked_songs(clean or ""))

    def _play_liked_songs(self) -> bool:
        """Pone su 'Me gusta' (Liked Songs) desde el cliente de Spotify.

        El 'Me gusta' no se puede abrir por URI (no es una playlist con
        id), asi que se usa el boton 'Liked Songs' del propio cliente.
        Se verifica igual que cualquier otra cosa.
        """
        self._chat_message(
            "system", "Abriendo tu Me gusta...", speak=True)
        self.db.audit("music_play", "playlist=liked_songs source=client")

        def worker() -> None:
            before = _as_status(mediasess.snapshot())
            clicked = spotify_uia_mod.click_liked_songs()
            if not clicked:
                self.db.audit("music_play", "failed=uia liked_songs")
                self._chat_message(
                    "system",
                    "No encontre el boton de tu Me gusta en el cliente de "
                    "Spotify; abre la app y dale play a tus guardadas.",
                    speak=True)
                return
            result = spotify_play_mod.wait_for_change(mediasess, before)
            if result.ok and result.status:
                self._chat_message(
                    "system",
                    f"Sonando: {result.status.get('title')}. "
                    "Puse tu Me gusta.", speak=True)
                self.db.audit("music_play",
                              f"verified=uia liked_songs "
                              f"title={result.status.get('title')}")
                return
            self.db.audit("music_play", "failed=timeout liked_songs")
            self._chat_message(
                "system",
                "Abri tu Me gusta pero no pude confirmar que este "
                "sonando.", speak=True)

        threading.Thread(target=worker, name="aura-spotify-liked",
                         daemon=True).start()
        return True

    # -- guardar en la biblioteca (favoritos) -------------------------------
    _FAVORITE_TARGETS = (
        ("playlist", re.compile(
            r"^\s*(?:mi\s+|mis\s+|la\s+|las\s+|el\s+|los\s+)?"
            r"(?:playlist|lista|sesion|sesión)\s+"
            r"(?:de\s+|del\s+)?(?P<q>.+)$", re.IGNORECASE)),
        ("track", re.compile(
            r"^\s*(?:mi\s+|mis\s+|la\s+|el\s+)?(?:cancion|canción|tema|"
            r"canciones)\s+(?:de\s+|del\s+)?(?P<q>.+)$", re.IGNORECASE)),
        ("show", re.compile(
            r"^\s*(?:mi\s+|mis\s+|el\s+|la\s+)?(?:podcast|podcasts|show|"
            r"programa)\s+(?:de\s+|del\s+)?(?P<q>.+)$", re.IGNORECASE)),
        ("album", re.compile(
            r"^\s*(?:mi\s+|mis\s+|el\s+|la\s+)?(?:album|álbum|disco)\s+"
            r"(?:de\s+|del\s+)?(?P<q>.+)$", re.IGNORECASE)),
    )

    def _spotify_kind_and_query(self, text: str) -> tuple[list[str], str]:
        """Deduce QUE tipo busco y con que palabras.

        'la playlist cumbia vieja' -> (['playlist'], 'cumbia vieja')
        'cumbia vieja'             -> (['playlist','track','show','album'],
                                        'cumbia vieja')
        """
        raw = (text or "").strip()
        for kind, pattern in self._FAVORITE_TARGETS:
            match = pattern.match(raw)
            if match:
                query = (match.group("q") or "").strip(" ,.")
                if query:
                    return [kind], query
        return ["playlist", "track", "show", "album"], raw

    def _spotify_save_flow(self, text: str, remove: bool = False) -> None:
        """Busca algo y lo guarda (o lo quita) de TU biblioteca de Spotify.

        Si Spotify no habilita la Web API (cuenta Free sin app propia),
        se hace lo unico posible: encontrarlo, ponerlo y guardarlo en MI
        biblioteca con un alias — y se explica con honestidad.
        """
        if not self._spotify_user_connected():
            if remove:
                self._chat_message(
                    "system",
                    "Quitar cosas de tu Me gusta de Spotify necesita la Web "
                    "API, y Spotify solo la habilita con Premium (o con una "
                    "app propia). Lo que puedo es quitarla de MI "
                    "biblioteca: dime 'borra mi playlist <alias>'.", speak=True)
                return
            self._chat_message(
                "system",
                "Guardar en tu Me gusta de Spotify necesita la Web API, y "
                "Spotify solo la habilita con Premium (o con una app "
                "propia). Lo que si puedo: encontrarla, ponertela y "
                "guardarla en MI biblioteca con un alias.", speak=True)
            self._spotify_search_and_play(text)
            return
        if not self._spotify_credentials()[0]:
            self._chat_message(
                "system",
                "Para buscar en Spotify necesito el Client ID y el Client "
                "Secret de una app (developer.spotify.com). Escribeme: "
                "spotify cliente id secreto.", speak=True)
            return
        kinds, query = self._spotify_kind_and_query(text)
        if len(query) < 2:
            self._chat_message(
                "system",
                "Dime que quieres guardar exactamente (por ejemplo: "
                "'agrega la playlist reggaeton a mis favoritos').", speak=True)
            return
        catalog = self._spotify_catalog()
        results: list[dict] = []
        for kind in kinds:
            try:
                found = catalog.search(query, kind=kind, limit=5)
            except spotify_api_mod.SpotifyError as exc:
                self.db.audit("spotify_search", f"error={exc}")
                found = []
            if found:
                results = [dict(item, type=kind) for item in found]
                break
        if not results:
            self.db.audit("spotify_search", f"query={query} found=0")
            self._chat_message(
                "system",
                f"No encontre '{query}' en Spotify.", speak=True)
            return
        self.db.audit("spotify_search",
                      f"query={query} found={len(results)} type={kinds[0]}")
        if len(results) == 1:
            self._spotify_save_item(results[0], remove)
            return
        lines = []
        for index, item in enumerate(results[:5], start=1):
            owner = item.get("owner") or ""
            label = item.get("name") or ""
            lines.append(f"  {index}. {label} ({item.get('type')})"
                         + (f" - {owner}" if owner else ""))
        self._chat_message(
            "system", "Encontre:\n" + "\n".join(lines), speak=False)
        self._chat_message(
            "system",
            f"Encontre {len(results)} cosas parecidas a '{query}'. "
            "Di 'la primera' o el nombre exacto.", speak=True)
        self._pending_spotify = results
        self._pending_spotify_action = "remove" if remove else "save"

    def _spotify_save_item(self, item: dict, remove: bool = False) -> None:
        """Guarda (o quita) un item de la biblioteca del usuario."""
        uri = item.get("uri") or ""
        name = item.get("name") or ""
        user = spotify_api_mod.SpotifyUser(self.secrets)
        try:
            if remove:
                count = user.remove_from_library([uri])
                spoken = (f"Quité '{name}' de tus favoritos."
                          if count else f"No estaba guardado '{name}'.")
            else:
                count = user.save_to_library([uri])
                spoken = (f"Listo: guardé '{name}' en tu biblioteca."
                          if count else f"No pude guardar '{name}'.")
        except spotify_api_mod.SpotifyError as exc:
            self.db.audit("spotify_library_api", f"error={exc}")
            self._chat_message("system", str(exc), speak=True)
            return
        self.db.audit("spotify_library_api",
                      f"{'removed' if remove else 'saved'}={uri}")
        self._chat_message("system", spoken, speak=True)

    def _spotify_saved_list(self) -> None:
        """'mis favoritos': lo que tienes guardado."""
        user = spotify_api_mod.SpotifyUser(self.secrets)
        if not user.connected():
            self._chat_message(
                "system",
                "No estoy conectado a tu Spotify; escribe 'conecta "
                "spotify'.", speak=True)
            return
        try:
            items = user.saved_items()
        except spotify_api_mod.SpotifyError as exc:
            self._chat_message("system", str(exc), speak=True)
            return
        if not items:
            self._chat_message(
                "system", "No tienes nada guardado todavia.", speak=True)
            return
        lines = [f"  - {item.get('name')} ({item.get('type')})"
                 for item in items[:20]]
        self._chat_message(
            "system", "Tus favoritos:\n" + "\n".join(lines), speak=False)
        self._chat_message(
            "system", f"Tenes {len(items)} cosas guardadas.", speak=True)

    # -- buscar por la web y guardar en MI biblioteca ------------------------
    def _spotify_search_and_save(self, query: str, alias: str) -> None:
        """Busca en internet el URI de Spotify y lo guarda con un alias.

        No necesita la Web API (ni Premium): usa el buscador del cerebro.
        """
        alias = (alias or "").strip()
        if not alias:
            self._chat_message(
                "system", "Dime con que alias la guardo.", speak=True)
            return
        # 'la playlist reggaeton' -> 'reggaeton' (para buscar mejor)
        _kinds, query = self._spotify_kind_and_query(query)
        if len(query) < 2:
            query = (query or "").strip()
        try:
            owner = (self.settings.get("spotify_user") or "").strip()
        except AttributeError:
            owner = ""
        self._chat_message(
            "system", f"Buscando '{query}' en Spotify...", speak=True)

        def worker() -> None:
            uri = None
            reason = "not_found"
            try:
                uri, reason = self.brain.find_spotify_uri_detail(
                    query, owner=owner)
            except AttributeError:
                # cerebro de prueba: solo el metodo simple
                uri = self.brain.find_spotify_uri(query, owner=owner)
                reason = "" if uri else "not_found"
            except Exception:
                self.log.warning("busqueda de spotify fallo", exc_info=True)
                reason = "not_found"
            playlist_id = spotify_library_mod.parse_spotify_id(uri or "")
            if not playlist_id:
                self.db.audit("spotify_search",
                              f"query={query} found=none reason={reason}")
                if reason == "rate_limit":
                    self._chat_message(
                        "system",
                        "No pude buscar ahora mismo: mi buscador esta "
                        "limitado. Intentalo en un rato o pegame el link "
                        "de Spotify.", speak=True)
                    return
                if reason == "no_brain":
                    self._chat_message(
                        "system",
                        "Para buscar en Spotify necesito el cerebro "
                        "conectado (con una clave de IA) o el Client ID "
                        "de una app de Spotify.", speak=True)
                    return
                self._chat_message(
                    "system",
                    f"No encontre '{query}' en Spotify; prueba con el "
                    "nombre exacto o pegame el link.", speak=True)
                return
            try:
                self._spotify_library().add(alias, playlist_id, query)
            except ValueError as exc:
                self._chat_message("system", str(exc), speak=True)
                return
            self.db.audit("spotify_library",
                          f"saved={alias} id={playlist_id} source=web")
            self._chat_message(
                "system",
                f"Listo: guardé '{query}' como '{alias}'. "
                f"Ya te la pongo cuando digas '{alias}'.", speak=True)

        threading.Thread(target=worker, name="aura-spotify-search",
                         daemon=True).start()

    def _spotify_search_and_play(self, text: str) -> None:
        """Busca en Spotify (con la IA) y pone lo encontrado.

        Es el camino para quien NO tiene la Web API habilitada
        (Spotify solo la da con Premium o con una app propia): AURA
        encuentra la cosa, la pone sonando y se la guarda en MI
        biblioteca con un alias, para tenerla a mano la proxima.
        """
        _kinds, query = self._spotify_kind_and_query(text)
        if len(query) < 2:
            self._chat_message(
                "system", "Dime que quieres buscar.", speak=True)
            return
        try:
            owner = (self.settings.get("spotify_user") or "").strip()
        except AttributeError:
            owner = ""
        self._chat_message(
            "system", f"Buscando '{query}' en Spotify...", speak=True)

        def worker() -> None:
            uri = None
            reason = "not_found"
            try:
                uri, reason = self.brain.find_spotify_uri_detail(
                    query, owner=owner)
            except AttributeError:
                uri = self.brain.find_spotify_uri(query, owner=owner)
                reason = "" if uri else "not_found"
            except Exception:
                self.log.warning("busqueda de spotify fallo", exc_info=True)
            if not uri:
                self.db.audit("spotify_search",
                              f"query={query} found=none reason={reason}")
                if reason == "rate_limit":
                    self._chat_message(
                        "system",
                        "No pude buscar ahora: mi buscador esta "
                        "limitado. Intentalo en un rato.", speak=True)
                else:
                    self._chat_message(
                        "system",
                        f"No encontre '{query}' en Spotify; prueba con el "
                        "nombre exacto o pegame el link.", speak=True)
                return
            item_id = spotify_library_mod.parse_spotify_id(uri)
            if not item_id:
                self._chat_message(
                    "system",
                    "Encontre algo pero no es un id valido de Spotify.",
                    speak=True)
                return
            kind = "track" if ":track:" in uri else (
                "playlist" if ":playlist:" in uri else "album")
            alias = ""
            if kind == "playlist":
                # SOLO las playlists se guardan en MI biblioteca (un id de
                # cancion no sirve como URI de playlist).
                alias = " ".join(query.lower().split()[:4]) or "spotify"
                try:
                    self._spotify_library().add(alias, item_id, query)
                except Exception:
                    alias = ""
            self.db.audit("spotify_search",
                          f"query={query} id={item_id} kind={kind}")
            if kind == "track":
                self._song_flow(query, uri, owner)
            else:
                self._play_spotify_playlist(item_id, query, source="search")
            extra = (f" Te la guardo como '{alias}' para la proxima."
                     if alias else "")
            self._chat_message(
                "system",
                f"Encontre '{query}' en Spotify." + extra, speak=True)

        threading.Thread(target=worker, name="aura-spotify-find",
                         daemon=True).start()

    def _spotify_offer_save(self, playlist_id: str, name: str) -> None:
        """Ofrece guardar en la biblioteca (una linea) si no estaba."""
        try:
            library = self._spotify_library()
            known = any(p["spotify_id"] == playlist_id
                        for p in library.playlists())
        except Exception:
            return
        if known:
            return
        self._pending_spotify_save = (playlist_id, name)
        self._chat_message(
            "system",
            f"¿La guardo como '{name or playlist_id}'?", speak=True)

    # -- diagnostico real ---------------------------------------------------
    def _now_playing(self) -> None:
        """'que estoy escuchando' -> estado real de la sesion multimedia."""
        status = _as_status(mediasess.snapshot())
        if not status:
            self.db.audit("media_now_playing", "status=none")
            self._chat_message(
                "system",
                "No detecto musica sonando ahora mismo.", speak=True)
            return
        title = status.get("title") or ""
        artist = status.get("artist") or ""
        state = "sonando" if status.get("playing") else "en pausa"
        self.db.audit("media_now_playing", f"title={title} playing="
                      f"{status.get('playing')}")
        self._chat_message(
            "system",
            f"{state.capitalize()}: {title}"
            + (f" de {artist}" if artist else ""), speak=True)

    def _spotify_diagnostics(self) -> None:
        """Prueba en ESTE equipo: URI, sesion multimedia, UIA y catalogo."""
        self._chat_message(
            "system", "Probando Spotify en este equipo, dame un momento...",
            speak=True)

        def worker() -> None:
            import time as _time
            report: dict = {}
            report["media_session"] = mediasess.snapshot()
            report["spotify_window"] = bool(spotaut.find_spotify_hwnd())
            report["ui_automation"] = spotify_uia_mod.describe()
            try:
                client_id, _secret = self._spotify_credentials()
                if client_id:
                    catalog = self._spotify_catalog()
                    report["catalog_search"] = catalog.search(
                        "drill city", kind="playlist", limit=3)
                else:
                    report["catalog_search"] = "sin credenciales de app"
            except Exception as exc:
                report["catalog_search"] = f"error: {exc}"
            # prueba de URI: la que este configurada
            playlist_id = "3XDS60A7USimwc1uRITZ7h"
            before = mediasess.snapshot()
            variant = self._spotify_variant()
            try:
                spotify_play_mod.open_playlist(playlist_id, variant)
                _time.sleep(2.5)
                report["uri_opened"] = True
            except Exception as exc:
                report["uri_opened"] = f"error: {exc}"
            report["after_uri"] = mediasess.snapshot()
            report["before_uri"] = before
            self.db.audit("spotify_diagnostics", repr(report)[:900])
            lines = [
                f"URI '{variant}': {'si abrio' if report.get('uri_opened') else 'fallo'}",
                f"sesion multimedia: {report.get('media_session')}",
                f"ventana de Spotify: {report.get('spotify_window')}",
                f"UI Automation: {report.get('ui_automation')}",
                f"catalogo: {str(report.get('catalog_search'))[:200]}",
            ]
            self._chat_message("system", "\n".join(lines), speak=False)
            self._chat_message(
                "system",
                "Diagnostico listo, te lo dejo escrito arriba.", speak=True)

        threading.Thread(target=worker, name="aura-spotify-diag",
                         daemon=True).start()

    def _play_music(self, query: str, kind: str = "") -> None:
        """Pon musica CONCRETA en Spotify y VERIFICA que suene.

        Canciones ('pon blinding lights'): URI exacto por web -> se abre en
        el cliente -> se lee la sesion multimedia de Windows (mediasess)
        para saber si de verdad cambio el audio; si no, se reintenta.

        Playlists ('pon mi playlist coding session'): biblioteca del
        usuario -> catalogo de Spotify -> URI + boton Play del cliente, con
        verificacion real. Nunca se dice 'suena' sin audio confirmado.
        """
        clean = clean_music_query(query)
        if not clean:
            self._chat_message("system", "Que quiere sonar?", speak=True)
            return
        # URI/URL ya incluida en el pedido: se lanza tal cual
        direct = brain_mod.spotify_uri_of(clean) \
            or brain_mod.spotify_uri_of(query)
        self._chat_message(
            "system",
            f"Buscando '{clean}' en Spotify..." if not direct
            else "Poniendo tu musica...",)
        self.db.audit("intent_decision", "intent=play_music")
        try:
            owner = (self.settings.get("spotify_user") or "").strip()
        except AttributeError:                    # shims de test sin settings
            owner = ""

        def worker() -> None:
            try:
                # 1) la biblioteca del usuario manda: 'pon drill city' es
                #    su playlist, no una cancion que se llame asi.
                resolved = self._spotify_resolve(clean, catalog=False)
                wants_playlist = kind == "playlist" \
                    or bool(_PLAYLISTY_RE.search(clean)) \
                    or self._wants_liked_songs(clean)
                if resolved is not None:
                    self._spotify_playlist_flow(clean, resolved=resolved)
                elif wants_playlist and not direct:
                    self._spotify_playlist_flow(clean)
                else:
                    self._song_flow(clean, direct, owner)
            except Exception as exc:
                self.log.warning("reproduccion fallo", exc_info=True)
                self.db.audit("music_play", f"error={type(exc).__name__}")
                self._chat_message(
                    "system",
                    "No pude poner eso en Spotify; revisa el log.",
                    speak=True)

        threading.Thread(target=worker, name="aura-play-music",
                         daemon=True).start()

    def _song_flow(self, clean: str, direct: str, owner: str) -> None:
        """Canciones y artistas: URI de la web + verificacion real."""
        import os as _os
        import time as _time
        from urllib.parse import quote

        def _verify_track(label: str) -> bool:
            """Track lanzado: verifica el audio REAL (mediasess). Si el
            cambio no se confirma, devuelve False para encadenar el
            teclado (Spotify a veces abre la pagina sin reproducir)."""
            _time.sleep(1.8)
            status = _as_status(mediasess.snapshot())
            if status and status.get("playing") \
                    and _title_matches(status, clean):
                artist = status.get("artist") or ""
                self._chat_message(
                    "system",
                    f"Suena en tu Spotify: {status['title']}"
                    + (f" de {artist}." if artist else "."),
                    speak=True)
                self.db.audit(
                    "music_play", f"verified=track title={status['title']}")
                return True
            self.db.audit("music_play",
                          f"track={'no-change' if status else 'silent'}")
            return False

        def _playlist_click(label: str) -> None:
            """La playlist ya esta abierta en SU Spotify: le da play con
            teclado real (Space del cliente). Si ya suena otra cosa la
            PAUSA primero (tecla media, verificada) — el dueno pidio
            cambiar igual, y si Space termina reanudando lo viejo se
            habla honesto, sin inventar exito."""
            try:
                _time.sleep(1.4)
                before = _as_status(mediasess.snapshot())
                hwnd = spotaut.find_spotify_hwnd()
                if not hwnd or not spotaut.activate(hwnd):
                    raise OSError("spotify_window")
                forced = False
                pre = ""
                if before and before.get("playing"):
                    pre = before.get("title") or ""
                    spotaut.send_media_play_pause()
                    _time.sleep(0.9)
                    paused = _as_status(mediasess.snapshot())
                    if paused and paused.get("playing"):
                        raise OSError("media_pause")
                    forced = True
                spotaut.send_space()
                _time.sleep(1.6)
                after = _as_status(mediasess.snapshot())
                if after and after.get("playing") \
                        and (not forced or after.get("title") != pre):
                    extra = (" Pausé lo que estaba sonando." if forced
                             else "")
                    self._chat_message(
                        "system",
                        f"Suena tu playlist de {label}: "
                        f"{after['title']} en tu Spotify." + extra,
                        speak=True)
                    self.db.audit("music_play", "verified=yes")
                    return
                raise OSError("play_verify")
            except OSError as exc:
                self.db.audit("music_play", f"verified=no ({exc})")
                if str(exc) == "media_pause":
                    self._chat_message(
                        "system",
                        "No pude pausar lo que esta sonando; abri la "
                        f"playlist '{label}' en tu Spotify y dale play.",
                        speak=True)
                    return
                self._chat_message(
                    "system",
                    f"Abri la playlist '{label}' en tu Spotify pero no "
                    "pude darle play con el teclado; dale play en la "
                    "lista y ya queda.", speak=True)

        def _open_uri(uri: str) -> bool:
            _os.startfile(uri)
            if ":track:" in uri:
                return _verify_track(clean)
            _playlist_click(clean)
            return True

        def _open_web_uri() -> str:
            """URI exacto por web ("" si nada). NO abre nada por si
            mismo: la decision de pausar/orden la toma el worker."""
            uri = self.brain.find_spotify_uri(clean, owner=owner)
            self.db.audit("music_play",
                          f"query={clean} uri={uri or 'none'}")
            return uri

        def _keyboard_route(retry_uri: str = "") -> bool:
            """Teclado REAL sobre SU Spotify con CAMBIO VERIFICADO.

            El dueno pidio cambiar igual: si algo esta sonando lo
            PAUSA primero (tecla media de Windows, verificada con
            mediasess — nada de fe ciega) y despues arranca lo nuevo:
            si hay URI exacto del web lo relanza (en silencio SI
            auto-suena); si no, teclea la busqueda + Enter y Space
            al resultado. Cualquier paso que no confirme audio se
            habla honesto — jamas decimos que sueno si no sueno.
            """
            started = _as_status(mediasess.snapshot())
            forced = False
            if started and started.get("playing"):
                spotaut.send_media_play_pause()
                _time.sleep(0.9)
                paused = _as_status(mediasess.snapshot())
                if paused and paused.get("playing"):
                    self._chat_message(
                        "system",
                        "No pude pausar lo que esta sonando; te deje "
                        f"la busqueda de '{clean}' en tu Spotify, "
                        "dale play.", speak=True)
                    self.db.audit("music_play", "pause=failed")
                    return True
                forced = True                  # silencio verificado
            # 1) URI exacto (de la web o del usuario): en silencio
            #    la app SI auto-reproduce el track al abrir el URI.
            if retry_uri:
                try:
                    _os.startfile(retry_uri)
                    _time.sleep(2.0)
                    st = _as_status(mediasess.snapshot())
                    if st and st.get("playing") \
                            and _title_matches(st, clean):
                        self._chat_message(
                            "system",
                            f"Cambiado: suena {st['title']} en tu "
                            "Spotify", speak=True)
                        self.db.audit(
                            "music_play",
                            f"verified=switch title={st['title']}")
                        return True
                except OSError:
                    pass
            # 2) teclado: busqueda tecleada DENTRO del cliente.
            pre_title = (started or {}).get("title") or ""
            try:
                _os.startfile("spotify:search:" + quote(clean))
                _time.sleep(2.4)          # la pagina de busqueda carga
                spotaut.search_and_play(clean)
                self.db.audit("music_play",
                              f"query={clean} keyboard=yes")
                _time.sleep(1.6)
                status = _as_status(mediasess.snapshot())

                def _enrose(son: dict | None) -> bool:
                    """Exito REAL: suena Y es lo pedido (o cambio el
                    contexto). 'Hay algo sonando' NO basta: Space
                    reanuda el audio pausado de antes."""
                    return bool(son and son.get("playing")) and (
                        _title_matches(son, clean)
                        or son.get("title") != pre_title)

                if not _enrose(status) and not started:
                    # no existia NINGUN contexto de audio antes
                    # (snapshot None): recien ahi Space es seguro.
                    try:
                        hwnd = spotaut.find_spotify_hwnd()
                        if hwnd and spotaut.activate(hwnd):
                            spotaut.send_space()
                            _time.sleep(1.8)
                            status = _as_status(mediasess.snapshot())
                    except Exception:
                        status = None
                if _enrose(status):
                    extra = (" Cambié lo que estaba sonando, como "
                             "pediste." if forced else "")
                    self._chat_message(
                        "system",
                        f"Suena en tu Spotify: {status['title']}."
                        + extra, speak=True)
                    self.db.audit(
                        "music_play",
                        f"verified=keyboard title={status['title']}")
                    return True
                if forced:
                    self._chat_message(
                        "system",
                        f"Pause lo que sonaba y te deje el resultado "
                        f"de '{clean}' en Spotify; apretale play de "
                        "una vez y ya.", speak=True)
                    self.db.audit("music_play", "keyboard=force-silent")
                    return True
                return False               # nada sueno: sigue la ruta
            except Exception as exc:       # nunca colgar la voz
                self.db.audit(
                    "music_play",
                    f"keyboard=no ({type(exc).__name__}: {exc})")
                return False

        # URI entregado por el dueno antes de sonar: directo, sin
        # web (track auto-suena; playlist abre y click/Space).
        if direct:
            ok = False
            try:
                self.db.audit(
                    "music_play", f"query={clean} uri={direct} direct=yes")
                ok = _open_uri(direct)
            except OSError as exc:
                code = getattr(exc, "winerror", None)
                if code is None:
                    code = getattr(exc, "errno", "?")
                self._chat_message(
                    "system",
                    f"Spotify no abrio la musica (codigo {code}).",
                    speak=True)
                ok = True
            if ok:
                return
            # el URI directo no arranco el audio: pausa + re-lanzar
            if _keyboard_route(
                    retry_uri=direct if ":track:" in direct else ""):
                return
            self._chat_message(
                "system",
                f"Le deje en tu Spotify la busqueda de '{clean}' "
                "abierta; dale play a lo primero, no pude darle "
                "play solo.", speak=True)
            return

        try:
            # canciones/artistas: URI exacto por web. Track ->
            # auto-suena y se verifica; si Spotify mantiene lo que
            # suena, pausa verificado + re-lanzamiento. Si el URI es
            # playlist/album -> click en el play.
            uri = _open_web_uri()
            retry_uri = ""
            if uri:
                if ":track:" in uri:
                    _os.startfile(uri)
                    retry_uri = uri
                    if _verify_track(clean):
                        return
                else:
                    _open_uri(uri)
                    return
            if _keyboard_route(retry_uri=retry_uri):
                return
            self._chat_message(
                "system",
                f"Le deje en tu Spotify la busqueda de '{clean}' "
                "abierta; dale play a lo primero, no pude darle play "
                "solo.", speak=True)
        except OSError as exc:
            code = getattr(exc, "winerror", None)
            if code is None:
                code = getattr(exc, "errno", "?")
            self._chat_message(
                "system",
                f"Spotify no abrio la musica (codigo {code}).",
                speak=True)

    def _open_url(self, url: str) -> None:
        """Abre un enlace http/https con el handler por defecto (sin shell).
        Solo esquemas http/https y SOLO si la URL la escribio el usuario:
        el LLM no puede construir ni redirigir a dominios propios.
        """
        url = (url or "").strip()
        if not self._URL_RE.match(url):
            self.db.audit("intent_decision",
                          "intent=open_url decision=bad_url")
            self._chat_message(
                "system",
                "Eso no se parece a un http:// o https:// que pueda abrir. "
                "Dame la direccion exacta tal como la tienes.",
                speak=True)
            return
        self._chat_message("aura", "Abriendo el enlace...")

        def worker() -> None:
            try:
                os.startfile(url)  # noqa: S606 (solo http/https, sin shell)
            except OSError as exc:
                self.db.audit("intent_decision",
                              "intent=open_url decision=startfile_error")
                self._chat_message(
                    "system",
                    f"Windows no pudo abrir el enlace (codigo "
                    f"{getattr(exc, 'winerror', '?')}).",
                    speak=True)
                return
            self.db.audit("app_launch", f"url={url}")
            self._chat_message("aura", "Listo, te lo abri en tu navegador.")

        threading.Thread(target=worker, name="aura-open-url",
                         daemon=True).start()

    # -- acciones de PC (multimedia, cerrar, carpetas, web) ------------------
    def _media(self, kind: str) -> None:
        """Pausa/next/volumen.

        Si hay una sesion multimedia de Spotify, se le manda el comando
        PROPIO (try_play/try_pause/try_skip...): nunca el toggle a ciegas,
        que podria pausar justo la musica que el usuario quiere seguir.
        Sin sesion (otra app) se usa la tecla multimedia del sistema.
        """
        from aura import media as media_mod

        status = _as_status(mediasess.snapshot())
        if status is not None and kind in ("play", "pause", "next", "prev"):
            done = False
            try:
                if kind == "play" and not status.get("playing"):
                    done = mediasess.play()
                elif kind == "pause" and status.get("playing"):
                    done = mediasess.pause()
                elif kind == "next":
                    done = mediasess.next_track()
                elif kind == "prev":
                    done = mediasess.previous_track()
            except Exception:
                self.log.warning("control multimedia fallo", exc_info=True)
                done = False
            if done:
                say = media_mod.SPOKEN.get(kind, "Hecho.")
                self.db.audit("app_media", f"kind={kind} via=smtc")
                self._chat_message("system", say, speak=True)
                return
        if not media_mod.run_action(kind):
            self._chat_message(
                "system", "No reconozco esa orden de audio.", speak=True)
            return
        say = media_mod.SPOKEN.get(kind, "Hecho.")
        self.db.audit("app_media", f"kind={kind}")
        self._chat_message("system", say)

    def _close_app(self, alias: str) -> None:
        """Cierra una app por su ventana (taskkill /IM sin /F = WM_CLOSE).

        Solo apps de la allowlist (o instaladas con 'permite abrir todo').
        Sin /F para no matar datos sin guardar; para cerrar de verdad, el
        usuario ya puede cerrar la ventana el mismo.
        """
        entry = self.apps.resolve(alias)
        exe = None
        if entry is not None:
            exe = Path(entry.target).name
        elif access.is_granted(self._grants(), access.GRANT_OPEN_APPS_FULL):
            found = self.apps.find_installed_app(alias)
            exe = Path(found).name if found else None
        if not exe:
            self.db.audit("intent_decision",
                          f"intent=close_app decision=no_target alias="
                          f"{alias}")
            self._chat_message(
                "system",
                f"No conozco ninguna app llamada \"{alias}\" para cerrar. "
                "Dime el nombre de una app que conozca (o concede el "
                "permiso 'permite abrir todo').", speak=True)
            return
        self._chat_message("system", f"Cierro {entry.name if entry else alias}.")
        self.db.audit("app_close", f"alias={alias} exe={exe}")

        def worker() -> None:
            import subprocess as _sp

            try:
                proc = _sp.run(["taskkill", "/IM", exe], capture_output=True,
                               text=True, timeout=15)
            except OSError as exc:
                self._chat_message(
                    "system", f"Windows fallo al cerrar {exe} ({exc}).",
                    speak=True)
                return
            if proc.returncode == 0:
                self._chat_message("system", f"{exe} cerrada.")
            else:
                self._chat_message(
                    "system",
                    f"No pude cerrar {exe}: puede que no este abierta o "
                    "que Windows la proteja.", speak=True)

        threading.Thread(target=worker, name="aura-close-app",
                         daemon=True).start()

    _FOLDER_HOME = ("Downloads", "Desktop", "Documents", "Pictures",
                    "Music", "Videos")

    def _open_folder(self, name: str) -> None:
        """Abre una carpeta propia por nombre corto (sin permiso extra)."""
        if name not in self._FOLDER_HOME:
            self._chat_message(
                "system", f"No tengo una carpeta llamada \"{name}\".",
                speak=True)
            return
        target = str(Path.home() / name)
        self._chat_message("system", f"Abriendo la carpeta {name}...")
        self.db.audit("app_launch", f"folder={name}")

        def worker() -> None:
            try:
                os.startfile(target)  # noqa: S606 (carpeta del usuario)
            except OSError as exc:
                self._chat_message(
                    "system", f"No pude abrir {name} (codigo "
                    f"{getattr(exc, 'winerror', '?')}).", speak=True)
                return
            self._chat_message("system", f"Listo: {name} abierta.")

        threading.Thread(target=worker, name="aura-open-folder",
                         daemon=True).start()

    def _web_search(self, query: str) -> None:
        """Abre el navegador con la busqueda de Google del texto dicho."""
        from urllib.parse import quote_plus

        query = (query or "").strip()
        if not query:
            self._chat_message("system", "Que busco en la web?", speak=True)
            return
        url = "https://www.google.com/search?q=" + quote_plus(query)
        self._chat_message(
            "system", f"Buscando en la web: {query}...", speak=True)
        self.db.audit("intent_decision", "intent=web_search decision=google")

        def worker() -> None:
            try:
                os.startfile(url)  # noqa: S606 (URL de google, sin shell)
            except OSError as exc:
                self._chat_message(
                    "system", f"El navegador no abrio la busqueda (codigo "
                    f"{getattr(exc, 'winerror', '?')}).", speak=True)
                return
            self._chat_message("system", "Ahi tienes la busqueda.")

        threading.Thread(target=worker, name="aura-web-search",
                         daemon=True).start()

    def _post_launch_result(self, result: dict, alias: str) -> None:
        name = result.get("name", alias)
        if result.get("ok"):
            msg = f"{name} abierto."
        else:
            msg = (name + " cerro inmediatamente despues de arrancar "
                   "( codigo " + str(result.get("rc")) + " ).")
        self.window.post(lambda: (self.db.add_message("aura", msg),
                                  self.window.append("aura", msg)))

    def _open_unrestricted(self, alias: str) -> None:
        """Con permiso 'open_apps_full': ruta directa, carpeta o .lnk."""
        self._chat_message("aura", f"Abriendo {alias}...")

        def worker() -> None:
            try:
                target = self._resolve_open_target(alias)
                result = self.apps.launch_path(target)
            except launcher.LauncherError as exc:
                self.db.audit("intent_decision",
                              "intent=open_app decision=launch_path_error")
                self._chat_message("system", str(exc), speak=True)
                return
            self._post_launch_result(result, alias)
        threading.Thread(target=worker, name="aura-launch-full",
                         daemon=True).start()

    def _resolve_open_target(self, alias: str) -> str:
        """alias -> ruta concreta. Carpetas conocidas + apps instaladas."""
        view = alias.strip().strip('"')
        low = view.lower()
        # 'abre carpeta descargas' / 'abre mis archivos' -> carpeta real
        if low.startswith(("carpeta", "mis ", "mi ")):
            word = low.rsplit(" ", 1)[-1].strip(" .")
            folders = {
                "descarga": "Downloads", "descargas": "Downloads",
                "downloads": "Downloads", "documento": "Documents",
                "documentos": "Documents",
                "escritorio": "Desktop", "desktop": "Desktop",
                "imagen": "Pictures", "imagenes": "Pictures",
                "pictures": "Pictures", "musica": "Music",
                "video": "Videos", "videos": "Videos",
            }
            folder = folders.get(word)
            if folder:
                return str(Path.home() / folder)
        # ruta con separadores o extension conocida: tal cual
        if re.search(r"[\\/]", view) and (":" in view or view.startswith("~")) \
                or re.search(r"\.(exe|lnk|txt|pdf|jpg|png|mp3|mp4|"
                             r"docx?|xlsx?|pptx?|bat)$", low):
            return view
        shortcut = self.apps.find_installed_app(view)
        if shortcut:
            return shortcut
        raise launcher.LauncherError(
            f"No encontre ninguna app ni carpeta llamada \"{alias}\". "
            "Dame la ruta exacta (ej: C:\\...) y la abro a la primera.")

    # -- permisos (aura/access.py): tu decide, log guarda ---------------------
    def _grants(self) -> dict:
        return self.settings.get("grants") or {}

    def _grant(self, perm: str) -> None:
        if perm not in access.GRANT_LABELS:
            self._chat_message("system",
                               "Permiso no reconocido: " + str(perm))
            return
        grants = access.grant(self._grants(), perm)
        if perm == access.GRANT_SCREEN_WATCH:
            grants = access.grant(grants, access.GRANT_SCREEN_VISION)
        self.settings.set("grants", grants)
        self.db.audit("grant", perm)
        self._chat_message("aura", access.COPY_GRANTEE[perm])
        if perm == access.GRANT_SCREEN_WATCH:
            self._screen_watch()

    def _grant_app(self, target: str) -> None:
        """'permite abrir spotify': agrega esa app a la lista con busqueda."""
        def worker() -> None:
            shortcut = self.apps.find_installed_app(target)
            if not shortcut:
                self.window.append(
                    "error",
                    f"No encontre ninguna app instalada llamada \"{target}\" "
                    "en el menu de inicio. Dame su nombre exacto o la ruta.")
                return
            entries = list(self.settings.get("apps") or [])
            app_id = "grant:" + launcher.normalize(target)
            if not any(e.get("id") == app_id for e in entries):
                entries.append({"id": app_id, "name": target,
                                "aliases": [target], "type": "open",
                                "target": shortcut, "args": [],
                                "available": True})
                self.settings.set("apps", entries)
                self.apps.reload(entries)
            self.db.audit("grant_app", f"app={target} lnk={shortcut}")
            msg = (f"Permitido: '{target}' entra en mi lista y lo abro "
                   "cuando me lo pidas (queda en tu settings.json).")
            self.window.post(lambda: (self.db.add_message("aura", msg),
                                      self.window.append("aura", msg)))
        threading.Thread(target=worker, name="aura-grant-app",
                         daemon=True).start()

    def _revoke(self, what: str) -> None:
        view = what.lower()
        grants = self._grants()
        if "todo" == view or view in ("all", "todas"):
            self.settings.set("grants", access.revoke_all())
            self.db.audit("revoke", "all")
            self._chat_message("system",
                               "Todos mis permisos revocados: vuelvo a la "
                               "lista estricta de apps y no miro pantalla.")
            self._screen_stop(quiet=True)
            return
        if "pantalla" in view or "pantall" in view:
            if "vivo" in view or "tiempo" in view or "vigia" in view:
                grants = access.revoke(grants, access.GRANT_SCREEN_WATCH)
                self._screen_stop(quiet=True)
                note = access.COPY_REVOKED[access.GRANT_SCREEN_WATCH]
            else:
                grants = access.revoke(grants, access.GRANT_SCREEN_WATCH)
                grants = access.revoke(grants, access.GRANT_SCREEN_VISION)
                self._screen_stop(quiet=True)
                note = access.COPY_REVOKED[access.GRANT_SCREEN_VISION]
        elif "abrir" in view or "app" in view or "programa" in view:
            grants = access.revoke(grants, access.GRANT_OPEN_APPS_FULL)
            note = access.COPY_REVOKED[access.GRANT_OPEN_APPS_FULL]
        else:
            self._chat_message(
                "system",
                "No entendi que permiso quieres revocar. Dicelo asi: "
                "'revoca abrir todo' / 'revoca ver pantalla' / 'revoca "
                "mirar pantalla en vivo' / 'revoca todo'.")
            return
        self.settings.set("grants", grants)
        self.db.audit("revoke", what)
        self._chat_message("system", note)

    # -- pantalla: mirar a peticion y modo vigia ------------------------------
    def _screen_ask(self, question: str) -> None:
        """Pregunta del usuario SOBRE su pantalla (juego, codigo, error).

        La respuesta la da el modelo de vision mirando la captura real;
        util para 'para donde camino en este juego' o 'como arreglo este
        error de compilacion' sin salir de la barra.
        """
        if not self._require_screen_grant():
            return
        q = (question or "").strip()
        prompt = (
            "Mira esta captura de la pantalla del usuario y responde su "
            "pregunta con pasos concretos basados en lo que VES (espanol, "
            "directo, max 4 frases). Pregunta: " + q)
        self._chat_message("system", "Mirando tu pantalla...")
        self.db.audit("screen_vision", "ask")

        def worker() -> None:
            self._screen_describe(None, prompt)

        threading.Thread(target=worker, name="aura-screen-ask",
                         daemon=True).start()

    def _screen_look(self) -> None:
        if not self._require_screen_grant():
            return
        def worker() -> None:
            self._screen_describe(
                None,
                "Describe en espanol (max 3 frases) lo principal de esta "
                "captura de la pantalla del usuario: que app/nombre y "
                "contenido ves.")
        threading.Thread(target=worker, name="aura-screen-look",
                         daemon=True).start()

    def _screen_watch(self) -> None:
        if not self._require_screen_grant(watch=True):
            return
        if self._screen_watcher is not None and self._screen_watcher.running:
            self._chat_message(
                "aura", "El modo vigia ya esta corriendo; 'deja de mirar' "
                        "lo apaga.")
            return
        seconds = float(self.settings.get("screen_watch_seconds") or 8.0)
        watcher = screen_mod.ScreenWatcher(
            seconds,
            on_start=lambda shot: self._screen_describe(
                shot,
                "Esta captura es la pantalla del usuario a la que ya tienes "
                "permiso de mirar: describe en espanol (max 2 frases) que "
                "estoy viendo."),
            on_change=lambda shot: self._screen_describe(
                shot,
                "La pantalla del usuario acaba de cambiar. En espanol y en "
                "1-2 frases: que CAMBIA respecto a lo que habia antes?"),
            on_error=lambda message: self.window.append("error", message))
        self._screen_watcher = watcher
        watcher.start()
        self.db.audit("grant", "screen_watch_started")
        self._chat_message(
            "aura",
            f"Modo vigia vivo: miro tu pantalla cada {int(seconds)} "
            "segundos y solo te hablo si cambio de verdad. 'deja de "
            "mirar' lo apaga.")

    def _screen_stop(self, quiet: bool = False) -> None:
        watcher = self._screen_watcher
        if watcher is not None:
            watcher.stop()
            self._screen_watcher = None
            self.db.audit("grant", "screen_watch_stopped")
        if not quiet:
            self._chat_message(
                "system", "Modo vigia apagado: dejo de mirar tu pantalla.")

    def _require_screen_grant(self, watch: bool = False) -> bool:
        perm = access.GRANT_SCREEN_WATCH if watch else access.GRANT_SCREEN_VISION
        if access.is_granted(self._grants(), perm):
            return True
        # honestidad: nunca espiar sin permiso
        self.db.audit("intent_decision",
                      f"intent=screen_{('watch' if watch else 'look')} "
                      "decision=no_grant")
        self._chat_message(
            "system",
            "No miro tu pantalla sin tu permiso explicito. Escribeme:\n"
            "  - permite ver mi pantalla      (a peticion, una captura)\n"
            "  - permite mirar pantalla en vivo (modo vigia)\n"
            "y solo entro cuando tu me lo des (revocable siempre).")
        return False

    def _screen_describe(self, shot: bytes | None, prompt: str) -> None:
        """Captura (si falta) + vision del cerebro; reply hablado y en chat."""
        try:
            if shot is None:
                shot = screen_mod.capture()
            url = screen_mod.to_data_url(shot)
            text, meta = self.brain.llm.chat_image(url, prompt)
        except Exception as exc:
            self.db.audit("screen_vision", f"error={getattr(exc, 'category', 'fail')}")
            self._chat_message(
                "system", f"No pude leer la pantalla ahora: {exc}",
                speak=True)
            return
        self.db.audit("screen_vision",
                      f"provider={meta.get('provider')} chars={len(text or '')}")
        if not text:
            self._chat_message(
                "system", "El cerebro no dijo nada de la pantalla; "
                "prueba a mirar de nuevo.", speak=True)
            return
        self._chat_message("aura", text.replace("*", "").strip())

    # -- misc -------------------------------------------------------------
    def _say_greeting(self) -> None:
        self._chat_message("aura", self.args.say)

    @staticmethod
    def _notify_already_running() -> None:
        import ctypes

        ctypes.windll.user32.MessageBoxW(
            None, "AURA Desktop ya se esta ejecutando ( icono en bandeja ).",
            "AURA Desktop", 0x40)


def dpi_aware() -> None:
    """AURA mide en píxeles físicos, como la ventana de la barra.

    Si el proceso estuviera escalado por Windows, el alto que manda la página
    (en píxeles físicos) y el que pide AURA al redimensionar no hablarían del
    mismo píxel. Debe llamarse antes de crear cualquier ventana.

    Se pide Per-Monitor V2 primero: la barra nativa (aura.qbar) vive en este
    proceso y así su texto sale nítido en cada monitor con la escala que tenga.
    Si Windows no lo da, se cae al system-aware de siempre.
    """
    try:
        import ctypes

        try:
            context = ctypes.c_void_p(-4)   # DPI_AWARENESS_CONTEXT_PM_V2
            if ctypes.windll.user32.SetProcessDpiAwarenessContext(context):
                return
        except Exception:                                    # pragma: no cover
            pass
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)   # system aware
        except Exception:                                    # pragma: no cover
            ctypes.windll.user32.SetProcessDPIAware()
    except Exception:                                        # pragma: no cover
        pass


def main() -> None:
    dpi_aware()
    app = AuraApp()
    app.run()


if __name__ == "__main__":
    main()
