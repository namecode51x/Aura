import unittest
from types import SimpleNamespace

from aura import workmode


class FakeRunner:
    """Registra las llamadas y devuelve el returncode programado por imagen."""

    def __init__(self, codes=None, stdout=""):
        self.codes = codes or {}
        self.stdout = stdout
        self.calls = []

    def __call__(self, command, **kwargs):
        self.calls.append(list(command))
        image = (command[0] if command and command[0] == "tasklist"
                 else command[2] if len(command) > 2 else "")
        return SimpleNamespace(
            returncode=self.codes.get(image, 0),
            stdout=self.stdout,
            stderr="")


class NormalizeTests(unittest.TestCase):
    def test_normalize_exe(self):
        self.assertEqual(workmode.normalize_exe("Discord"), "discord.exe")
        self.assertEqual(workmode.normalize_exe("Code.EXE"), "code.exe")
        self.assertEqual(
            workmode.normalize_exe(r"C:\Program Files\x\Brave.exe"),
            "brave.exe")
        self.assertEqual(workmode.normalize_exe("   "), "")


class BuildPlanTests(unittest.TestCase):
    def test_work_opens_environment_and_closes_distractions(self):
        plan = workmode.build_plan(None, "work")
        assert plan is not None
        self.assertEqual(plan.open_apps, ["vscode"])
        self.assertIn("discord.exe", plan.close)
        self.assertIn("spotify.exe", plan.close)
        self.assertIn("chrome.exe", plan.close)     # navegadores distraen
        self.assertNotIn("code.exe", plan.close)    # el editor se queda

    def test_work_respects_keep_open(self):
        config = {"close_on_work": ["code.exe"], "keep_open": ["Code.exe"]}
        plan = workmode.build_plan(config, "work")
        assert plan is not None
        self.assertNotIn("code.exe", plan.close)

    def test_wrap_up_closes_work_environment(self):
        plan = workmode.build_plan(None, "wrap_up")
        assert plan is not None
        self.assertIn("code.exe", plan.close)
        self.assertEqual(plan.open_apps, [])

    def test_wrap_up_explicit_list_wins_over_keep_open(self):
        config = {"keep_open": ["code.exe"], "close_on_wrap_up": ["code.exe"]}
        plan = workmode.build_plan(config, "wrap_up")
        assert plan is not None
        self.assertIn("code.exe", plan.close)

    def test_browsers_flag_can_be_disabled(self):
        plan = workmode.build_plan({"close_browsers_on_work": False}, "work")
        assert plan is not None
        self.assertNotIn("chrome.exe", plan.close)
        self.assertIn("discord.exe", plan.close)

    def test_disabled_returns_none(self):
        self.assertIsNone(workmode.build_plan({"enabled": False}, "work"))

    def test_hard_protected_never_closes(self):
        config = {"close_on_work": [
            "explorer.exe", "svchost.exe", "python.exe", "Discord.exe"]}
        plan = workmode.build_plan(config, "work")
        assert plan is not None
        self.assertNotIn("svchost.exe", plan.close)
        self.assertNotIn("explorer.exe", plan.close)
        self.assertNotIn("python.exe", plan.close)   # Aura corre en python
        self.assertIn("discord.exe", plan.close)

    def test_unknown_mode_is_rejected(self):
        with self.assertRaises(ValueError):
            workmode.build_plan(None, "fiesta")


class TasklistTests(unittest.TestCase):
    def test_parse_csv(self):
        output = ('"Discord.exe","1234","Console","1","120.000 KB"\n'
                  '"chrome.exe","9","Console","1","1.000 KB"\n')
        self.assertEqual(workmode.parse_tasklist(output),
                         {"discord.exe", "chrome.exe"})

    def test_parse_ignores_info_lines(self):
        output = ("INFO: No tasks are running which match the specified "
                  "criteria.\n")
        self.assertEqual(workmode.parse_tasklist(output), set())

    def test_running_processes_reports_failure_honestly(self):
        runner = FakeRunner(codes={"tasklist": 1})
        self.assertIsNone(workmode.running_processes(runner=runner))


class CloseProcessesTests(unittest.TestCase):
    def test_close_is_soft_and_reports_truthfully(self):
        runner = FakeRunner(codes={"discord.exe": 0, "steam.exe": 128,
                                   "spotify.exe": 1})
        report = workmode.close_processes(
            ["Discord.exe", "Steam.exe", "Spotify.exe"], runner=runner,
            protected=set())
        self.assertEqual(report.closed, ["discord.exe"])
        self.assertEqual(report.not_running, ["steam.exe"])
        self.assertEqual(report.failed, ["spotify.exe"])
        for call in runner.calls:
            self.assertNotIn("/F", call)            # nunca cierre forzado
            self.assertEqual(call[:2], ["taskkill", "/IM"])

    def test_protected_names_are_not_touched(self):
        runner = FakeRunner()
        report = workmode.close_processes(
            ["explorer.exe", "discord.exe"], runner=runner)
        self.assertIn("explorer.exe", report.protected)
        self.assertEqual([call[2] for call in runner.calls], ["discord.exe"])

    def test_running_set_avoids_spawning_taskkill_for_closed_apps(self):
        runner = FakeRunner()
        report = workmode.close_processes(
            ["discord.exe", "steam.exe"], runner=runner, protected=set(),
            running={"discord.exe"})
        self.assertEqual(report.not_running, ["steam.exe"])
        self.assertEqual([call[2] for call in runner.calls], ["discord.exe"])

    def test_runner_errors_become_failures_not_crashes(self):
        def broken(command, **kwargs):
            raise OSError("taskkill no existe")

        report = workmode.close_processes(
            ["discord.exe"], runner=broken, protected=set())
        self.assertEqual(report.failed, ["discord.exe"])

    def test_duplicates_are_closed_once(self):
        runner = FakeRunner()
        workmode.close_processes(
            ["Discord.exe", "discord", "DISCORD.EXE"], runner=runner,
            protected=set())
        self.assertEqual(len(runner.calls), 1)


if __name__ == "__main__":
    unittest.main()
