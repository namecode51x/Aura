from aura.tray import Tray


class FakeIcon:
    title = ""

    def __init__(self):
        self.notifications = []

    def notify(self, text, title):
        self.notifications.append((text, title))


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


def test_tray_notify_reports_when_the_notification_was_delivered():
    tray = Tray(None)
    tray._icon = FakeIcon()

    assert tray.notify("La tarea terminó.")
    assert tray._icon.notifications == [("La tarea terminó.", "AURA Desktop")]


def test_tray_notify_reports_missing_icon_without_claiming_delivery():
    tray = Tray(None)

    assert not tray.notify("La tarea terminó.")
