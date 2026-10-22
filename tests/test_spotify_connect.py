"""Tests de AURA con Spotify: flujo de playlist (biblioteca -> catalogo ->
reproduccion verificada), comandos de biblioteca y fast-paths de media."""

import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from aura.app import AuraApp
from aura import spotify_api as spotify_api_mod
from aura import spotify_library as library_mod
from aura.spotify_play import PlaybackResult


class SyncThread:
    def __init__(self, target=None, **_kw):
        self._target = target

    def start(self):
        if self._target is not None:
            self._target()


def make_app(library=None):
    app = AuraApp.__new__(AuraApp)
    app._chat_message = Mock()
    app._audit = Mock()
    app.db = Mock()
    app.log = Mock()
    app.tray = SimpleNamespace(notify=Mock())
    app.secrets = Mock()
    app.secrets.get_integration_oauth_client.return_value = ("cid", "csec")
    app.secrets.get_integration_secret.return_value = "token"
    app.settings = Mock()
    app.settings.get.side_effect = lambda key, default=None: {
        "spotify_integration_enabled": True,
        "spotify_ui_automation": True,
        "spotify_uri_variant": "simple",
    }.get(key, default)
    if library is None:
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        library = library_mod.SpotifyLibrary(db_path=tmp.name)
    app.spotify_library = library
    app._pending_spotify = []
    app._pending_spotify_delete = None
    app._pending_spotify_save = None
    return app


def spoken(app):
    return [c.args[1] for c in app._chat_message.call_args_list
            if c.kwargs.get("speak")]


class LibraryCommandTests(unittest.TestCase):
    def test_guarda_desde_el_portapapeles(self):
        app = make_app()
        with patch.object(AuraApp, "_clipboard_text",
                          return_value="https://open.spotify.com/playlist/"
                                       "3XDS60A7USimwc1uRITZ7h?si=abc"), \
                patch.object(AuraApp, "_chat_message"):
            handled = app._spotify_library_command(
                "guarda esta playlist como gym")
        self.assertTrue(handled)
        matches = app.spotify_library.match("gym")
        self.assertEqual(matches[0]["spotify_id"], "3XDS60A7USimwc1uRITZ7h")
        self.assertIn("Guardada", " ".join(spoken(app)))

    def test_sin_link_no_inventa(self):
        app = make_app()
        with patch.object(AuraApp, "_clipboard_text", return_value=""), \
                patch.object(AuraApp, "_chat_message"):
            app._spotify_library_command("guarda esta playlist como gym")
        self.assertEqual(app.spotify_library.match("gym"), [])
        self.assertIn("portapapeles", " ".join(spoken(app)))

    def test_lista_la_biblioteca(self):
        app = make_app()
        app.spotify_library.seed()
        with patch.object(AuraApp, "_chat_message"):
            handled = app._spotify_library_command("mis playlists")
        self.assertTrue(handled)
        self.assertIn("3", " ".join(spoken(app)))

    def test_renombrar(self):
        app = make_app()
        app.spotify_library.seed()
        with patch.object(AuraApp, "_chat_message"):
            app._spotify_library_command("renombra coding a programar2")
        aliases = {a for p in app.spotify_library.playlists()
                   for a in p["aliases"]}
        self.assertIn("programar2", aliases)

    def test_borrar_pide_confirmacion(self):
        app = make_app()
        app.spotify_library.seed()
        with patch.object(AuraApp, "_chat_message"):
            app._spotify_library_command("borra mi playlist coding")
        self.assertIn("¿Seguro", " ".join(spoken(app)))
        # todavia esta: no se borra sin confirmar
        self.assertTrue(app.spotify_library.match("coding"))

    def test_borrar_con_si(self):
        app = make_app()
        app.spotify_library.seed()
        with patch.object(AuraApp, "_chat_message"):
            app._spotify_library_command("borra mi playlist coding")
            app._spotify_library_command("si")
        self.assertEqual(app.spotify_library.match("coding"), [])

    def test_borrar_con_no(self):
        app = make_app()
        app.spotify_library.seed()
        with patch.object(AuraApp, "_chat_message"):
            app._spotify_library_command("borra mi playlist coding")
            app._spotify_library_command("no")
        self.assertTrue(app.spotify_library.match("coding"))

    def test_guarda_credenciales(self):
        app = make_app()
        with patch.object(AuraApp, "_chat_message"):
            app._spotify_library_command(
                "spotify cliente 1234567890 abcdefghijkl")
        app.secrets.set_integration_oauth_client.assert_called_once_with(
            "spotify", "1234567890", "abcdefghijkl")

    def test_borra_credenciales(self):
        app = make_app()
        app.secrets.delete_integration_oauth_client.return_value = True
        with patch.object(AuraApp, "_chat_message"):
            handled = app._spotify_library_command(
                "borra las credenciales de spotify")
        self.assertTrue(handled)
        app.secrets.delete_integration_oauth_client.assert_called_once_with(
            "spotify")
        self.assertIn("borradas", " ".join(spoken(app)).lower())

    def test_texto_normal_no_se_toca(self):
        app = make_app()
        self.assertFalse(app._spotify_library_command("pon la cancion favorita"))


class ClipboardTests(unittest.TestCase):
    """REGRESION: en 64 bits el puntero del portapapeles se truncaba y
    el link nunca llegaba (restype de GetClipboardData)."""

    def test_lee_el_portapapeles(self):
        app = make_app()
        link = ("https://open.spotify.com/playlist/"
                "3XDS60A7USimwc1uRITZ7h?si=abc")
        try:
            import subprocess
            subprocess.run(["powershell", "-Command",
                            f"Set-Clipboard -Value '{link}'"],
                           capture_output=True, timeout=20)
        except Exception:
            self.skipTest("sin portapapeles en este entorno")
        text = app._clipboard_text()
        self.assertIn("open.spotify.com", text)

    def test_portapapeles_vacio_no_rompe(self):
        app = make_app()
        self.assertIsInstance(app._clipboard_text(), str)


class ResolveTests(unittest.TestCase):
    def test_encuentra_en_la_biblioteca(self):
        app = make_app()
        app.spotify_library.seed()
        resolved = app._spotify_resolve("codign")
        self.assertEqual(resolved["kind"], "library")
        self.assertEqual(resolved["playlist"]["spotify_id"],
                         "3XDS60A7USimwc1uRITZ7h")

    def test_pregunta_si_hay_varios(self):
        app = make_app()
        app.spotify_library.seed()
        app.spotify_library.add("drill latino", "2NTny8jD3vJcjS7HtYOk9s",
                                "Drill Latino")
        resolved = app._spotify_resolve("drill")
        self.assertEqual(resolved["kind"], "ask")
        self.assertGreaterEqual(len(resolved["candidates"]), 2)

    def test_busca_en_el_catalogo_si_no_esta_en_la_biblioteca(self):
        app = make_app()
        catalog = Mock()
        catalog.search.return_value = [
            {"id": "3XDS60A7USimwc1uRITZ7h", "uri": "spotify:playlist:x",
             "name": "Cumbia Vieja", "owner": "Alguien", "description": ""}]
        with patch.object(AuraApp, "_spotify_catalog", return_value=catalog):
            resolved = app._spotify_resolve("cumbia vieja")
        self.assertEqual(resolved["kind"], "search")
        catalog.search.assert_called_once()

    def test_sin_credenciales_no_busca(self):
        app = make_app()
        app.secrets.get_integration_oauth_client.return_value = ("", "")
        with patch.object(AuraApp, "_spotify_catalog") as factory:
            resolved = app._spotify_resolve("cumbia vieja")
        factory.assert_not_called()
        self.assertIsNone(resolved)


class PlayFlowTests(unittest.TestCase):
    def test_pone_y_verifica(self):
        app = make_app()
        app.spotify_library.seed()
        with patch("aura.app.threading.Thread", SyncThread), \
                patch("aura.app.spotify_play_mod.play_playlist") as play, \
                patch.object(AuraApp, "_chat_message"):
            play.return_value = spotify_play_result(True, "uia", "pumpkin spice")
            app._play_music("mi playlist coding session")
        play.assert_called_once()
        text = " ".join(spoken(app))
        self.assertIn("Sonando: pumpkin spice", text)
        self.assertIn("Coding Sesion", text)

    def test_no_dice_suena_si_no_verifico(self):
        app = make_app()
        app.spotify_library.seed()
        with patch("aura.app.threading.Thread", SyncThread), \
                patch("aura.app.spotify_play_mod.play_playlist") as play, \
                patch.object(AuraApp, "_chat_message"):
            play.return_value = spotify_play_result(
                False, "uia", "no encontre el boton de play")
            app._play_music("mi playlist coding session")
        text = " ".join(spoken(app))
        self.assertNotIn("Sonando:", text)
        self.assertIn("no pude confirmar", text)

    def test_sin_match_pide_el_link(self):
        app = make_app()
        app.secrets.get_integration_oauth_client.return_value = ("", "")
        with patch("aura.app.threading.Thread", SyncThread), \
                patch("aura.app.spotify_play_mod.play_playlist") as play, \
                patch.object(AuraApp, "_chat_message"):
            app._play_music("mi playlist inexistente")
        play.assert_not_called()
        self.assertIn("link", " ".join(spoken(app)))

    def test_elegir_un_resultado_lo_pone_y_ofrece_guardarlo(self):
        app = make_app()
        app._pending_spotify = [
            {"id": "3XDS60A7USimwc1uRITZ7h", "name": "Cumbia Vieja",
             "owner": "Alguien", "kind": "search"}]
        result = PlaybackResult(True, "uri", "", status={
            "title": "Cumbia", "artist": "X", "playing": True}, changed=True)
        with patch("aura.app.threading.Thread", SyncThread), \
                patch("aura.app.spotify_play_mod.play_playlist",
                      return_value=result) as play, \
                patch.object(AuraApp, "_chat_message"):
            app._spotify_pick_candidate("la primera")
        play.assert_called_once()
        self.assertEqual(play.call_args.args[0], "3XDS60A7USimwc1uRITZ7h")
        self.assertIn("La guardo como", " ".join(spoken(app)))


def spotify_play_result(ok, step, title=""):
    from aura.spotify_play import PlaybackResult
    status = {"title": title, "artist": "lofi coding", "playing": True} \
        if ok else None
    return PlaybackResult(ok, step, "mensaje", status=status, changed=ok)


class LikedSongsTests(unittest.TestCase):
    def test_me_gusta_usa_el_cliente(self):
        app = make_app()
        app.spotify_library.seed()
        with patch("aura.app.threading.Thread", SyncThread), \
                patch("aura.app.spotify_uia_mod.click_liked_songs",
                      return_value=True) as click, \
                patch("aura.app.mediasess.snapshot",
                      side_effect=[None, {"title": "Gotas De Lluvia",
                                          "artist": "Grupo Niche",
                                          "playing": True}]), \
                patch.object(AuraApp, "_chat_message"):
            app._play_music("mis me gusta")
        click.assert_called_once()
        self.assertIn("Me gusta", " ".join(spoken(app)))

    def test_sin_automatizacion_no_lo_toca(self):
        app = make_app()
        app.settings.get.side_effect = lambda key, default=None: {
            "spotify_integration_enabled": True,
            "spotify_ui_automation": False,
            "spotify_uri_variant": "simple",
        }.get(key, default)
        with patch("aura.app.threading.Thread", SyncThread), \
                patch("aura.app.spotify_uia_mod.click_liked_songs") as click, \
                patch.object(AuraApp, "_chat_message"):
            app._play_music("mis me gusta")
        click.assert_not_called()


class LibraryFirstTests(unittest.TestCase):
    """'pon drill city' es SU playlist, no una cancion con ese nombre."""

    def test_alias_de_la_biblioteca_manda_sobre_la_web(self):
        app = make_app()
        app.spotify_library.seed()
        app.brain = SimpleNamespace(
            find_spotify_uri=lambda q, owner="": "spotify:track:0EQxkn")
        result = PlaybackResult(True, "uia", "", status={
            "title": "Baby Please", "artist": "George Gambino",
            "playing": True}, changed=True)
        with patch("aura.app.threading.Thread", SyncThread), \
                patch("aura.app.spotify_play_mod.play_playlist",
                      return_value=result) as play, \
                patch.object(AuraApp, "_song_flow") as song, \
                patch.object(AuraApp, "_chat_message"):
            app._play_music("drill city")
        song.assert_not_called()              # ni busco una cancion
        play.assert_called_once()
        self.assertEqual(play.call_args.args[0], "4yC29PxYSEWS7LNtJzCLne")

    def test_una_cancion_sigue_por_la_ruta_de_canciones(self):
        app = make_app()
        app.spotify_library.seed()
        app.brain = SimpleNamespace(find_spotify_uri=lambda q, owner="": None)
        with patch("aura.app.threading.Thread", SyncThread), \
                patch("aura.app.spotify_play_mod.play_playlist") as play, \
                patch.object(AuraApp, "_chat_message"):
            app._play_music("gasolina")
        play.assert_not_called()


    def test_busca_por_web_y_guarda(self):
        """'busca la playlist X y guardala como Y' -> buscador del cerebro
        + mi biblioteca (no necesita la Web API ni Premium)."""
        app = make_app()
        app.brain = SimpleNamespace(
            find_spotify_uri=lambda q, owner="":
            "https://open.spotify.com/playlist/"
            "3XDS60A7USimwc1uRITZ7h?si=abc")
        with patch("aura.app.threading.Thread", SyncThread), \
                patch.object(AuraApp, "_chat_message"):
            handled = app._spotify_library_command(
                "busca la playlist cumbia vieja y guardala como cumbia")
        self.assertTrue(handled)
        matches = app.spotify_library.match("cumbia")
        self.assertTrue(matches)
        self.assertEqual(matches[0]["spotify_id"], "3XDS60A7USimwc1uRITZ7h")

    def test_busqueda_web_sin_resultado_es_honesto(self):
        app = make_app()
        app.brain = SimpleNamespace(find_spotify_uri=lambda q, owner="": None)
        with patch("aura.app.threading.Thread", SyncThread), \
                patch.object(AuraApp, "_chat_message"):
            app._spotify_library_command(
                "busca la playlist cosa rara y guardala como rara")
        self.assertEqual(app.spotify_library.match("rara"), [])
        self.assertIn("No encontre", " ".join(spoken(app)))

    def test_busqueda_limitada_lo_dice(self):
        app = make_app()
        app.brain = SimpleNamespace(
            find_spotify_uri_detail=lambda q, owner="": (None, "rate_limit"))
        with patch("aura.app.threading.Thread", SyncThread), \
                patch.object(AuraApp, "_chat_message"):
            app._spotify_library_command(
                "busca la playlist cosa rara y guardala como rara")
        self.assertIn("limitado", " ".join(spoken(app)).lower())


class SpotifySearchTests(unittest.TestCase):
    """'busca la playlist X' -> la encuentra, la pone y la deja con alias."""

    def test_busca_encuentra_pone_y_guarda_alias(self):
        app = make_app()
        app.brain = SimpleNamespace(
            find_spotify_uri_detail=lambda q, owner="":
            ("spotify:playlist:3XDS60A7USimwc1uRITZ7h", ""))
        with patch("aura.app.threading.Thread", SyncThread), \
                patch("aura.app.threading.Thread", SyncThread), \
                patch.object(AuraApp, "_play_spotify_playlist") as play, \
                patch.object(AuraApp, "_chat_message"):
            app._spotify_search_and_play("la playlist cumbia vieja")
        play.assert_called_once()
        self.assertEqual(play.call_args.args[0], "3XDS60A7USimwc1uRITZ7h")
        aliases = {a for p in app.spotify_library.playlists()
                   for a in p["aliases"]}
        self.assertTrue(any("cumbia" in a for a in aliases))

    def test_sin_resultado_es_honesto(self):
        app = make_app()
        app.brain = SimpleNamespace(
            find_spotify_uri_detail=lambda q, owner="": (None, "not_found"))
        with patch("aura.app.threading.Thread", SyncThread), \
                patch.object(AuraApp, "_play_spotify_playlist") as play, \
                patch.object(AuraApp, "_chat_message"):
            app._spotify_search_and_play("la playlist inventada")
        play.assert_not_called()
        self.assertIn("No encontre", " ".join(spoken(app)))

    def test_busqueda_limitada_lo_dice(self):
        app = make_app()
        app.brain = SimpleNamespace(
            find_spotify_uri_detail=lambda q, owner="": (None, "rate_limit"))
        with patch("aura.app.threading.Thread", SyncThread), \
                patch.object(AuraApp, "_chat_message"):
            app._spotify_search_and_play("la playlist inventada")
        self.assertIn("limitado", " ".join(spoken(app)).lower())


class FavoriteFlowTests(unittest.TestCase):
    """Buscar X y guardarlo (o quitarlo) de TU biblioteca de Spotify."""

    def _app(self, connected=True, credentials=("cid", "csec")):
        app = make_app()
        app.secrets.get_integration_oauth_client.return_value = credentials
        app.secrets.get_integration_secret.return_value = (
            "token" if connected else None)
        return app

    def test_deduce_el_tipo_que_pide(self):
        app = self._app()
        cases = {
            "la playlist cumbia vieja": (["playlist"], "cumbia vieja"),
            "playlist cumbia": (["playlist"], "cumbia"),
            "la cancion gasolina": (["track"], "gasolina"),
            "el podcast joe rogan": (["show"], "joe rogan"),
            "el album elvis": (["album"], "elvis"),
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(app._spotify_kind_and_query(text), expected)

    def test_sin_tipo_busca_en_varios(self):
        app = self._app()
        kinds, query = app._spotify_kind_and_query("cumbia vieja")
        self.assertEqual(query, "cumbia vieja")
        self.assertIn("playlist", kinds)
        self.assertIn("track", kinds)

    def test_sin_conexion_explica_el_limite_de_spotify(self):
        """Sin Web API (cuenta Free), Aura lo explica y busca igualmente."""
        app = make_app()
        app.secrets.get_integration_secret.return_value = None
        app.brain = SimpleNamespace(
            find_spotify_uri_detail=lambda q, owner="": (None, "not_found"))
        with patch("aura.app.threading.Thread", SyncThread), \
                patch.object(AuraApp, "_chat_message"):
            app._spotify_save_flow("la playlist cumbia")
        text = " ".join(spoken(app)).lower()
        self.assertIn("premium", text)

    def test_guarda_el_primer_resultado(self):
        app = self._app()
        catalog = Mock()
        catalog.search.return_value = [
            {"id": "3XDS60A7USimwc1uRITZ7h", "name": "Cumbia Vieja",
             "owner": "Alguien", "uri": "spotify:playlist:3XDS60A7USimwc1uRITZ7h",
             "description": ""}]
        user = Mock()
        user.save_to_library.return_value = 1
        with patch.object(AuraApp, "_spotify_catalog", return_value=catalog), \
                patch("aura.app.spotify_api_mod.SpotifyUser",
                      return_value=user), \
                patch.object(AuraApp, "_chat_message"):
            app._spotify_save_flow("la playlist cumbia vieja")
        catalog.search.assert_called_once()
        self.assertEqual(catalog.search.call_args.args[0], "cumbia vieja")
        user.save_to_library.assert_called_once_with(
            ["spotify:playlist:3XDS60A7USimwc1uRITZ7h"])
        self.assertIn("biblioteca", " ".join(spoken(app)).lower())

    def test_varios_resultados_pregunta(self):
        app = self._app()
        catalog = Mock()
        catalog.search.return_value = [
            {"id": "a" * 22, "name": "Cumbia A", "owner": "X",
             "uri": "spotify:playlist:" + "a" * 22, "description": ""},
            {"id": "b" * 22, "name": "Cumbia B", "owner": "Y",
             "uri": "spotify:playlist:" + "b" * 22, "description": ""},
        ]
        with patch.object(AuraApp, "_spotify_catalog", return_value=catalog), \
                patch.object(AuraApp, "_chat_message"):
            app._spotify_save_flow("cumbia")
        self.assertEqual(len(app._pending_spotify), 2)
        self.assertEqual(app._pending_spotify_action, "save")
        self.assertIn("primera", " ".join(spoken(app)).lower())

    def test_la_primera_guarda(self):
        app = self._app()
        app._pending_spotify = [
            {"id": "a" * 22, "name": "Cumbia A", "owner": "X",
             "uri": "spotify:playlist:" + "a" * 22, "type": "playlist"}]
        app._pending_spotify_action = "save"
        user = Mock()
        user.save_to_library.return_value = 1
        with patch("aura.app.spotify_api_mod.SpotifyUser",
                  return_value=user), \
                patch.object(AuraApp, "_chat_message"):
            handled = app._spotify_pick_candidate("la primera")
        self.assertTrue(handled)
        user.save_to_library.assert_called_once()

    def test_quitar_de_favoritos(self):
        app = self._app()
        catalog = Mock()
        catalog.search.return_value = [
            {"id": "a" * 22, "name": "Cumbia A", "owner": "X",
             "uri": "spotify:playlist:" + "a" * 22, "description": ""}]
        user = Mock()
        user.remove_from_library.return_value = 1
        with patch.object(AuraApp, "_spotify_catalog", return_value=catalog), \
                patch("aura.app.spotify_api_mod.SpotifyUser",
                      return_value=user), \
                patch.object(AuraApp, "_chat_message"):
            app._spotify_save_flow("la playlist cumbia", remove=True)
        user.remove_from_library.assert_called_once()
        self.assertIn("qu", " ".join(spoken(app)).lower())

    def test_error_de_la_api_se_habla(self):
        app = self._app()
        catalog = Mock()
        catalog.search.return_value = [
            {"id": "a" * 22, "name": "Cumbia A", "owner": "X",
             "uri": "spotify:playlist:" + "a" * 22, "description": ""}]
        user = Mock()
        user.save_to_library.side_effect = spotify_api_mod.SpotifyError(
            "Spotify no me deja tocar tu biblioteca")
        with patch.object(AuraApp, "_spotify_catalog", return_value=catalog), \
                patch("aura.app.spotify_api_mod.SpotifyUser",
                      return_value=user), \
                patch.object(AuraApp, "_chat_message"):
            app._spotify_save_flow("la playlist cumbia")
        self.assertIn("no me deja", " ".join(spoken(app)).lower())


class NowPlayingTests(unittest.TestCase):
    def test_que_estoy_escuchando(self):
        app = make_app()
        with patch("aura.app.mediasess.snapshot",
                   return_value={"title": "Gotas De Lluvia",
                                 "artist": "Grupo Niche", "playing": True}), \
                patch.object(AuraApp, "_chat_message"):
            app._now_playing()
        text = " ".join(spoken(app))
        self.assertIn("Gotas De Lluvia", text)
        self.assertIn("Grupo Niche", text)

    def test_sin_sesion(self):
        app = make_app()
        with patch("aura.app.mediasess.snapshot", return_value=None), \
                patch.object(AuraApp, "_chat_message"):
            app._now_playing()
        self.assertIn("No detecto", " ".join(spoken(app)))


class MediaControlTests(unittest.TestCase):
    def test_pausa_no_hace_toggle_si_ya_estaba_pausada(self):
        app = make_app()
        with patch("aura.app.mediasess.snapshot",
                   return_value={"title": "X", "artist": "", "playing": False}), \
                patch("aura.app.mediasess.pause") as pause, \
                patch("aura.media.run_action", return_value=True) as keys, \
                patch.object(AuraApp, "_chat_message"):
            app._media("pause")
        pause.assert_not_called()
        keys.assert_called_once_with("pause")

    def test_pausa_usa_la_sesion_si_suena(self):
        app = make_app()
        with patch("aura.app.mediasess.snapshot",
                   return_value={"title": "X", "artist": "", "playing": True}), \
                patch("aura.app.mediasess.pause", return_value=True) as pause, \
                patch("aura.media.run_action", return_value=True) as keys, \
                patch.object(AuraApp, "_chat_message"):
            app._media("pause")
        pause.assert_called_once()
        keys.assert_not_called()


if __name__ == "__main__":
    unittest.main()
