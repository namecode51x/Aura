import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from aura.skill_registry import SkillContext
from aura.skills import youtube_upload


class YouTubeUploadSkillTests(unittest.TestCase):
    def test_status_reports_oauth_state(self):
        with patch("aura.skills.youtube_upload.SecretStore") as store_cls:
            store = store_cls.return_value
            store.get_integration_oauth_client.return_value = ("client-id", "client-secret")
            store.get_integration_secret.return_value = "access-token"
            result = youtube_upload.execute({"action": "status"}, SkillContext())
        self.assertTrue(result.success)
        self.assertTrue(result.verified)

    def test_auth_url_builds_google_oauth_url(self):
        with patch("aura.skills.youtube_upload.SecretStore") as store_cls:
            store = store_cls.return_value
            store.get_integration_oauth_client.return_value = ("client-id", "client-secret")
            result = youtube_upload.execute({"action": "auth_url"}, SkillContext())
        self.assertTrue(result.success)
        self.assertIn("accounts.google.com", result.summary)
        self.assertIn("client_id=client-id", result.summary)

    def test_upload_uses_resumable_api_for_local_video(self):
        with tempfile.TemporaryDirectory() as tmp:
            video = Path(tmp) / "clip.mp4"
            video.write_bytes(b"fake video data")
            with patch("aura.skills.youtube_upload._known_dirs", return_value=[Path(tmp)]), \
                 patch("aura.skills.youtube_upload.SecretStore") as store_cls, \
                 patch("aura.skills.youtube_upload.requests.post") as post_mock, \
                 patch("aura.skills.youtube_upload.requests.put") as put_mock:
                store = store_cls.return_value
                store.get_integration_oauth_client.return_value = ("client-id", "client-secret")
                store.get_integration_secret.return_value = "access-token"

                post_response = type("Resp", (), {"status_code": 200, "headers": {"Location": "https://upload.example.test/video"}, "text": ""})()
                put_response = type("Resp", (), {"status_code": 201, "text": '{"id":"video-123"}', "json": lambda self: {"id": "video-123"}})()
                post_mock.return_value = post_response
                put_mock.return_value = put_response

                result = youtube_upload.execute({
                    "action": "upload",
                    "file_path": str(video),
                    "title": "Prueba de subida",
                    "description": "desc",
                    "tags": ["a", "b"],
                    "visibility": "private",
                }, SkillContext())

        self.assertTrue(result.success)
        self.assertIn("Prueba de subida", result.summary)
        post_mock.assert_called_once()
        put_mock.assert_called_once()


if __name__ == "__main__":
    unittest.main()
