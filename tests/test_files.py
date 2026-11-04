"""Archivos y carpetas por VOZ: modulo puro (aura/files.py) + router + app.

Reglas criticas probadas aqui:
- nombres limpios (reservados de Windows -> vacio),
- SOLO raices conocidas del usuario,
- crear nunca pisa (usa " (2)"),
- borrar necesita frase ESCRITA exacta y va a la papelera.
"""

import shutil
import tempfile
import time
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from aura import files as f


# -- nombres -------------------------------------------------------------------
def test_clean_name_basic():
    assert f.clean_name(" lista del mercado. ") == "lista del mercado"
    assert f.clean_name("Roblox!") == "Roblox"


def test_clean_name_rejects_reserved_and_empty():
    # reservados de Windows: no se permiten aunque el LLM los insinue
    for bad in ("", "   ", "con", "aux", "prn", "nul", "?.", "''"):
        assert f.clean_name(bad) == ""


def test_clean_name_strips_quotes_and_invalid_chars():
    assert f.clean_name('"mi:lista"?') == "mi lista"


def test_clean_name_never_grows_past_limit():
    assert len(f.clean_name("x" * 300)) <= f.MAX_NAME_LEN


# -- raices --------------------------------------------------------------------
ROOTS_EXPECT = {"escritorio": "Desktop", "documentos": "Documents",
                "descargas": "Downloads", "imagenes": "Pictures",
                "musica": "Music", "videos": "Videos"}


def test_every_declared_root_maps_to_a_profile_folder():
    for alias, real in ROOTS_EXPECT.items():
        assert f.ROOTS[alias] == real


def test_folder_hint_only_known_roots():
    assert f.folder_hint("creala en descargas") == "descargas"
    assert f.folder_hint("ponlo en el escritorio") == "escritorio"
    assert f.folder_hint("en mis documentos") in ("documentos",
                                                 "mis documentos")
    assert f.folder_hint("sin raiz explicita") is None


def test_root_dir_unknown_alias_falls_to_default(sandbox):
    with patch.object(Path, "home", Mock(return_value=sandbox)):
        # alias desconocido -> perfil por defecto (Desktop)
        assert f.root_dir("system32") == sandbox / "Desktop"


# -- crear / resolver -----------------------------------------------------------
@pytest.fixture()
def sandbox():
    base = Path(tempfile.mkdtemp(prefix="aura-files-test-"))
    for name in ("Desktop", "Documents", "Downloads"):
        (base / name).mkdir()
    with patch.object(Path, "home", Mock(return_value=base)), \
            patch.object(f, "_profile_dir", lambda profile: base / profile):
        with patch.object(f, "root_dir", lambda root: base / "Desktop"):
            yield base
    shutil.rmtree(base, ignore_errors=True)


def test_unique_path_never_overwrites(sandbox):
    first = f.unique_path(sandbox / "Desktop", "compras")
    first.parent.mkdir(exist_ok=True)
    first.write_text("a", encoding="utf-8")
    second = f.unique_path(sandbox / "Desktop", "compras")
    assert second.name == "compras (2).txt"


def test_resolve_existing_file_searches_roots(sandbox):
    target = sandbox / "Documents" / "receta.txt"
    target.write_text("pan", encoding="utf-8")
    found = f.resolve_existing_file("receta", "documentos")
    assert found == target
    # nunca "encuentra" algo que no existe
    assert f.resolve_existing_file("no_existe_por_favor",
                                   "documentos") is None


def test_create_folder_ok(sandbox):
    ok, _detail = f.create_folder(sandbox / "Desktop" / "roblox")
    assert ok and (sandbox / "Desktop" / "roblox").is_dir()


def test_peek_text_vacio_y_contenido(sandbox):
    empty = sandbox / "Desktop" / "vazio.txt"
    empty.write_text("", encoding="utf-8")
    ok, message = f.peek_text(empty)
    assert ok and "vac" in message
    full = sandbox / "Desktop" / "receta.txt"
    full.write_text("harina y cafe", encoding="utf-8")
    ok, content = f.peek_text(full)
    assert ok and "harina" in content


def test_recycle_sends_to_the_bin_and_reports_failure_honestly(sandbox):
    ghost = sandbox / "Desktop" / "borrame.txt"
    ghost.write_text("x", encoding="utf-8")
    ok, detail = f.recycle(ghost)
    assert ok and detail == "papelera" and not ghost.exists()
    # inexistente: error honesto, NUNCA "hecho"
    ok2, detail2 = f.recycle(sandbox / "Desktop" / "nada.txt")
    assert not ok2 and "Ya no existe" in detail2


# -- router ---------------------------------------------------------------------
def test_router_phrases_map_to_file_intents():
    from aura import router

    folder = router.route("crea una carpeta roblox")
    assert (folder.intent, folder.arg) == ("create_folder", "roblox")
    folder2 = router.route("creame un folder minecraft en descargas")
    assert (folder2.intent, folder2.slots["root"]) == ("create_folder",
                                                       "descargas")
    doc = router.route("crea un documento karaoke en escritorio")
    assert (doc.intent, doc.arg, doc.slots["root"]) == \
        ("create_file", "karaoke", "escritorio")
    doc2 = router.route(
        "crea un archivo notas en descargas con el texto preparar cena")
    assert (doc2.intent, doc2.arg, doc2.slots["content"]) == \
        ("create_file", "notas", "preparar cena")
    note = router.route("agregale leche al archivo compras")
    assert note.intent == "append_file"
    assert (note.arg, note.slots["text"]) == ("compras", "leche")
    read1 = router.route("lee el archivo compras")
    read2 = router.route("que dice mi bloc de notas lista")
    assert (read1.intent, read2.intent) == ("read_file", "read_file")
    dele = router.route("borra la carpeta roblox en escritorio")
    assert (dele.intent, dele.slots["kind"],
            dele.slots["root"]) == ("delete_file", "folder", "escritorio")


def test_router_handles_block_notepad_location_and_automatic_name():
    from aura import router

    command = router.route(
        "creame un block de notas en el escritorio y llamalo como quieras")
    assert command is not None
    assert (command.intent, command.arg, command.slots["root"]) == (
        "create_file", "Notas", "escritorio")


def test_router_splits_chained_folder_and_note_creation():
    from aura import router

    command = router.route(
        "crea un folder llámalo cajas y crea un bloc de notas dentro de él")
    assert command is not None
    assert (command.intent, command.arg, command.slots) == (
        "create_folder_file", "Notas",
        {"folder_name": "cajas", "root": ""})

    named = router.route(
        "crea una carpeta llamada Cajas y crea un bloc de notas lista "
        "dentro de ella")
    assert named is not None
    assert (named.intent, named.arg, named.slots["folder_name"]) == (
        "create_folder_file", "lista", "Cajas")


def test_router_resolves_unspecified_folder_reference_from_recent_context():
    from aura import router

    command = router.route_file_followup(
        "ahora crea un bloc de notas dentro de ella", "",
        recent_folder_name="cajas")
    assert command is not None
    assert (command.intent, command.arg, command.slots["recent_folder"]) == (
        "create_file", "Notas", True)
    assert router.route_file_followup(
        "ahora crea un bloc de notas dentro de ella", "") is None
    unresolved = router.route(
        "ahora crea un bloc de notas dentro de ella")
    assert unresolved is not None
    assert unresolved.intent == "clarify_file_destination"

    named_without_context = router.route(
        "crea un bloc de notas dentro de esa carpeta")
    assert named_without_context is not None
    assert named_without_context.intent == "clarify_file_destination"


def test_router_preserves_custom_note_name_and_extracts_location_after_text():
    from aura import router

    command = router.route(
        "crea un bloc de notas llamado Proyecto Aura "
        "y que diga hola en documentos")
    assert command is not None
    assert (command.intent, command.arg, command.slots["root"],
            command.slots["content"]) == (
        "create_file", "Proyecto Aura", "documentos", "hola")


def test_router_routes_append_text_to_recent_note_without_reasking():
    from aura import router

    command = router.route_file_followup(
        "ahora agrega un texto que diga Hola, señor", "Notas")
    assert command is not None
    assert (command.intent, command.arg, command.slots["text"],
            command.slots["recent_file"]) == (
        "append_file", "Notas", "Hola, señor", True)
    assert router.route_file_followup(
        "ahora agrega un texto que diga Hola", "") is None


def test_router_tasks_still_win_for_tasks():
    # "crea una tarea X" NO es un archivo: sigue siendo create_task
    from aura import router

    cmd = router.route("crea una tarea comprar pan")
    assert cmd.intent == "create_task"


def test_router_files_grant_phrase():
    from aura import router

    assert router.route("permiteme escribir archivos").intent == "grant"
    assert router.route(
        "permite abrir archivos y carpetas").slots == {}


# -- app: permiso + operaciones ---------------------------------------------------
class _SettingsDouble:
    def __init__(self, values):
        self._values = dict(values)

    def get(self, key, default=None):
        return self._values.get(key, default)

    def set(self, key, value):
        self._values[key] = value


def _app(tmp_path):
    from aura.app import AuraApp

    app = AuraApp.__new__(AuraApp)
    app.settings = _SettingsDouble({"grants": {"files_full": True}})
    app.db = Mock()
    app._chat_message = Mock()
    app.log = Mock()
    return app


def app_sandbox(tmp_path):
    base = Path(tempfile.mkdtemp(prefix="aura-app-files-"))
    for name in ("Desktop", "Documents", "Downloads"):
        (base / name).mkdir()
    return base


def test_app_creates_a_real_empty_file_and_opens_it():
    base = app_sandbox(None)
    app = _app(base)
    try:
        with patch.object(_files_mod(), "root_dir",
                          lambda root: base / "Desktop"):
            app._create_file("lista del mercado")
        created = base / "Desktop" / "lista del mercado.txt"
        assert created.read_text(encoding="utf-8") == ""
        assert app.db.audit.called and created.exists()
    finally:
        shutil.rmtree(base, ignore_errors=True)


def test_app_create_file_with_dictated_content():
    base = app_sandbox(None)
    app = _app(base)
    try:
        with patch.object(_files_mod(), "root_dir",
                          lambda root: base / "Desktop"):
            app._create_file("notas", content="preparar cena")
        created = base / "Desktop" / "notas.txt"
        assert created.read_text(encoding="utf-8") == "preparar cena"
    finally:
        shutil.rmtree(base, ignore_errors=True)


def test_app_creates_folder_then_note_inside_it_from_one_request():
    from aura import router

    base = app_sandbox(None)
    app = _app(base)
    try:
        command = router.route(
            "crea un folder llámalo cajas y crea un bloc de notas dentro de él")
        with patch.object(_files_mod(), "root_dir",
                          lambda root: base / "Desktop"):
            app._execute(command)

        folder = base / "Desktop" / "cajas"
        assert folder.is_dir()
        assert (folder / "Notas.txt").is_file()
        assert not (base / "Desktop" / "cajas y crea un bloc de notas"
                    " dentro de él").exists()
    finally:
        shutil.rmtree(base, ignore_errors=True)


def test_chained_creation_still_requires_written_file_permission():
    from aura import router

    base = app_sandbox(None)
    app = _app(base)
    app.settings._values["grants"] = {}
    try:
        command = router.route(
            "crea un folder llámalo cajas y crea un bloc de notas dentro de él")
        with patch.object(_files_mod(), "root_dir",
                          lambda root: base / "Desktop"):
            app._execute(command)

        assert not (base / "Desktop" / "cajas").exists()
        assert app._pending_files_action[0].intent == "create_folder_file"
    finally:
        shutil.rmtree(base, ignore_errors=True)


def test_app_remembers_recent_folder_for_followup_file_request():
    from aura import router

    base = app_sandbox(None)
    app = _app(base)
    try:
        with patch.object(_files_mod(), "root_dir",
                          lambda root: base / "Desktop"):
            app._execute(router.route("crea una carpeta cajas"))
            command = router.route_file_followup(
                "ahora crea un bloc de notas dentro de ella", "",
                recent_folder_name="cajas")
            assert command is not None
            app._execute(command)

        assert (base / "Desktop" / "cajas" / "Notas.txt").is_file()
    finally:
        shutil.rmtree(base, ignore_errors=True)


def test_app_remembers_created_note_for_the_next_append_turn():
    from aura import router

    base = app_sandbox(None)
    app = _app(base)
    try:
        with patch.object(_files_mod(), "root_dir",
                          lambda root: base / "Desktop"):
            app._execute(router.route(
                "creame un block de notas en el escritorio "
                "y llamalo como quieras"))
            created = base / "Desktop" / "Notas.txt"
            assert created.is_file()

            command = router.route_file_followup(
                "ahora agrega un texto que diga hola",
                created.stem)
            assert command is not None
            command.slots["recent_file"] = True
            app._execute(command)

        assert created.read_text(encoding="utf-8") == "hola"
        assert app.db.audit.call_count >= 2
        assert any("Agregado a" in call.args[1]
                   for call in app._chat_message.call_args_list)
    finally:
        shutil.rmtree(base, ignore_errors=True)


def test_app_append_to_existing_file():
    base = app_sandbox(None)
    app = _app(base)
    try:
        target = base / "Documents" / "compras.txt"
        target.write_text("cafe", encoding="utf-8")
        with patch.object(_files_mod(), "_profile_dir",
                          lambda profile: base / profile):
            app._append_file("compras", "leche")
        assert target.read_text(encoding="utf-8") == "cafe\nleche"
    finally:
        shutil.rmtree(base, ignore_errors=True)


def test_app_delete_asks_written_phrase_and_recycles():
    base = app_sandbox(None)
    app = _app(base)
    try:
        target = base / "Desktop" / "vender.txt"
        target.write_text("x", encoding="utf-8")
        with patch.object(_files_mod(), "_profile_dir",
                          lambda profile: base / profile):
            app._delete_file("vender")
        # pide frase exacta ESCRITA; nada se borro todavia
        assert target.exists()
        ask = app._chat_message.call_args[0][1]
        assert "confirmo borrar vender" in ask
        kind, phrase, deadline = app._pending_files_delete
        assert time.monotonic() < deadline
        # confirmacion escrita -> papelera
        app._files_delete_confirmed(kind)
        assert not target.exists()
        ok = [c for c in app._chat_message.call_args_list
              if "papelera" in (c[0][1] if c[0] else "")]
        assert ok
    finally:
        shutil.rmtree(base, ignore_errors=True)


def test_app_files_denied_without_grant():
    from aura.app import AuraApp

    base = app_sandbox(None)
    app = AuraApp.__new__(AuraApp)
    app.settings = _SettingsDouble({"grants": {}})   # SIN permiso files_full
    app.db = Mock()
    app._chat_message = Mock()
    try:
        app._create_file("no permitido")
        assert not (base / "Desktop" / "no permitido.txt").exists()
        denial = app._chat_message.call_args[0][1]
        assert "permiteme escribir archivos" in denial
    finally:
        shutil.rmtree(base, ignore_errors=True)


def test_file_action_runs_after_typed_permission_without_repeating_request():
    from aura import router

    base = app_sandbox(None)
    app = _app(base)
    app.settings._values["grants"] = {}
    try:
        with patch.object(_files_mod(), "root_dir",
                          lambda root: base / "Desktop"):
            app._execute(router.route("crea un bloc de notas notas"))
            assert not (base / "Desktop" / "notas.txt").exists()
            assert app._pending_files_action is not None

            app._execute(router.route("permiteme escribir archivos"))

        created = base / "Desktop" / "notas.txt"
        assert created.is_file()
        assert app.settings.get("grants")["files_full"] is True
        assert app._pending_files_action is None
        messages = [call.args[1] for call in app._chat_message.call_args_list]
        assert any("permiso escrito" in message for message in messages)
        assert any("Listo, creé" in message for message in messages)
    finally:
        shutil.rmtree(base, ignore_errors=True)


def test_voice_cannot_grant_files_permission_or_run_pending_action():
    from aura import router

    base = app_sandbox(None)
    app = _app(base)
    app.settings._values["grants"] = {}
    try:
        with patch.object(_files_mod(), "root_dir",
                          lambda root: base / "Desktop"):
            app._execute(router.route("crea una carpeta notas"), voice=True)
            app._execute(router.route("permiteme escribir archivos"),
                         voice=True)

        assert not app.settings.get("grants")
        assert not (base / "Desktop" / "notas").exists()
        assert app._pending_files_action is not None
        assert any("por escrito" in call.args[1]
                   for call in app._chat_message.call_args_list)
    finally:
        shutil.rmtree(base, ignore_errors=True)


def test_typed_yes_confirms_only_the_pending_file_permission():
    from aura import router

    base = app_sandbox(None)
    app = _app(base)
    app.settings._values["grants"] = {}
    try:
        app._pending_files_action = (
            router.route("crea una carpeta notas"),
            time.monotonic() + 120.0)
        with patch("aura.app.threading.Thread") as thread:
            assert app._handle_pending_files_action_reply("sí", voice=False)

        app._pending_files_action = None
        thread.assert_called_once()
        assert thread.call_args.kwargs["args"][0].intent == "grant"
        assert thread.call_args.kwargs["args"][0].arg == "files_full"
    finally:
        shutil.rmtree(base, ignore_errors=True)


def _files_mod():
    """El modulo files tal como lo importa aura.app (alias files_mod)."""
    from aura import files
    return files
