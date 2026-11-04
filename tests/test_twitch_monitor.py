from aura.twitch_monitor import TwitchMonitor


def test_monitor_notifies_only_when_channel_transitions_to_live():
    states = iter([True, True, False, True])
    notifications = []
    saved = []
    monitor = TwitchMonitor(
        lambda _channel: next(states),
        notifications.append,
        saved.append,
    )
    monitor.watch("ibai", "Ibai", "123", is_live=False)

    monitor.check_once()
    monitor.check_once()
    monitor.check_once()
    monitor.check_once()

    assert notifications == ["Ibai", "Ibai"]
    assert saved[-1][0]["is_live"] is True
    monitor.stop()


def test_restored_live_channel_does_not_emit_duplicate_notification():
    notifications = []
    monitor = TwitchMonitor(
        lambda _channel: True,
        notifications.append,
        lambda _items: None,
        watches=[{
            "login": "ibai",
            "title": "Ibai",
            "user_id": "123",
            "is_live": True,
        }],
    )

    monitor.check_once()

    assert notifications == []
    monitor.stop()


def test_monitor_preserves_previous_state_if_twitch_check_fails():
    saved = []
    errors = []
    monitor = TwitchMonitor(
        lambda _channel: (_ for _ in ()).throw(RuntimeError("offline")),
        lambda _title: None,
        saved.append,
        on_error=lambda channel, error: errors.append(
            (channel.title, str(error))),
    )
    monitor.watch("ibai", "Ibai", "123", is_live=False)
    saves_before_check = len(saved)

    monitor.check_once()

    assert len(saved) == saves_before_check
    assert monitor.list_watches()[0].is_live is False
    assert errors == [("Ibai", "offline")]
    monitor.check_once()
    assert errors == [("Ibai", "offline")]
    monitor.stop()


def test_unwatch_removes_only_the_requested_verified_channel():
    saved = []
    monitor = TwitchMonitor(
        lambda _channel: False,
        lambda _title: None,
        saved.append,
    )
    monitor.watch("ibai", "Ibai", "123", is_live=False)
    monitor.watch("xokas", "TheGrefg", "456", is_live=False)

    assert monitor.unwatch("@IBAI") == "Ibai"
    assert [channel.login for channel in monitor.list_watches()] == ["xokas"]
    assert [item["login"] for item in saved[-1]] == ["xokas"]
    monitor.stop()
