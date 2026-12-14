import unittest

from aura.claude_ui_probe import (
    WindowCandidate,
    classify_claude_windows,
)


class ClaudeUiProbeTests(unittest.TestCase):
    def test_browser_requires_exact_claude_ai_host(self):
        result = classify_claude_windows("claude_web", [
            WindowCandidate("chrome.exe", "https://claude.ai/new"),
            WindowCandidate("chrome.exe", "https://claude.ai.attacker.test/"),
        ])

        self.assertEqual(result.state, "connected")
        self.assertEqual(result.matching_windows, 1)
        self.assertEqual(result.usage_state, "unknown")

    def test_browser_with_unknown_address_is_not_claimed_as_connected(self):
        result = classify_claude_windows("claude_web", [
            WindowCandidate("msedge.exe", ""),
        ])

        self.assertEqual(result.state, "unverified")
        self.assertEqual(result.matching_windows, 0)
        self.assertEqual(result.usage_state, "unknown")

    def test_multiple_matching_windows_require_user_selection(self):
        result = classify_claude_windows("claude_web", [
            WindowCandidate("chrome.exe", "https://claude.ai/new"),
            WindowCandidate("msedge.exe", "https://claude.ai/chat/123"),
        ])

        self.assertEqual(result.state, "ambiguous")
        self.assertEqual(result.matching_windows, 2)

    def test_desktop_client_matches_only_claude_process(self):
        result = classify_claude_windows("claude_desktop", [
            WindowCandidate("Code.exe"),
            WindowCandidate("Claude.exe"),
        ])

        self.assertEqual(result.state, "connected")
        self.assertEqual(result.usage_state, "unknown")

    def test_usage_is_never_assumed_from_window_identity(self):
        result = classify_claude_windows("claude_desktop", [
            WindowCandidate("Claude.exe"),
        ])

        self.assertEqual(result.usage_state, "unknown")
        self.assertIn("todavía debe verificarse", result.message)

    def test_rejects_unknown_client(self):
        with self.assertRaises(ValueError):
            classify_claude_windows("browser", [])


if __name__ == "__main__":
    unittest.main()
