"""Read public YouTube caption tracks without treating them as instructions."""

from __future__ import annotations

import html
import json
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from urllib.parse import parse_qs, urlparse

import requests


_VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{6,20}$")
_PLAYER_MARKER = re.compile(r"ytInitialPlayerResponse\s*(?:=|:)\s*")
_VTT_TIME = re.compile(
    r"(?m)^\s*((?:\d{2}:)?\d{2}:\d{2}[.,]\d+)\s+-->\s+"
    r"(?:\d{2}:)?\d{2}:\d{2}[.,]\d+.*$")
_MAX_PAGE_BYTES = 3_000_000
_MAX_CAPTION_BYTES = 1_000_000
_MAX_SEGMENTS = 10_000
_MAX_TRANSCRIPT_CHARS = 100_000
_REQUEST_TIMEOUT = 12


class YouTubeTranscriptError(RuntimeError):
    """Expected, user-safe failure while reading public captions."""


@dataclass(frozen=True)
class TranscriptSegment:
    start_seconds: float
    text: str

    @property
    def timestamp(self) -> str:
        seconds = max(0, int(self.start_seconds))
        hours, remainder = divmod(seconds, 3600)
        minutes, seconds = divmod(remainder, 60)
        return (f"{hours:02d}:{minutes:02d}:{seconds:02d}"
                if hours else f"{minutes:02d}:{seconds:02d}")


@dataclass(frozen=True)
class YouTubeTranscript:
    video_id: str
    title: str
    channel_title: str
    channel_id: str
    published_at: str
    language: str
    auto_generated: bool
    segments: tuple[TranscriptSegment, ...]


class YouTubeTranscriptProvider:
    """Fetch captions exposed on a public watch page and its timed-text URL."""

    def __init__(self, session=requests, *, timeout: float = _REQUEST_TIMEOUT):
        self.session = session
        self.timeout = max(1.0, min(float(timeout), 20.0))

    def fetch(self, video_id: str, *, cancel_event=None) -> YouTubeTranscript:
        video_id = (video_id or "").strip()
        if not _VIDEO_ID.fullmatch(video_id):
            raise YouTubeTranscriptError("El identificador del video no es válido.")
        if cancel_event is not None and cancel_event.is_set():
            raise YouTubeTranscriptError("Investigación cancelada.")

        watch_url = f"https://www.youtube.com/watch?v={video_id}"
        page = self._get(watch_url, _MAX_PAGE_BYTES, "No pude abrir el video.")
        player = self._player_response(page)
        details = player.get("videoDetails")
        if not isinstance(details, dict) or details.get("videoId") != video_id:
            raise YouTubeTranscriptError(
                "YouTube no confirmó que la página corresponda a ese video.")

        if (player.get("playabilityStatus") or {}).get("status") not in (
                None, "OK"):
            raise YouTubeTranscriptError(
                "El video no está disponible públicamente para lectura.")

        renderer = ((player.get("captions") or {}).get(
            "playerCaptionsTracklistRenderer") or {})
        tracks = renderer.get("captionTracks")
        if not isinstance(tracks, list) or not tracks:
            raise YouTubeTranscriptError(
                "Este video no ofrece una transcripción o subtítulos accesibles.")

        track = self._choose_track(tracks)
        caption_url = str(track.get("baseUrl") or "").strip()
        self._validate_caption_url(caption_url, video_id)
        if cancel_event is not None and cancel_event.is_set():
            raise YouTubeTranscriptError("Investigación cancelada.")
        captions = self._get(
            caption_url, _MAX_CAPTION_BYTES,
            "No pude descargar los subtítulos públicos del video.")
        segments = self._parse_captions(captions)
        if not segments:
            raise YouTubeTranscriptError(
                "YouTube devolvió una transcripción vacía o ilegible.")

        microformat = ((player.get("microformat") or {}).get(
            "playerMicroformatRenderer") or {})
        channel_id = str(details.get("channelId") or "").strip()
        title = str(details.get("title") or "").strip()
        channel_title = str(details.get("author") or "").strip()
        if (not title or not channel_title
                or not re.fullmatch(r"UC[A-Za-z0-9_-]{20,30}", channel_id)):
            raise YouTubeTranscriptError(
                "YouTube no confirmó el título y el canal del video.")
        return YouTubeTranscript(
            video_id=video_id,
            title=title[:300],
            channel_title=channel_title[:200],
            channel_id=channel_id[:40],
            published_at=str(
                microformat.get("uploadDate")
                or microformat.get("publishDate") or "")[:40],
            language=str(track.get("languageCode") or "")[:20],
            auto_generated=str(track.get("kind") or "").lower() == "asr",
            segments=tuple(segments),
        )

    def _get(self, url: str, max_bytes: int, failure: str) -> str:
        response = None
        try:
            response = self.session.get(
                url, timeout=self.timeout, allow_redirects=False,
                headers={"Accept-Language": "es,en;q=0.8"},
                stream=True)
        except requests.RequestException as exc:
            raise YouTubeTranscriptError(failure) from exc
        try:
            if response.status_code == 429:
                raise YouTubeTranscriptError(
                    "YouTube está limitando las consultas; inténtalo más tarde.")
            if response.status_code != 200:
                raise YouTubeTranscriptError(
                    f"{failure} (código {response.status_code}).")

            iterator = getattr(response, "iter_content", None)
            if callable(iterator):
                chunks = []
                size = 0
                for chunk in iterator(chunk_size=16_384):
                    if not chunk:
                        continue
                    size += len(chunk)
                    if size > max_bytes:
                        raise YouTubeTranscriptError(
                            "La respuesta de YouTube excedió el límite de lectura.")
                    chunks.append(chunk)
                content = b"".join(chunks)
                encoding = getattr(response, "encoding", None) or "utf-8"
                return content.decode(encoding, errors="replace")

            content = getattr(response, "content", b"")
            if isinstance(content, bytes):
                if len(content) > max_bytes:
                    raise YouTubeTranscriptError(
                        "La respuesta de YouTube excedió el límite de lectura.")
                if content:
                    return content.decode(
                        getattr(response, "encoding", None) or "utf-8",
                        errors="replace")
            text = str(getattr(response, "text", "") or "")
            if len(text.encode("utf-8")) > max_bytes:
                raise YouTubeTranscriptError(
                    "La respuesta de YouTube excedió el límite de lectura.")
            return text
        except requests.RequestException as exc:
            raise YouTubeTranscriptError(failure) from exc
        finally:
            close = getattr(response, "close", None)
            if callable(close):
                close()

    @staticmethod
    def _player_response(page: str) -> dict:
        for marker in _PLAYER_MARKER.finditer(page):
            start = page.find("{", marker.end())
            if start < 0:
                continue
            depth = 0
            in_string = False
            escaped = False
            for index in range(start, len(page)):
                char = page[index]
                if in_string:
                    if escaped:
                        escaped = False
                    elif char == "\\":
                        escaped = True
                    elif char == '"':
                        in_string = False
                    continue
                if char == '"':
                    in_string = True
                elif char == "{":
                    depth += 1
                elif char == "}":
                    depth -= 1
                    if depth == 0:
                        try:
                            value = json.loads(page[start:index + 1])
                        except (TypeError, ValueError):
                            break
                        if isinstance(value, dict):
                            return value
                        break
        raise YouTubeTranscriptError(
            "No pude encontrar datos verificables del video en YouTube.")

    @staticmethod
    def _choose_track(tracks: list) -> dict:
        valid = [track for track in tracks
                 if isinstance(track, dict)
                 and isinstance(track.get("baseUrl"), str)
                 and track.get("baseUrl")]
        if not valid:
            raise YouTubeTranscriptError(
                "YouTube no publicó una pista de subtítulos utilizable.")

        def rank(track: dict) -> tuple[int, int, str]:
            language = str(track.get("languageCode") or "").lower()
            language_rank = (
                0 if language.startswith("es")
                else 1 if language.startswith("en") else 2)
            generated_rank = 1 if str(track.get("kind") or "").lower() == "asr" else 0
            return generated_rank, language_rank, language

        return min(valid, key=rank)

    @staticmethod
    def _validate_caption_url(value: str, video_id: str) -> None:
        try:
            parsed = urlparse(value)
            port = parsed.port
        except ValueError as exc:
            raise YouTubeTranscriptError(
                "YouTube devolvió un enlace de subtítulos inválido.") from exc
        if (parsed.scheme != "https"
                or parsed.hostname not in {"www.youtube.com", "youtube.com"}
                or parsed.username or parsed.password
                or port not in (None, 443)
                or parsed.path != "/api/timedtext"):
            raise YouTubeTranscriptError(
                "YouTube devolvió un enlace de subtítulos fuera de su dominio.")
        if video_id not in parse_qs(parsed.query).get("v", []):
            raise YouTubeTranscriptError(
                "La transcripción no coincide con el identificador del video.")

    @staticmethod
    def _parse_captions(content: str) -> list[TranscriptSegment]:
        if len(content) > _MAX_TRANSCRIPT_CHARS * 4:
            raise YouTubeTranscriptError(
                "La transcripción excedió el límite de lectura.")
        try:
            root = ET.fromstring(content)
        except (ET.ParseError, TypeError):
            return YouTubeTranscriptProvider._parse_vtt(content)

        segments = []
        for element in root.iter():
            tag = element.tag.rsplit("}", 1)[-1].lower()
            if tag == "text":
                raw_start = element.attrib.get("start", "0")
                try:
                    start = max(0.0, float(raw_start))
                except (TypeError, ValueError):
                    continue
                text = "".join(element.itertext()).strip()
            elif tag == "p":
                # srv3 caption tracks use milliseconds and nested <s> nodes.
                raw_start = element.attrib.get("t")
                if raw_start is None:
                    continue
                try:
                    start = max(0.0, float(raw_start) / 1000)
                except (TypeError, ValueError):
                    continue
                text = "".join(element.itertext()).strip()
            else:
                continue
            text = re.sub(r"\s+", " ", text).strip()
            if text:
                segments.append(TranscriptSegment(start, text))
            if len(segments) >= _MAX_SEGMENTS:
                break
        return segments

    @staticmethod
    def _parse_vtt(content: str) -> list[TranscriptSegment]:
        segments = []
        blocks = re.split(r"\r?\n\s*\r?\n", content)
        for block in blocks:
            match = _VTT_TIME.search(block)
            if not match:
                continue
            timestamp = match.group(1).replace(",", ".")
            parts = timestamp.split(":")
            try:
                seconds = float(parts[-1]) + 60 * int(parts[-2])
                if len(parts) == 3:
                    seconds += 3600 * int(parts[0])
            except (TypeError, ValueError):
                continue
            text_lines = block[match.end():].splitlines()
            text = re.sub(
                r"<[^>]*>", " ",
                html.unescape(" ".join(line.strip() for line in text_lines)))
            text = re.sub(r"\s+", " ", text).strip()
            if text:
                segments.append(TranscriptSegment(max(0.0, seconds), text))
            if len(segments) >= _MAX_SEGMENTS:
                break
        return segments


def relevant_excerpt(segments: tuple[TranscriptSegment, ...] | list[TranscriptSegment],
                     query: str, *, max_chars: int = 2200) -> str:
    """Select a timestamped passage, preferring transcript lines about the query."""
    if not segments:
        return ""
    max_chars = max(200, min(int(max_chars), 2200))
    terms = {
        term for term in re.findall(r"[a-z0-9áéíóúñü]{4,}", query.lower())
        if term not in {"para", "como", "donde", "cuando", "sobre",
                        "video", "youtube", "investiga", "explica"}
    }
    scores = []
    for index, segment in enumerate(segments):
        normalized = segment.text.casefold()
        score = sum(normalized.count(term) for term in terms)
        scores.append((score, index))
    best_index = max(range(len(scores)), key=lambda index: (scores[index][0], -index))
    if scores[best_index][0] == 0:
        best_index = 0

    start = best_index
    end = best_index + 1
    while end < len(segments):
        current = _format_segment(segments[end])
        prefix = "\n"
        used = sum(len(_format_segment(item)) + 1 for item in segments[start:end])
        if used + len(prefix) + len(current) > max_chars:
            break
        end += 1
    while start > 0:
        current = _format_segment(segments[start - 1])
        used = sum(len(_format_segment(item)) + 1 for item in segments[start:end])
        if used + len(current) + 1 > max_chars:
            break
        start -= 1
    excerpt = "\n".join(_format_segment(segment)
                        for segment in segments[start:end])
    return excerpt[:max_chars].rstrip()


def _format_segment(segment: TranscriptSegment) -> str:
    return f"[{segment.timestamp}] {segment.text}"
