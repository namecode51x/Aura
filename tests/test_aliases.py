import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from aura import aliases
from aura.app import AuraApp
from aura.db import Database


class AliasCommandTests(unittest.TestCase):
    def test_explicit_alias_commands_parse_with_wake_word_and_quotes(self):
        command = aliases.parse_command(
            'Aura, cuando diga "el pelado" me refiero a "Ibai Llanos"')
        self.assertEqual(
            command,
            aliases.AliasCommand("set", "el pelado", "Ibai Llanos"))

    def test_favorite_streamer_is_a_twitch_scoped_alias(self):
        command = aliases.parse_command(
            "guarda a Ibai Llanos como mi streamer favorito")
        self.assertEqual(command.alias, "streamer favorito")
        self.assertEqual(command.target, "Ibai Llanos")
        self.assertEqual(command.service, "twitch")

    def test_favorite_creator_scopes_are_recognized(self):
        for phrase, target_service in (
                ("guarda a MKBHD como mi youtuber favorito", "youtube"),
                ("guarda a Juan como mi creador de TikTok favorito", "tiktok")):
            command = aliases.parse_command(phrase)
            self.assertEqual(command.target, phrase.split("guarda a ", 1)[1]
                             .split(" como ", 1)[0])
            self.assertEqual(command.service, target_service)

    def test_alias_list_and_service_scoped_delete(self):
        self.assertEqual(aliases.parse_command("Aura, mis alias").action, "list")
        command = aliases.parse_command("borra el alias de Twitch streamer favorito")
        self.assertEqual(command.action, "delete")
        self.assertEqual(command.alias, "streamer favorito")
        self.assertEqual(command.service, "twitch")
        kick_command = aliases.parse_command(
            "borra el alias de Kick streamer favorito")
        self.assertEqual(kick_command.service, "kick")

    def test_non_explicit_statements_are_not_saved_as_aliases(self):
        self.assertIsNone(aliases.parse_command(
            "el pelado es Ibai"))
        self.assertIsNone(aliases.parse_command(
            "busca streamer favorito"))


class AliasStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "aura.db"
        self.db = Database(self.path)
        self.store = aliases.AliasStore(self.db)

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def test_aliases_persist_and_service_specific_mapping_wins(self):
        self.assertTrue(self.store.set("El Pelado", "Ibai", "any"))
        self.assertTrue(self.store.set("el pelado", "Ibai Llanos", "twitch"))
        self.assertTrue(self.store.set("el pelado", "ibai", "kick"))
        self.assertEqual(self.store.resolve("EL PELADO", "twitch"), "Ibai Llanos")
        self.assertEqual(self.store.resolve("EL PELADO", "kick"), "ibai")
        self.assertEqual(self.store.resolve("el pelado", "youtube"), "Ibai")
        self.assertIsNone(self.store.resolve("pelado", "twitch"))

        self.db.close()
        self.db = Database(self.path)
        self.store = aliases.AliasStore(self.db)
        self.assertEqual(self.store.resolve("el pelado", "twitch"),
                         "Ibai Llanos")

    def test_alias_update_list_and_delete(self):
        self.store.set("streamer favorito", "Ibai", "twitch")
        self.assertTrue(self.store.set(
            "streamer favorito", "Auronplay", "twitch"))
        self.assertEqual(self.store.resolve("streamer favorito", "twitch"),
                         "Auronplay")
        self.assertEqual(self.store.list(), [{
            "alias": "streamer favorito", "target": "Auronplay",
            "service": "twitch",
        }])
        self.assertTrue(self.store.delete("streamer favorito", "twitch"))
        self.assertFalse(self.store.delete("streamer favorito", "twitch"))

    def test_alias_text_is_bounded_and_service_is_validated(self):
        for alias, target, service in (
                ("", "Ibai", "twitch"),
                ("pelado", "", "twitch"),
                ("p" * 81, "Ibai", "twitch"),
                ("Ibai", "ibai", "twitch"),
                ("pelado", "Ibai", "powershell")):
            with self.subTest(alias=alias, service=service):
                with self.assertRaises(ValueError):
                    self.store.set(alias, target, service)

    def test_app_alias_handler_updates_and_lists_only_user_aliases(self):
        app = AuraApp.__new__(AuraApp)
        app.aliases = self.store
        app._chat_message = Mock()
        app._audit = Mock()

        app._handle_alias_command(
            aliases.AliasCommand("set", "el pelado", "Ibai", "twitch"))
        app._handle_alias_command(aliases.AliasCommand("list"))

        self.assertEqual(self.store.resolve("el pelado", "twitch"), "Ibai")
        self.assertIn("Tus alias", app._chat_message.call_args.args[1])
