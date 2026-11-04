import subprocess
import unittest
from unittest.mock import patch

from aura.skill_registry import SkillContext
from aura.skills import install_software


class InstallSoftwareSkillTests(unittest.TestCase):
    def test_parse_search_rows_handles_tabular_output(self):
        output = """Name     Id                          Version   Source
GitHub CLI  GitHub.cli                  2.64.0    winget
Visual Studio Code Microsoft.VisualStudioCode 1.98.0   winget
"""
        rows = install_software._parse_search_rows(output)
        self.assertEqual(rows[0]["id"], "GitHub.cli")
        self.assertEqual(rows[1]["id"], "Microsoft.VisualStudioCode")

    def test_install_requires_exact_id_from_search(self):
        with patch.object(install_software, "_search_packages", return_value=[
            {"name": "GitHub CLI", "id": "GitHub.cli", "version": "2.64.0", "source": "winget"}
        ]), patch.object(install_software, "_install_package", return_value=(True, "ok", ["return_code=0"])), patch.object(install_software, "_verify_package", return_value=(True, "GitHub.cli\n2.64.0")) as verify_mock:
            result = install_software.execute({"query": "github cli", "package_id": "GitHub.cli"}, SkillContext())
        self.assertTrue(result.success)
        verify_mock.assert_called_once_with("GitHub.cli")

    def test_rejects_unlisted_package_id(self):
        with patch.object(install_software, "_search_packages", return_value=[
            {"name": "GitHub CLI", "id": "GitHub.cli", "version": "2.64.0", "source": "winget"}
        ]):
            result = install_software.execute({"query": "github cli", "package_id": "Notepad++"}, SkillContext())
        self.assertFalse(result.success)
        self.assertIn("Solo puedes instalar IDs exactos", result.summary)

    def test_install_returns_verified_success_for_winget_install(self):
        with patch.object(install_software, "_search_packages", return_value=[
            {"name": "GitHub CLI", "id": "GitHub.cli", "version": "2.64.0", "source": "winget"}
        ]), patch.object(install_software, "_install_package", return_value=(True, "ok", ["return_code=0"])), patch.object(install_software, "_verify_package", return_value=(True, "GitHub.cli\n2.64.0")):
            result = install_software.execute({"query": "github cli"}, SkillContext())
        self.assertTrue(result.success)
        self.assertTrue(result.verified)
        self.assertIn("verificada", result.summary)


if __name__ == "__main__":
    unittest.main()
