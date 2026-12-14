import unittest

from aura import social_resolvers


class Response:
    def __init__(self, payload=None, status_code=200, content=b""):
        self.payload = payload or {}
        self.status_code = status_code
        self.content = content

    def json(self):
        return self.payload


class Http:
    def __init__(self, posts=None, gets=None):
        self.posts = list(posts or [])
        self.gets = list(gets or [])
        self.calls = []

    def post(self, url, **kwargs):
        self.calls.append(("POST", url, kwargs))
        return self.posts.pop(0)

    def get(self, url, **kwargs):
        self.calls.append(("GET", url, kwargs))
        return self.gets.pop(0)


class TwitchResolverTests(unittest.TestCase):
    def _resolver(self, live):
        http = Http(
            posts=[Response({"access_token": "test-token"})],
            gets=[
                Response({"data": [{
                    "id": "123", "broadcaster_login": "ibai",
                    "display_name": "Ibai",
                }]}),
                Response({"data": ([{"viewer_count": 1234,
                                     "title": "Directo"}] if live else [])}),
            ])
        return social_resolvers.TwitchResolver(
            "client-id", "client-secret", http), http

    def test_requires_credentials_without_making_network_requests(self):
        http = Http()
        result = social_resolvers.TwitchResolver("", "", http).resolve("Ibai")
        self.assertEqual(result.status, "needs_credentials")
        self.assertEqual(http.calls, [])

    def test_reports_api_resolved_live_channel(self):
        resolver, http = self._resolver(True)
        result = resolver.resolve("Ibai")
        self.assertEqual(result.status, "live")
        self.assertEqual(result.url, "https://www.twitch.tv/ibai")
        self.assertEqual(result.platform_id, "123")
        self.assertIn("1234", result.detail)
        self.assertEqual([call[0] for call in http.calls], ["POST", "GET", "GET"])

    def test_verified_offline_channel_is_not_reported_as_live(self):
        resolver, _http = self._resolver(False)
        result = resolver.resolve("Ibai")
        self.assertEqual(result.status, "offline")
        self.assertIn("no está en vivo", result.detail)
        self.assertTrue(result.verified)
        self.assertEqual(result.platform_id, "123")

    def test_stream_status_checks_known_id_without_searching_channel(self):
        http = Http(
            posts=[Response({"access_token": "test-token"})],
            gets=[Response({"data": [{"viewer_count": 72}]})])
        resolver = social_resolvers.TwitchResolver(
            "client-id", "client-secret", http)
        result = resolver.stream_status("123", "Ibai", "ibai")
        self.assertEqual(result.status, "live")
        self.assertEqual(result.platform_id, "123")
        self.assertEqual([call[0] for call in http.calls], ["POST", "GET"])

    def test_clips_use_the_url_returned_by_twitch_helix(self):
        http = Http(
            posts=[Response({"access_token": "test-token"})],
            gets=[
                Response({"data": [{
                    "id": "123", "broadcaster_login": "ibai",
                    "display_name": "Ibai",
                }]}),
                Response({"data": [{"url": "https://clips.twitch.tv/real-clip"}]}),
            ])
        result = social_resolvers.TwitchResolver(
            "client-id", "client-secret", http).resolve("Ibai", "clips")
        self.assertEqual(result.status, "resolved")
        self.assertEqual(result.url, "https://clips.twitch.tv/real-clip")


class KickResolverTests(unittest.TestCase):
    def test_reports_live_kick_channel_using_public_app_api(self):
        http = Http(
            posts=[Response({
                "access_token": "kick-test-token",
                "expires_in": 3600,
            })],
            gets=[Response({"data": [{
                "slug": "canal-ejemplo",
                "stream": {
                    "is_live": True,
                    "viewer_count": 123,
                    "stream_title": "En vivo",
                },
            }]})],
        )
        result = social_resolvers.KickResolver(
            "kick-client-id", "kick-client-secret", http).resolve(
                "Canal Ejemplo")

        self.assertEqual(result.status, "live")
        self.assertEqual(result.url, "https://kick.com/canal-ejemplo")
        self.assertIn("123 espectadores", result.detail)
        self.assertEqual(http.calls[0][1], social_resolvers.KICK_TOKEN_URL)
        self.assertEqual(
            http.calls[0][2]["data"]["grant_type"], "client_credentials")
        self.assertEqual(
            http.calls[1][1],
            social_resolvers.KICK_API + "/channels")
        self.assertEqual(
            http.calls[1][2]["params"], {"slug": "canal-ejemplo"})

    def test_reports_verified_offline_kick_channel(self):
        http = Http(
            posts=[Response({"access_token": "kick-test-token"})],
            gets=[Response({"data": [{
                "slug": "canal-ejemplo",
                "stream": {"is_live": False},
            }]})],
        )
        result = social_resolvers.KickResolver(
            "kick-client-id", "kick-client-secret", http).resolve(
                "https://kick.com/canal-ejemplo")
        self.assertEqual(result.status, "offline")
        self.assertTrue(result.verified)
        self.assertIn("no está en directo", result.detail)

    def test_missing_kick_credentials_do_not_make_network_requests(self):
        http = Http()
        result = social_resolvers.KickResolver("", "", http).resolve("canal")
        self.assertEqual(result.status, "needs_credentials")
        self.assertEqual(http.calls, [])


class YouTubeResolverTests(unittest.TestCase):
    def test_missing_key_falls_back_to_real_search_page(self):
        http = Http()
        result = social_resolvers.YouTubeResolver("", http).resolve(
            "Bad Bunny", "latest_video")
        self.assertTrue(result.url.startswith(
            "https://www.youtube.com/results?search_query="))
        self.assertIn("no adiviné", result.detail)
        self.assertEqual(http.calls, [])

    def test_video_uses_id_returned_by_api(self):
        http = Http(gets=[Response({"items": [{
            "id": {"videoId": "abcDEF_1234"},
            "snippet": {"title": "Ojitos Lindos", "channelTitle": "Bad Bunny"},
        }]})])
        result = social_resolvers.YouTubeResolver("api-key", http).resolve(
            "Ojitos Lindos")
        self.assertEqual(result.url,
                         "https://www.youtube.com/watch?v=abcDEF_1234")
        self.assertTrue(result.verified)
        self.assertEqual(http.calls[0][1],
                         social_resolvers.YOUTUBE_API + "/search")

    def test_research_search_returns_only_complete_video_records(self):
        channel_id = "UC" + "a" * 22
        http = Http(gets=[Response({"items": [{
            "id": {"videoId": "abcDEF_1234"},
            "snippet": {
                "title": "Explicación real",
                "channelId": channel_id,
                "channelTitle": "Canal real",
                "publishedAt": "2025-03-01T10:00:00Z",
            },
        }, {
            "id": {"videoId": "../bad"},
            "snippet": {"title": "No válido", "channelTitle": "Canal"},
        }]})])

        videos = social_resolvers.YouTubeResolver("api-key", http).search_videos(
            "tema real", limit=2)

        self.assertEqual(len(videos), 1)
        self.assertEqual(videos[0].channel_id, channel_id)
        self.assertEqual(videos[0].published_at, "2025-03-01T10:00:00Z")
        self.assertEqual(
            videos[0].url,
            "https://www.youtube.com/watch?v=abcDEF_1234")
        self.assertEqual(http.calls[0][2]["params"]["maxResults"], 2)

    def test_research_search_requires_api_key_without_network_access(self):
        http = Http()
        with self.assertRaisesRegex(
                social_resolvers.ResolverError, "clave de YouTube Data API"):
            social_resolvers.YouTubeResolver("", http).search_videos("tema")
        self.assertEqual(http.calls, [])

    def test_latest_video_requires_channel_match_in_rss(self):
        channel_id = "UC" + "a" * 22
        feed = (
            '<feed xmlns="http://www.w3.org/2005/Atom" '
            'xmlns:yt="http://www.youtube.com/xml/schemas/2015">'
            '<entry><yt:videoId>vid_123456</yt:videoId>'
            f'<yt:channelId>{channel_id}</yt:channelId>'
            '<title>Nuevo video</title></entry></feed>'
        ).encode()
        http = Http(gets=[
            Response({"items": [{
                "id": {"channelId": channel_id},
                "snippet": {"title": "Canal real"},
            }]}),
            Response(status_code=200, content=feed),
        ])
        result = social_resolvers.YouTubeResolver("api-key", http).resolve(
            "Canal real", "latest_video")
        self.assertEqual(result.status, "resolved")
        self.assertEqual(result.title, "Nuevo video")
        self.assertEqual(result.url,
                         "https://www.youtube.com/watch?v=vid_123456")

    def test_rejects_malformed_video_id(self):
        http = Http(gets=[Response({"items": [{
            "id": {"videoId": "../bad"},
            "snippet": {"title": "Malformed"},
        }]})])
        result = social_resolvers.YouTubeResolver("api-key", http).resolve(
            "Malformed")
        self.assertEqual(result.status, "not_found")
        self.assertIn("results?search_query=", result.url)


class TikTokResolverTests(unittest.TestCase):
    def test_profile_from_real_search_result_is_openable(self):
        rss = (
            "<rss><channel><item><title>Ibai (@ibai)</title>"
            "<link>https://www.tiktok.com/@ibai</link>"
            "</item></channel></rss>"
        ).encode()
        http = Http(gets=[Response(status_code=200, content=rss)])
        result = social_resolvers.TikTokResolver(http).resolve("ibai")
        self.assertEqual(result.status, "resolved")
        self.assertEqual(result.url, "https://www.tiktok.com/@ibai")
        self.assertTrue(result.verified)

    def test_unverified_profile_uses_official_user_search_fallback(self):
        http = Http(gets=[Response(status_code=200, content=b"<rss/>")])
        result = social_resolvers.TikTokResolver(http).resolve("creador x")
        self.assertEqual(result.status, "search_fallback")
        self.assertTrue(result.url.startswith(
            social_resolvers.TIKTOK_USER_SEARCH))
        self.assertIn("No pude verificar", result.detail)

    def test_rejects_search_result_on_other_host(self):
        rss = (
            "<rss><channel><item><title>Ibai</title>"
            "<link>https://example.com/@ibai</link>"
            "</item></channel></rss>"
        ).encode()
        http = Http(gets=[Response(status_code=200, content=rss)])
        result = social_resolvers.TikTokResolver(http).resolve("ibai")
        self.assertEqual(result.status, "search_fallback")


class PlatformUrlTests(unittest.TestCase):
    def test_only_fixed_platform_hosts_are_accepted(self):
        valid = social_resolvers._safe_platform_url(
            "https://www.youtube.com/watch?v=123", {"www.youtube.com"})
        self.assertEqual(valid, "https://www.youtube.com/watch?v=123")
        for value in ("http://www.youtube.com/watch?v=123",
                      "https://example.com/watch?v=123",
                      "https://user@www.youtube.com/watch?v=123"):
            with self.assertRaises(social_resolvers.ResolverError):
                social_resolvers._safe_platform_url(
                    value, {"www.youtube.com"})
