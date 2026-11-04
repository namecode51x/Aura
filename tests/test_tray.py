from aura.tray import Tray


class FakeIcon:
    title = ""


def test_tray_title_shows_local_listening_and_do_not_disturb():
    tray = Tray(None)
    tray._icon = FakeIcon()
    tray.set_voice_listening(True)
    assert "Escuchando «Aura» (local)" in tray._icon.title
    tray.set_dnd_indicator(True)
    assert "No molestar" in tray._icon.title
    tray.set_voice_listening(False)
    assert "Escuchando" not in tray._icon.title
    assert "No molestar" in tray._icon.title
