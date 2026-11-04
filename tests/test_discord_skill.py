import unittest
from unittest.mock import patch

from aura.skill_registry import SkillContext
from aura.skills import discord_bot


class DiscordBotSkillTests(unittest.TestCase):
    def test_token_is_loaded_from_credential_manager(self):
        with patch("aura.skills.discord_bot.SecretStore") as store_cls:
            store = store_cls.return_value
            store.get_key.return_value = "bot-token"
            token = discord_bot._token()
        self.assertEqual(token, "bot-token")

    def test_list_channels_uses_discord_guild_api(self):
        with patch("aura.skills.discord_bot.SecretStore") as store_cls, patch("aura.skills.discord_bot.requests.request") as request:
            store_cls.return_value.get_key.return_value = "bot-token"
            request.return_value.status_code = 200
            request.return_value.content = b'[{"id":"123","name":"general","type":0},{"id":"456","name":"voice","type":2}]'
            request.return_value.json.return_value = [{"id": "123", "name": "general", "type": 0}, {"id": "456", "name": "voice", "type": 2}]
            result = discord_bot.execute({"action": "list_channels", "server_id": "guild-1"}, SkillContext())
        self.assertTrue(result.success)
        self.assertIn("general", result.summary)

    def test_send_message_posts_to_channel(self):
        with patch("aura.skills.discord_bot.SecretStore") as store_cls, patch("aura.skills.discord_bot.requests.request") as request:
            store_cls.return_value.get_key.return_value = "bot-token"
            request.return_value.status_code = 200
            request.return_value.content = b'{"id":"msg-1","channel_id":"chan-1"}'
            request.return_value.json.return_value = {"id": "msg-1", "channel_id": "chan-1"}
            result = discord_bot.execute({"action": "send_message", "channel_id": "chan-1", "message": "hola"}, SkillContext())
        self.assertTrue(result.success)
        self.assertIn("Mensaje enviado", result.summary)


if __name__ == "__main__":
    unittest.main()
