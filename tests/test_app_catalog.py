import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from aura.app_catalog import (
    InstalledApp, InstalledAppCatalog, _MIN_CONFIDENT_MATCH,
)
from aura.windows_broker import BrokerError, LaunchTarget, WindowsControlBroker


class InstalledAppCatalogTests(unittest.TestCase):
    def test_match_handles_typos_and_spanish_aliases(self):
        catalog = InstalledAppCatalog(startfile=Mock())
        with patch.object(catalog, "discover", return_value=[
                InstalledApp("Roblox Studio", "Roblox Studio.lnk", "shortcut"),
                InstalledApp("Discord", "Discord.lnk", "shortcut")]):
            matches = catalog.match("roblox estudio")
        self.assertEqual(matches[0][0].name, "Roblox Studio")
        self.assertGreaterEqual(matches[0][1], 0.8)

    def test_close_matches_are_ranked_for_ambiguity(self):
        catalog = InstalledAppCatalog(startfile=Mock())
        with patch.object(catalog, "discover", return_value=[
                InstalledApp("Discord", "Discord.lnk", "shortcut"),
                InstalledApp("Discord PTB", "Discord PTB.lnk", "shortcut")]):
            matches = catalog.match("discord")
        self.assertEqual(matches[0][0].name, "Discord")
        self.assertLessEqual(matches[0][1] - matches[1][1], 0.15)

    def test_temu_is_not_a_confident_match_for_steam(self):
        catalog = InstalledAppCatalog(startfile=Mock())
        with patch.object(catalog, "discover", return_value=[
                InstalledApp("Steam", "steam://rungameid/1", "steam")]):
            matches = catalog.match("temu")
        self.assertTrue(matches)
        self.assertEqual(matches[0][0].name, "Steam")
        self.assertLess(matches[0][1], _MIN_CONFIDENT_MATCH)

    def test_store_launch_uses_fixed_explorer_uri_without_shell(self):
        runner = Mock(return_value=SimpleNamespace(returncode=0))
        catalog = InstalledAppCatalog(runner=runner, startfile=Mock())
        catalog.launch(InstalledApp(
            "Calculator", "Microsoft.WindowsCalculator_8wekyb3d8bbwe!App",
            "store"))
        args, kwargs = runner.call_args
        self.assertEqual(args[0], [
            "explorer.exe",
            "shell:AppsFolder\\Microsoft.WindowsCalculator_8wekyb3d8bbwe!App",
        ])
        self.assertFalse(kwargs["shell"])

    def test_broker_rejects_arbitrary_executable_and_external_uri(self):
        broker = WindowsControlBroker(startfile=Mock())
        for target in (
                LaunchTarget("Bad", "C:\\temp\\evil.exe", "shortcut"),
                LaunchTarget("Bad", "https://example.com", "steam"),
                LaunchTarget("Bad", "bad!id!extra", "store")):
            with self.subTest(target=target), self.assertRaises(BrokerError):
                broker.launch(target)


if __name__ == "__main__":
    unittest.main()
