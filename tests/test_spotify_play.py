"""Tests del motor de reproduccion: orden de pasos, verificacion y la
regla de no pausar lo que ya esta sonando."""

import unittest
from unittest.mock import patch

from aura import spotify_play
from aura.spotify_play import play_playlist


class ScriptMedia:
    """Doble simple: devuelve los estados en orden (None al agotarse)."""

    def __init__(self, states=()):
        self._states = list(states)
        self.calls = 0
        self.played = 0
        self.paused = 0

    def snapshot(self):
        self.calls += 1
        return self._states.pop(0) if self._states else None

    def play(self):
        self.played += 1
        return True

    def pause(self):
        self.paused += 1
        return True


class FakeMedia:
    """Doble con dos fases: antes del Play y despues del Play."""

    def __init__(self, before=(), after=()):
        self._before = list(before)
        self._after = list(after)
        self.calls = 0
        self.played = 0
        self.paused = 0

    def snapshot(self):
        self.calls += 1
        if self.played == 0:
            return self._before.pop(0) if self._before else None
        return self._after.pop(0) if self._after else None

    def play(self):
        self.played += 1
        return True

    def pause(self):
        self.paused += 1
        return True


class UriVariantTests(unittest.TestCase):
    def test_variantes(self):
        self.assertEqual(
            spotify_play.playlist_uri("3XDS60A7USimwc1uRITZ7h"),
            "spotify:playlist:3XDS60A7USimwc1uRITZ7h")
        self.assertEqual(
            spotify_play.playlist_uri("3XDS60A7USimwc1uRITZ7h", "play"),
            "spotify:playlist:3XDS60A7USimwc1uRITZ7h:play")
        self.assertEqual(
            spotify_play.playlist_uri("3XDS60A7USimwc1uRITZ7h", "user"),
            "spotify:user:NAME:playlist:3XDS60A7USimwc1uRITZ7h")


class VerificationTests(unittest.TestCase):
    def setUp(self):
        patcher = patch.object(spotify_play, "VERIFY_TIMEOUT", 0.05)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_exito_cuando_cambia_la_pista(self):
        media = ScriptMedia([
            {"title": "pumpkin spice", "artist": "lofi coding", "playing": True},
        ])
        with patch("time.sleep"):
            result = spotify_play.wait_for_change(
                media, {"title": "Vieja", "artist": "X", "playing": True})
        self.assertTrue(result.ok)
        self.assertTrue(result.changed)
        self.assertEqual(result.status["title"], "pumpkin spice")

    def test_falla_si_sigue_la_misma_pista(self):
        media = ScriptMedia([
            {"title": "Vieja", "artist": "X", "playing": True},
        ])
        with patch("time.sleep"):
            result = spotify_play.wait_for_change(
                media, {"title": "Vieja", "artist": "X", "playing": True})
        self.assertFalse(result.ok)
        self.assertEqual(result.step, "same-track")

    def test_falla_si_no_suena_nada(self):
        media = ScriptMedia()
        with patch("time.sleep"):
            result = spotify_play.wait_for_change(media, None)
        self.assertFalse(result.ok)
        self.assertEqual(result.step, "timeout")

    def test_exito_si_antes_no_sonaba(self):
        media = ScriptMedia([
            {"title": "Nueva", "artist": "Y", "playing": True},
        ])
        with patch("time.sleep"):
            result = spotify_play.wait_for_change(media, None)
        self.assertTrue(result.ok)


class PlayPlaylistOrderTests(unittest.TestCase):
    def setUp(self):
        patcher = patch.multiple(
            "aura.spotify_play",
            URI_VERIFY_TIMEOUT=0.05, VERIFY_TIMEOUT=0.05, OPEN_WAIT=0.0)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_primero_abre_la_uri(self):
        # antes: "Vieja" sonando; tras abrir la URI: "Nueva" (cambio real)
        media = ScriptMedia([
            {"title": "Vieja", "artist": "X", "playing": True},
            {"title": "Nueva", "artist": "Y", "playing": True},
        ])
        with patch.object(spotify_play, "open_playlist",
                          return_value=True) as opener, \
                patch("time.sleep"):
            result = play_playlist("3XDS60A7USimwc1uRITZ7h", "Coding Sesion",
                                   mediasess=media)
        opener.assert_called_once()
        self.assertTrue(result.ok)
        self.assertEqual(result.status["title"], "Nueva")

    def test_sin_ui_automation_no_toca_la_interfaz(self):
        media = FakeMedia()
        with patch.object(spotify_play, "open_playlist",
                          return_value=True), \
                patch("aura.spotify_uia.click_play_button") as uia, \
                patch("time.sleep"):
            result = play_playlist("3XDS60A7USimwc1uRITZ7h", "Coding Sesion",
                                   mediasess=media, ui_automation=False)
        uia.assert_not_called()
        self.assertFalse(result.ok)
        self.assertEqual(result.step, "timeout")

    def test_con_ui_automation_pulsa_el_boton(self):
        media = FakeMedia(
            before=[{"title": "Vieja", "artist": "X", "playing": True}],
            after=[{"title": "Nueva", "artist": "Y", "playing": True}])

        def _click(name):
            media.played = 1          # el boton arranca la reproduccion
            return True

        with patch.object(spotify_play, "open_playlist",
                          return_value=True), \
                patch("aura.spotify_uia.click_play_button",
                      side_effect=_click) as uia, \
                patch("time.sleep"):
            result = play_playlist("3XDS60A7USimwc1uRITZ7h", "Coding Sesion",
                                   mediasess=media, ui_automation=True)
        uia.assert_called_once_with("Coding Sesion")
        self.assertTrue(result.ok)
        self.assertEqual(result.step, "uia")

    def test_si_el_boton_no_existe_lo_reporta(self):
        media = FakeMedia()
        with patch.object(spotify_play, "open_playlist",
                          return_value=True), \
                patch("aura.spotify_uia.click_play_button",
                      return_value=False), \
                patch("time.sleep"):
            result = play_playlist("3XDS60A7USimwc1uRITZ7h", "Coding Sesion",
                                   mediasess=media, ui_automation=True)
        self.assertFalse(result.ok)
        self.assertEqual(result.step, "uia")
        self.assertIn("boton", result.message)

    def test_no_pausa_nunca_lo_que_suena(self):
        """Con algo sonando, AURA no manda Pause: cambia la playlist."""
        media = FakeMedia(
            before=[{"title": "Vieja", "artist": "X", "playing": True}],
            after=[{"title": "Nueva", "artist": "Y", "playing": True}])
        with patch.object(spotify_play, "open_playlist",
                          return_value=True), \
                patch("time.sleep"):
            play_playlist("3XDS60A7USimwc1uRITZ7h", "Coding Sesion",
                          mediasess=media)
        self.assertEqual(media.paused, 0)

    def test_sin_contexto_usa_el_play_de_la_sesion(self):
        media = FakeMedia(
            after=[{"title": "Nueva", "artist": "Y", "playing": True}])
        with patch.object(spotify_play, "open_playlist",
                          return_value=True), \
                patch("time.sleep"):
            result = play_playlist("3XDS60A7USimwc1uRITZ7h", "Coding Sesion",
                                   mediasess=media)
        self.assertEqual(media.played, 1)
        self.assertTrue(result.ok)

    def test_si_no_se_puede_abrir_la_uri(self):
        media = FakeMedia()
        with patch.object(spotify_play, "open_playlist",
                          return_value=False), patch("time.sleep"):
            result = play_playlist("3XDS60A7USimwc1uRITZ7h", "X",
                                   mediasess=media)
        self.assertFalse(result.ok)
        self.assertEqual(result.step, "uri")


if __name__ == "__main__":
    unittest.main()
