"""Tests de la biblioteca de playlists: validacion de links/URIs, semilla
sin duplicar, alias difusos (acentos, typos, empates, sin coincidencia)."""

import os
import tempfile
import unittest

from aura import spotify_library
from aura.spotify_library import SpotifyLibrary


class ParseIdTests(unittest.TestCase):
    def test_link_con_tracking_solo_guarda_el_id(self):
        link = ("https://open.spotify.com/playlist/"
                "3XDS60A7USimwc1uRITZ7h?si=abc123&nd=1")
        self.assertEqual(
            spotify_library.parse_spotify_id(link), "3XDS60A7USimwc1uRITZ7h")

    def test_link_con_idioma(self):
        link = ("https://open.spotify.com/intl-es/playlist/"
                "3XDS60A7USimwc1uRITZ7h")
        self.assertEqual(
            spotify_library.parse_spotify_id(link), "3XDS60A7USimwc1uRITZ7h")

    def test_uri_directa(self):
        self.assertEqual(
            spotify_library.parse_spotify_id(
                "spotify:playlist:3XDS60A7USimwc1uRITZ7h"),
            "3XDS60A7USimwc1uRITZ7h")

    def test_id_pelado(self):
        self.assertEqual(
            spotify_library.parse_spotify_id("3XDS60A7USimwc1uRITZ7h"),
            "3XDS60A7USimwc1uRITZ7h")

    def test_rechaza_lo_que_no_es_un_id(self):
        for bad in ("https://open.spotify.com/playlist/corto",
                    "https://spotify.com/album/3XDS60A7USimwc1uRITZ7h!",
                    "spotify:playlist:no_valido",
                    "https://open.spotify.com/playlist/"
                    "3XDS60A7USimwc1uRITZ7hEXTRA",
                    "texto cualquiera", ""):
            self.assertIsNone(spotify_library.parse_spotify_id(bad), bad)

    def test_no_acepta_id_con_simbolos(self):
        self.assertFalse(spotify_library.is_valid_id("3XDS60A7USimwc1uRITZ7h!"))
        self.assertFalse(spotify_library.is_valid_id("3XDS60A7USimwc1uRITZ7"))
        self.assertTrue(spotify_library.is_valid_id("3XDS60A7USimwc1uRITZ7h"))


class LibraryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.tmp.close()
        self.library = SpotifyLibrary(db_path=self.tmp.name)

    def tearDown(self):
        self.library.close()
        try:
            os.unlink(self.tmp.name)
        except OSError:
            pass

    def test_semilla_no_duplica(self):
        first = self.library.seed()
        self.assertEqual(len(first["added"]), 3)
        second = self.library.seed()
        self.assertEqual(second["added"], [])
        self.assertEqual(len(second["updated"]), 3)
        playlists = self.library.playlists()
        self.assertEqual(len(playlists), 3)

    def test_semilla_guarda_los_alias(self):
        self.library.seed()
        aliases = {a for p in self.library.playlists() for a in p["aliases"]}
        for alias in ("drill", "drill city", "coding session", "coding",
                      "programar", "lofi", "lofi relax", "relax"):
            self.assertIn(alias, aliases)

    def test_actualizar_no_crea_duplicados(self):
        self.library.add("gym", "3XDS60A7USimwc1uRITZ7h", "Gimnasio")
        self.library.add("gym", "3XDS60A7USimwc1uRITZ7h", "Gimnasio")
        self.assertEqual(len(self.library.playlists()), 1)

    def test_guarda_solo_el_id(self):
        self.library.add("gym", "4yC29PxYSEWS7LNtJzCLne", "Drill City")
        rows = self.library.entries()
        for row in rows:
            self.assertNotIn("?", row["spotify_id"])
            self.assertNotIn("si=", row["spotify_id"])
            self.assertEqual(len(row["spotify_id"]), 22)

    def test_rechaza_id_invalido(self):
        with self.assertRaises(ValueError):
            self.library.add("gym", "corto", "X")

    def test_renombrar(self):
        self.library.seed()
        self.assertTrue(self.library.rename("coding", "programando"))
        aliases = {a for p in self.library.playlists() for a in p["aliases"]}
        self.assertIn("programando", aliases)
        self.assertNotIn("coding", aliases)

    def test_borrar_pide_todos_los_alias(self):
        self.library.seed()
        self.assertTrue(self.library.delete("coding"))
        aliases = {a for p in self.library.playlists() for a in p["aliases"]}
        self.assertNotIn("coding session", aliases)
        self.assertNotIn("programar", aliases)
        self.assertIn("drill", aliases)

    def test_borrar_inexistente(self):
        self.assertFalse(self.library.delete("no-existe"))

    def test_marca_ultima_vez(self):
        self.library.seed()
        self.library.mark_played("3XDS60A7USimwc1uRITZ7h")
        playlists = {p["spotify_id"]: p
                     for p in self.library.playlists()}
        self.assertIsNotNone(
            playlists["3XDS60A7USimwc1uRITZ7h"]["last_played"])

    def test_se_puede_usar_desde_varios_hilos(self):
        """AURA trabaja en hilos: la conexion SQLite es por hilo."""
        import threading
        errors = []

        def worker():
            try:
                self.library.seed()
                self.library.match("coding")
                self.library.add("hilo", "4yC29PxYSEWS7LNtJzCLne", "X")
            except Exception as exc:            # pragma: no cover
                errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        self.assertEqual(errors, [])


class MatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.tmp.close()
        self.library = SpotifyLibrary(db_path=self.tmp.name)
        self.library.seed()

    def tearDown(self):
        self.library.close()
        try:
            os.unlink(self.tmp.name)
        except OSError:
            pass

    def test_pon_drill_city(self):
        matches = self.library.match("Drill City")
        self.assertTrue(matches)
        self.assertEqual(matches[0]["spotify_id"], "4yC29PxYSEWS7LNtJzCLne")
        self.assertGreaterEqual(matches[0]["score"], 0.8)

    def test_pon_mi_playlist_de_coding(self):
        matches = self.library.match("mi playlist de coding")
        self.assertTrue(matches)
        self.assertEqual(matches[0]["spotify_id"], "3XDS60A7USimwc1uRITZ7h")

    def test_reproduce_lofi_relax(self):
        matches = self.library.match("reproduce lofi relax")
        self.assertEqual(matches[0]["spotify_id"], "2NTny8jD3vJcjS7HtYOk9s")

    def test_sin_acentos_ni_mayusculas(self):
        matches = self.library.match("programar")
        self.assertEqual(matches[0]["spotify_id"], "3XDS60A7USimwc1uRITZ7h")
        matches = self.library.match("DRILL")
        self.assertEqual(matches[0]["spotify_id"], "4yC29PxYSEWS7LNtJzCLne")

    def test_typo_leve(self):
        matches = self.library.match("codign")
        self.assertTrue(matches)
        self.assertEqual(matches[0]["spotify_id"], "3XDS60A7USimwc1uRITZ7h")

    def test_sin_coincidencia(self):
        self.assertEqual(self.library.match("reggaeton de 1997"), [])

    def test_empate_devuelve_varios(self):
        self.library.add("drill latino", "2NTny8jD3vJcjS7HtYOk9s", "Drill")
        matches = self.library.match("drill")
        self.assertGreaterEqual(len(matches), 2)

    def test_texto_vacio(self):
        self.assertEqual(self.library.match(""), [])


if __name__ == "__main__":
    unittest.main()
