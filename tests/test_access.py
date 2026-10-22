import unittest

from aura import access


class GrantLogicTests(unittest.TestCase):
    def test_default_is_deny(self):
        self.assertFalse(access.is_granted({}, access.GRANT_OPEN_APPS_FULL))
        self.assertFalse(access.is_granted(None, access.GRANT_SCREEN_VISION))
        self.assertFalse(access.is_granted(
            {"open_apps_full": False}, access.GRANT_OPEN_APPS_FULL))

    def test_grant_and_revoke_are_pure(self):
        base = {}
        granted = access.grant(base, access.GRANT_OPEN_APPS_FULL)
        self.assertTrue(access.is_granted(granted, access.GRANT_OPEN_APPS_FULL))
        self.assertEqual(base, {})            # el dict original no muta
        revoked = access.revoke(granted, access.GRANT_OPEN_APPS_FULL)
        self.assertFalse(
            access.is_granted(revoked, access.GRANT_OPEN_APPS_FULL))
        self.assertEqual(access.revoke_all(), {})

    def test_status_lines_show_every_permission(self):
        text = access.status_lines(
            access.grant({}, access.GRANT_SCREEN_VISION))
        self.assertIn("Estado de mis permisos", text)
        for label in access.GRANT_LABELS.values():
            self.assertIn(label, text)
        granted_lines = [ln for ln in text.splitlines()
                         if ln.strip().startswith("-")]
        marks = ["SI" if "SI" in ln else "no" for ln in granted_lines]
        self.assertEqual(marks.count("SI"), 1)

    def test_copy_exists_for_every_permission(self):
        for perm in access.GRANT_LABELS:
            self.assertIn(perm, access.COPY_GRANTEE)
            self.assertIn(perm, access.COPY_REVOKED)


if __name__ == "__main__":
    unittest.main()
