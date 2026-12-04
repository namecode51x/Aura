from unittest.mock import Mock, patch

from aura.app import AuraApp
from aura.aliases import AliasStore
from aura.db import Database
from aura.skill_registry import SkillContext
from aura.skills import twitch_resolve
from aura.social_resolvers import Resolution


def test_offline_twitch_reports_status_without_opening_channel():
    app = Mock()
    app.secrets.get_twitch_app_client.return_value = ("id", "secret")
    app.secrets.get_kick_app_client.return_value = None
    context = SkillContext(data={"app": app})
    result = Resolution(
        "offline", "Ibai", "https://www.twitch.tv/ibai",
        "Ibai no está en vivo.", verified=True)

    with patch.object(twitch_resolve.social_resolvers.TwitchResolver,
                      "resolve", return_value=result):
        skill_result = twitch_resolve.execute({"name": "Ibai"}, context)

    assert skill_result.success
    assert "no está en vivo" in skill_result.summary
    app._open_verified_platform_url.assert_not_called()


def test_platform_opener_accepts_only_expected_https_hosts():
    app = AuraApp.__new__(AuraApp)
    app.db = Mock()

    with patch("aura.app.os.startfile") as startfile:
        AuraApp._open_verified_platform_url(
            app, "https://www.youtube.com/watch?v=abc123")
        startfile.assert_called_once_with(
            "https://www.youtube.com/watch?v=abc123")
        try:
            AuraApp._open_verified_platform_url(
                app, "https://example.com/not-youtube")
        except ValueError:
            pass
        else:
            raise AssertionError("non-platform URL unexpectedly accepted")
        assert startfile.call_count == 1
        AuraApp._open_verified_platform_url(
            app, "https://clips.twitch.tv/real-clip")
        assert startfile.call_count == 2


def test_secret_commands_are_masked_in_chat():
    assert AuraApp._mask_secret_command(
        "guarda la clave de youtube api-secret-value"
    ) == "guarda la clave de youtube ***"
    assert AuraApp._mask_secret_command(
        "guarda la clave de tavily tvly-test-key-123456"
    ) == "guarda la clave de tavily ***"
    assert AuraApp._mask_secret_command(
        "guarda las credenciales de Twitch twitch-id twitch-secret-value"
    ) == "guarda las credenciales de Twitch *** ***"


def test_social_skill_uses_saved_alias_before_resolving():
    import tempfile
    from pathlib import Path

    app = Mock()
    app.secrets.get_twitch_app_client.return_value = ("id", "secret")
    app.secrets.get_kick_app_client.return_value = None
    app._open_verified_platform_url = Mock()
    with tempfile.TemporaryDirectory() as tmp:
        db = Database(Path(tmp) / "aura.db")
        aliases = AliasStore(db)
        aliases.set("el pelado", "Ibai", "twitch")
        context = SkillContext(data={"app": app, "aliases": aliases})
        resolved = Resolution(
            "live", "Ibai", "https://www.twitch.tv/ibai",
            "Ibai está en vivo.", verified=True)

        with patch.object(twitch_resolve.social_resolvers.TwitchResolver,
                          "resolve", return_value=resolved) as resolve:
            result = twitch_resolve.execute({"name": "el pelado"}, context)

        resolve.assert_called_once_with("Ibai", "status")
        assert result.success
        db.close()


def test_twitch_status_request_never_opens_browser():
    app = Mock()
    app.secrets.get_twitch_app_client.return_value = ("id", "secret")
    app.secrets.get_kick_app_client.return_value = None
    context = SkillContext(data={"app": app})
    resolved = Resolution(
        "live", "Ibai", "https://www.twitch.tv/ibai",
        "Ibai está en vivo con 123 espectadores.", verified=True,
        platform_id="123")

    with patch.object(twitch_resolve.social_resolvers.TwitchResolver,
                      "resolve", return_value=resolved):
        result = twitch_resolve.execute(
            {"name": "Ibai", "action": "status"}, context)

    assert result.success
    assert "123 espectadores" in result.summary
    app._open_verified_platform_url.assert_not_called()
    app.watch_twitch.assert_not_called()


def test_auto_status_checks_twitch_and_kick_without_opening_browser():
    app = Mock()
    app.secrets.get_twitch_app_client.return_value = ("twitch-id", "secret")
    app.secrets.get_kick_app_client.return_value = ("kick-id", "secret")
    twitch = Resolution(
        "live", "Ibai", "https://www.twitch.tv/ibai",
        "Ibai está en vivo.", verified=True, platform_id="123")
    kick = Resolution(
        "offline", "ibai", "https://kick.com/ibai",
        "ibai no está en directo en Kick.", verified=True)

    with patch.object(twitch_resolve.social_resolvers.TwitchResolver,
                      "resolve", return_value=twitch), \
            patch.object(twitch_resolve.social_resolvers.KickResolver,
                         "resolve", return_value=kick):
        result = twitch_resolve.execute(
            {"name": "Ibai", "platform": "auto", "action": "status"},
            SkillContext(data={"app": app}))

    assert result.success and result.verified
    assert "Twitch: Ibai está en vivo." in result.summary
    assert "Kick: ibai no está en directo en Kick." in result.summary
    app._open_verified_platform_url.assert_not_called()
    app.watch_twitch.assert_not_called()


def test_twitch_watch_registers_verified_channel_without_opening_browser():
    app = Mock()
    app.secrets.get_twitch_app_client.return_value = ("id", "secret")
    app.secrets.get_kick_app_client.return_value = None
    context = SkillContext(data={"app": app})
    resolved = Resolution(
        "offline", "Ibai", "https://www.twitch.tv/ibai",
        "Ibai no está en vivo.", verified=True, platform_id="123")

    with patch.object(twitch_resolve.social_resolvers.TwitchResolver,
                      "resolve", return_value=resolved) as resolve:
        result = twitch_resolve.execute(
            {"name": "Ibai", "action": "watch"}, context)

    assert result.success
    assert "Te avisaré" in result.summary
    resolve.assert_called_once_with("Ibai", "status")
    app.watch_twitch.assert_called_once_with(
        "ibai", "Ibai", "123", currently_live=False)
    app._open_verified_platform_url.assert_not_called()


def test_twitch_status_not_found_does_not_open_search_in_browser():
    app = Mock()
    app.secrets.get_twitch_app_client.return_value = ("id", "secret")
    context = SkillContext(data={"app": app})
    result_not_found = Resolution(
        "not_found", "un canal inventado",
        "https://www.twitch.tv/search?term=un+canal+inventado",
        "No pude confirmar ese canal.", verified=False)

    with patch.object(twitch_resolve.social_resolvers.TwitchResolver,
                      "resolve", return_value=result_not_found):
        result = twitch_resolve.execute(
            {"name": "un canal inventado", "action": "status"}, context)

    assert not result.success
    app._open_verified_platform_url.assert_not_called()
    app.watch_twitch.assert_not_called()


def test_twitch_unwatch_does_not_need_credentials_or_browser():
    app = Mock()
    app.secrets.get_twitch_app_client.return_value = None
    app.unwatch_twitch.return_value = "Ibai"
    result = twitch_resolve.execute(
        {"name": "Ibai", "action": "unwatch"},
        SkillContext(data={"app": app}))
    assert result.success
    app.unwatch_twitch.assert_called_once_with("Ibai")
    app._open_verified_platform_url.assert_not_called()
