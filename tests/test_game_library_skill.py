import unittest
from pathlib import Path
from unittest.mock import patch

from aura.skills import game_library
from aura.skill_registry import SkillContext


class GameLibrarySkillTests(unittest.TestCase):
    def test_steam_manifest_parsing_extracts_name_and_playtime(self):
        text = '''
        "appid"    "730"
        "name"    "Counter-Strike 2"
        "playtime_forever"    "1260"
        '''
        path = Path("dummy.acf")
        with patch.object(Path, "read_text", return_value=text):
            parsed = game_library._parse_steam_game_manifest(path)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["name"], "Counter-Strike 2")
        self.assertEqual(parsed["id"], "730")
        self.assertEqual(parsed["playtime_hours"], 21.0)

    def test_epic_manifest_parsing_extracts_game_name(self):
        raw = '{"AppName":"Fortnite","AppID":"Ninja","InstallLocation":"C:/Games/Fortnite"}'
        with patch.object(Path, "read_text", return_value=raw):
            with patch.object(game_library, "_epic_manifest_dir", return_value=Path("C:/fake")):
                with patch.object(Path, "glob", return_value=[Path("manifest.item")]):
                    items = game_library._epic_games()
        self.assertEqual(items[0]["name"], "Fortnite")
        self.assertEqual(items[0]["platform"], "epic")

    def test_search_finds_game_in_steam(self):
        with patch.object(game_library, "_games_for", return_value=[{
            "platform": "steam",
            "name": "Portal 2",
            "launch": "steam://rungameid/620",
            "playtime_hours": 12.5,
        }]):
            result = game_library.execute({"action": "search", "query": "portal"}, SkillContext())
        self.assertTrue(result.success)
        self.assertIn("Portal 2", result.summary)

    def test_open_uses_native_launcher_uri(self):
        with patch.object(game_library, "_games_for", return_value=[{
            "platform": "steam",
            "name": "Portal 2",
            "launch": "steam://rungameid/620",
            "playtime_hours": 12.5,
        }]), patch("os.startfile") as startfile:
            result = game_library.execute({"action": "open", "query": "portal"}, SkillContext())
        self.assertTrue(result.success)
        startfile.assert_called_once_with("steam://rungameid/620")


if __name__ == "__main__":
    unittest.main()
