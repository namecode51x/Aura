import json
import unittest
from unittest.mock import patch

from aura.skill_registry import SkillContext
from aura.skills import youtube_research
from aura.youtube_transcripts import (
    YouTubeTranscriptError,
    YouTubeTranscriptProvider,
    relevant_excerpt,
)


VIDEO_ID = "abcDEF_1234"
CHANNEL_ID = "UC" + "a" * 22


class Response:
    def __init__(self, content=b"", status_code=200, payload=None):
        self.content = content
        self.text = content.decode("utf-8", errors="replace")
        self.status_code = status_code
        self.encoding = "utf-8"
        self.payload = payload or {}
        self.closed = False

    def json(self):
        return self.payload

    def iter_content(self, chunk_size):
        yield self.content

    def close(self):
        self.closed = True


class Http:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if not self.responses:
            raise AssertionError("unexpected network request")
        return self.responses.pop(0)


def watch_page(*, tracks=None, video_id=VIDEO_ID, channel_id=CHANNEL_ID,
               channel_title="Canal de prueba"):
    player = {
        "playabilityStatus": {"status": "OK"},
        "videoDetails": {
            "videoId": video_id,
            "title": "Una explicación comprobable",
            "author": channel_title,
            "channelId": channel_id,
        },
        "microformat": {"playerMicroformatRenderer": {
            "uploadDate": "2025-03-01",
        }},
        "captions": {"playerCaptionsTracklistRenderer": {
            "captionTracks": tracks if tracks is not None else [{
                "baseUrl": (
                    "https://www.youtube.com/api/timedtext?v="
                    + video_id + "&lang=es"),
                "languageCode": "es",
                "kind": "asr",
            }],
        }},
    }
    return ("<html><script>var ytInitialPlayerResponse = "
            + json.dumps(player) + ";</script></html>").encode()


class YouTubeTranscriptTests(unittest.TestCase):
    def test_reads_public_captions_with_verified_video_metadata(self):
        xml = (
            '<transcript><text start="0.5" dur="2">La prueba '
            'usa evidencia real.</text><text start="8.0" dur="2">'
            'El segundo fragmento sigue.</text></transcript>'
        ).encode()
        http = Http(Response(watch_page()), Response(xml))

        transcript = YouTubeTranscriptProvider(http).fetch(VIDEO_ID)

        self.assertEqual(transcript.title, "Una explicación comprobable")
        self.assertEqual(transcript.channel_id, CHANNEL_ID)
        self.assertEqual(transcript.published_at, "2025-03-01")
        self.assertTrue(transcript.auto_generated)
        self.assertEqual(transcript.segments[0].timestamp, "00:00")
        self.assertEqual(transcript.segments[1].timestamp, "00:08")
        self.assertTrue(http.calls[0][1]["allow_redirects"] is False)
        self.assertTrue(http.calls[0][1]["stream"])

    def test_streamed_watch_page_is_capped_and_closed(self):
        response = Response(b"x" * 20)
        http = Http(response)
        with patch("aura.youtube_transcripts._MAX_PAGE_BYTES", 10):
            with self.assertRaisesRegex(
                    YouTubeTranscriptError, "excedió el límite"):
                YouTubeTranscriptProvider(http).fetch(VIDEO_ID)
        self.assertTrue(response.closed)
    def test_rejects_missing_captions_instead_of_falling_back_to_metadata(self):
        http = Http(Response(watch_page(tracks=[])))

        with self.assertRaisesRegex(
                YouTubeTranscriptError, "no ofrece una transcripción"):
            YouTubeTranscriptProvider(http).fetch(VIDEO_ID)
        self.assertEqual(len(http.calls), 1)

    def test_refuses_caption_url_outside_youtube_before_requesting_it(self):
        page = watch_page(tracks=[{
            "baseUrl": "https://example.com/api/timedtext",
            "languageCode": "es",
        }])
        http = Http(Response(page))

        with self.assertRaisesRegex(
                YouTubeTranscriptError, "fuera de su dominio"):
            YouTubeTranscriptProvider(http).fetch(VIDEO_ID)
        self.assertEqual(len(http.calls), 1)

    def test_refuses_captions_for_a_different_video_id(self):
        page = watch_page(tracks=[{
            "baseUrl": (
                "https://www.youtube.com/api/timedtext?v=different123"),
            "languageCode": "es",
        }])
        http = Http(Response(page))

        with self.assertRaisesRegex(
                YouTubeTranscriptError, "no coincide"):
            YouTubeTranscriptProvider(http).fetch(VIDEO_ID)
        self.assertEqual(len(http.calls), 1)

    def test_rejects_player_response_for_another_video(self):
        http = Http(Response(watch_page(video_id="different123")))

        with self.assertRaisesRegex(
                YouTubeTranscriptError, "no confirmó"):
            YouTubeTranscriptProvider(http).fetch(VIDEO_ID)

    def test_extracts_a_timestamped_passage_related_to_the_query(self):
        from aura.youtube_transcripts import TranscriptSegment

        segments = [
            TranscriptSegment(0, "Primera introducción que es larga."),
            TranscriptSegment(65, "La fotosíntesis convierte luz en energía."),
            TranscriptSegment(72, "Ese proceso ocurre dentro de la planta."),
        ]

        excerpt = relevant_excerpt(segments, "fotosíntesis")

        self.assertIn("[01:05] La fotosíntesis", excerpt)
        self.assertIn("[01:12]", excerpt)

    def test_direct_video_research_only_succeeds_after_reading_transcript(self):
        xml = b'<transcript><text start="12">Dato hablado comprobable.</text></transcript>'
        http = Http(Response(watch_page()), Response(xml))
        context = SkillContext(
            network_domains=frozenset({"youtube.com", "googleapis.com"}),
            data={"youtube_session": http},
        )

        result = youtube_research.execute(
            {"query": "https://www.youtube.com/watch?v=" + VIDEO_ID,
             "max_videos": 1},
            context)

        self.assertTrue(result.success)
        self.assertTrue(result.verified)
        evidence = json.loads(result.evidence[0])
        self.assertEqual(evidence["channel_id"], CHANNEL_ID)
        self.assertIn("[00:12]", evidence["excerpt"])
        self.assertIn("transcripción", result.summary)

    def test_direct_video_without_captions_is_an_explicit_failure(self):
        http = Http(Response(watch_page(tracks=[])))
        context = SkillContext(
            network_domains=frozenset({"youtube.com", "googleapis.com"}),
            data={"youtube_session": http},
        )

        result = youtube_research.execute(
            {"query": "https://youtu.be/" + VIDEO_ID}, context)

        self.assertFalse(result.success)
        self.assertEqual(result.error, "sin_transcripcion")
        self.assertIn("No voy a inferir", result.summary)

    def test_topic_search_without_key_is_explicit_and_makes_no_request(self):
        http = Http()
        context = SkillContext(
            network_domains=frozenset({"youtube.com", "googleapis.com"}),
            data={"youtube_session": http},
        )

        result = youtube_research.execute(
            {"query": "tema de prueba"}, context)

        self.assertFalse(result.success)
        self.assertEqual(result.error, "youtube_search_failed")
        self.assertIn("clave de YouTube Data API", result.summary)
        self.assertEqual(http.calls, [])

    def test_topic_search_skips_videos_without_captions(self):
        second_id = "secondID_123"
        second_channel = "UC" + "b" * 22
        results = {
            "items": [
                {"id": {"videoId": VIDEO_ID}, "snippet": {
                    "title": "Sin subtítulos", "channelId": CHANNEL_ID,
                    "channelTitle": "Canal uno",
                }},
                {"id": {"videoId": second_id}, "snippet": {
                    "title": "Con subtítulos", "channelId": second_channel,
                    "channelTitle": "Canal dos",
                    "publishedAt": "2025-03-02T10:00:00Z",
                }},
            ],
        }
        xml = b'<transcript><text start="32">Una cita literal verificable.</text></transcript>'
        http = Http(
            Response(payload=results),
            Response(watch_page(tracks=[])),
            Response(watch_page(
                video_id=second_id, channel_id=second_channel,
                channel_title="Canal dos")),
            Response(xml),
        )

        class Secrets:
            @staticmethod
            def get_key(name):
                return "api-key" if name == "youtube" else None

        context = SkillContext(
            network_domains=frozenset({"youtube.com", "googleapis.com"}),
            data={"youtube_session": http, "secrets": Secrets()},
        )
        result = youtube_research.execute(
            {"query": "tema de prueba", "max_videos": 1}, context)

        self.assertTrue(result.success)
        evidence = json.loads(result.evidence[0])
        self.assertIn("secondID_123", evidence["url"])
        self.assertEqual(evidence["channel_id"], second_channel)
        self.assertEqual(len(http.calls), 4)
        self.assertEqual(
            http.calls[0][1]["params"]["key"], "api-key")


if __name__ == "__main__":
    unittest.main()
