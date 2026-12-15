"""Sube una carpeta de videos a YouTube, uno atrás del otro.

Reglas honestas:
    - Reutiliza la subida OAuth de youtube_upload (misma API v3, mismo
      Credential Manager). Nada nuevo en el plano de claves.
    - Secuencial de verdad: sube uno, espera su resultado, recién ahí sube
      el siguiente. Si uno falla, se detiene y reporta lo logrado: no
      aventa el resto a ciegas.
    - Los hashtags que pide el usuario van como tags (sin #) y como línea
      de hashtags en la descripción (así los muestra YouTube). Se
      sanearon: sin espacios, sin símbolos, máx 15 (límite visible de
      YouTube) y nunca reemplazan el título.
    - El título sale del nombre del archivo (guiones y guiones bajos se
      vuelven espacios). Nunca inventa títulos.
    - Riesgo 3 bloqueado: siempre pide la frase escrita con la carpeta.
      Visibilidad por defecto private. La subida sigue siendo externa:
      nada se sube sin confirmación escrita.
"""

from __future__ import annotations

import re
from pathlib import Path

import requests

from aura.skill_registry import SkillContext, SkillResult
from aura.skills.youtube_upload import _known_dirs, _upload_video

VIDEO_EXTS = {".mp4", ".mov", ".avi", ".mkv", ".webm", ".m4v", ".wmv"}
MAX_UPLOADS = 10
DEFAULT_UPLOADS = 3
MAX_HASHTAGS = 15
HASHTAG_CHARS = 50


def _valid_folder(raw: str):
    candidate = (raw or "").strip()
    if not candidate:
        raise ValueError("Falta la carpeta de videos.")
    path = Path(candidate).expanduser()
    if not path.is_dir():
        raise ValueError(f"No encontré esa carpeta: {path}")
    allowed = _known_dirs()
    if allowed:
        resolved = path.resolve(strict=False)
        if not any(resolved.is_relative_to(root.resolve(strict=False))
                   for root in allowed if root.exists()):
            raise ValueError(
                "Solo puedo subir videos desde tus carpetas conocidas "
                "(Escritorio, Documentos, Descargas, Videos, OneDrive).")
    return path


def _normalize_hashtags(values) -> list[str]:
    raw = values if isinstance(values, (list, tuple)) else [values]
    tags: list[str] = []
    seen: set[str] = set()
    for value in raw:
        text = re.sub(r"[^\w]", "", str(value or ""), flags=re.UNICODE)
        text = text.strip("_")
        if not text or text.isdigit():
            continue
        tag = f"#{text[:HASHTAG_CHARS]}".lower()
        if tag in seen:
            continue
        seen.add(tag)
        tags.append(tag)
        if len(tags) >= MAX_HASHTAGS:
            break
    return tags


def _title_from_filename(name: str) -> str:
    stem = name.rsplit(".", 1)[0]
    title = re.sub(r"[-_]+", " ", stem)
    title = re.sub(r"\s+", " ", title).strip()
    return (title or "Video")[:100]


def _videos_in(folder) -> list:
    return sorted(
        (item for item in folder.iterdir()
         if item.is_file() and item.suffix.lower() in VIDEO_EXTS),
        key=lambda item: item.name.casefold())


def execute(arguments: dict, context: SkillContext) -> SkillResult:
    if context.cancel_event.is_set():
        return SkillResult(False, [], "Acción cancelada.", "cancelled")
    try:
        folder = _valid_folder(str(arguments.get("folder") or ""))
    except ValueError as exc:
        return SkillResult(False, [], str(exc), "invalid_folder")
    videos = _videos_in(folder)
    if not videos:
        return SkillResult(
            True, [],
            f"No encontré videos en «{folder.name}» (busco mp4, mov, avi, "
            "mkv, webm, m4v, wmv).",
            verified=True)
    try:
        max_uploads = int(arguments.get("max_uploads") or DEFAULT_UPLOADS)
    except (TypeError, ValueError):
        max_uploads = DEFAULT_UPLOADS
    max_uploads = max(1, min(max_uploads, MAX_UPLOADS))
    hashtags = _normalize_hashtags(arguments.get("hashtags"))
    visibility = str(arguments.get("visibility") or "private").strip().lower()
    if visibility not in {"public", "private", "unlisted"}:
        visibility = "private"
    hashtag_line = " ".join(hashtags)
    plain_tags = [tag.lstrip("#") for tag in hashtags]

    uploaded: list[str] = []
    failed: str | None = None
    pending = len(videos) - min(len(videos), max_uploads)
    for path in videos[:max_uploads]:
        if context.cancel_event.is_set():
            failed = "cancelado por ti a mitad del lote"
            break
        title = _title_from_filename(path.name)
        try:
            result = _upload_video(
                str(path), title, hashtag_line, plain_tags, visibility)
        except (ValueError, requests.RequestException) as exc:
            failed = f"{path.name}: {str(exc)[:200]}"
            break
        video_id = result.get("id") if isinstance(result, dict) else None
        uploaded.append(
            f"- {title} (id {video_id})" if video_id else f"- {title}")

    if not uploaded:
        return SkillResult(
            False, [], f"No subí ningún video. Fallo el primero: {failed}",
            "youtube_upload_failed")
    lines = list(uploaded)
    if pending > 0:
        lines.append(f"- quedan {pending} video(s) en la carpeta sin subir")
    summary = (f"Lote de YouTube: {len(uploaded)} video(s) subidos a "
               f"«{folder.name}» con visibilidad {visibility}, uno atrás "
               "del otro.")
    if hashtags:
        summary += f" Hashtags: {hashtag_line}."
    if pending > 0:
        summary += (f" Quedan {pending} más: dime «sigue» y subo el "
                    "siguiente grupo.")
    if failed:
        summary += f" Me detuve ahí: {failed}."
    summary += (" Verifica tu canal: la API respondió, pero la publicación "
                "final la confirma YouTube.")
    return SkillResult(True, lines, summary, verified=False)
