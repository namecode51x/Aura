"""Deterministic Spanish date/time parser for fast-path task creation.

No LLM involved: obvious patterns only. Anything not listed here falls to the
LLM intent parser in a later phase. Resolves in the configured timezone
(default America/Santiago, with daylight-saving time).

Patterns:
    hoy | mañana | pasado mañana
    el lunes | martes ... [que viene]      (next occurrence; 'quee viene')
    el 15 | 15/10 | 15/10/2026             ('15' = next day-15 in the future)
    el 15 de octubre [de 2026]
    a las HH[:MM] [am|pm] | a la(s) <word> | a las HH de la (mañana|tarde|noche)
    mediodia | medianoche
    en <n> (minutos | horas | dias | semanas)

Conventions (documented & tested):
    - Hour without am/pm: 1-6 -> afternoon (13:00-18:00); 7-11 -> morning;
      12 -> noon; 0 -> midnight. The chat reply always shows the resolved time
      so the user can correct it.
    - Weekday alone = next occurrence strictly after today.
    - Bare future time with no day = today if still ahead, else tomorrow.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone as dt_timezone
from typing import Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


@dataclass
class DueDate:
    iso_utc: Optional[str]          # None -> no date phrase found
    local: Optional[datetime]
    has_time: bool
    display: str                    # Spanish, ready for chat display

    def as_row(self) -> tuple[Optional[str], int, str]:
        return self.iso_utc, int(self.has_time), self.display


MONTHS = {
    "enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6,
    "julio": 7, "agosto": 8, "septiembre": 9, "setiembre": 9, "octubre": 10,
    "noviembre": 11, "diciembre": 12,
}
WEEKDAYS = {
    "lunes": 0, "martes": 1, "miercoles": 2, "jueves": 3,
    "viernes": 4, "sabado": 5, "domingo": 6,
}
NUMBER_WORDS = {
    "una": 1, "un": 1, "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5,
    "seis": 6, "siete": 7, "ocho": 8, "nueve": 9, "diez": 10,
    "once": 11, "doce": 12,
}
MONTH_ABBR_EN = {  # for the display line, es style short names
    1: "ene", 2: "feb", 3: "mar", 4: "abr", 5: "may", 6: "jun",
    7: "jul", 8: "ago", 9: "sep", 10: "oct", 11: "nov", 12: "dic",
}
DAY_ABBR_EN = {
    0: "lun", 1: "mar", 2: "mié", 3: "jue", 4: "vie", 5: "sáb", 6: "dom",
}

_TIME_RE = re.compile(
    r"a\s+la[s]?\s+(?:(?P<hour>\d{1,2})(?::(?P<min>\d{2}))?"
    r"|(?P<word>una|dos|tres|cuatro|cinco|seis|siete|ocho|nueve|diez|once|doce))"
    r"(?P<mer>\s*(?:a\.?m\.?|p\.?m\.?|am|pm))?"
    r"(?P<part>\s+de\s+la\s+(?:mañana|tarde|noche))?")
_FIXED_TIME_RE = re.compile(r"\b(?P<fixed>mediodia|medianoche)\b")
_EN_IN_RE = re.compile(
    r"\ben\s+(?:(?P<n>\d+)|(?P<w>una?|dos|tres|cuatro|cinco|seis))\s*"
    r"(?P<unit>minutos?|horas?|dias?|semanas?)\b")
_DAY_WORD_RE = re.compile(
    r"(?:el\s+|para\s+)?\b(?P<day>hoy|pasado\s+ma[n\u00f1]ana|ma[n\u00f1]ana)\b")
_WEEKDAY_RE = re.compile(
    r"(?:el\s+|para\s+)?\b(?P<wl>lunes|martes|miercoles|jueves|viernes|"
    r"sabado|domingo)(?P<next>\s+que\s+viene)?\b")
_DATE_NUM_RE = re.compile(
    r"(?:el\s+|para\s+)?\b(?P<d>\d{1,2})[/-](?P<m>\d{1,2})"
    r"(?:[/-](?P<y>\d{2,4}))?\b")
_DATE_MONTH_RE = re.compile(
    r"(?:el\s+|para\s+)?\b(?P<d>\d{1,2})\s+de\s+"
    r"(?P<m>enero|febrero|marzo|abril|mayo|juni?o|julio|agosto|septem?bre|"
    r"setiembre|octubre|noviembre|diciembre)(?:\s+de\s+(?P<y>\d{4}))?\b")


def _strip_accents(text: str) -> str:
    text = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in text if not unicodedata.combining(ch))


def get_zone(tz_name: str):
    try:
        return ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, KeyError, ValueError):
        # documented fallback: Santo Domingo fixed UTC-4 (no DST in DR)
        return dt_timezone(timedelta(hours=-4))


WINDOWS_TO_IANA = {
    "Pacific SA Standard Time": "America/Santiago",
    "SA Pacific Standard Time": "America/Bogota",
    "Argentina Standard Time": "America/Argentina/Buenos_Aires",
    "Eastern Standard Time": "America/New_York",
    "Central Standard Time": "America/Chicago",
    "Mountain Standard Time": "America/Denver",
    "Pacific Standard Time": "America/Los_Angeles",
    "UTC": "Etc/UTC",
}


def windows_timezone_key() -> str | None:
    """Read Windows' configured zone name without changing system settings."""
    try:
        import winreg

        with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"SYSTEM\CurrentControlSet\Control\TimeZoneInformation") as key:
            value, _ = winreg.QueryValueEx(key, "TimeZoneKeyName")
        return value.strip() if isinstance(value, str) and value.strip() else None
    except (ImportError, OSError, ValueError):
        return None


def windows_timezone_iana(windows_key: str | None = None) -> str | None:
    """Translate the detected (or supplied) Windows key to an IANA zone."""
    key = windows_key if windows_key is not None else windows_timezone_key()
    return WINDOWS_TO_IANA.get(str(key or "").strip())


def is_valid_timezone(tz_name: str) -> bool:
    """Return whether an IANA timezone is installed, without silent fallback."""
    try:
        ZoneInfo(str(tz_name))
        return True
    except (ZoneInfoNotFoundError, KeyError, ValueError):
        return False


def format_due_utc(iso_utc: str, tz_name: str, has_time: bool,
                   now: Optional[datetime] = None) -> str:
    """Format a stored instant in a zone; never changes its UTC timestamp."""
    parsed = datetime.fromisoformat(str(iso_utc).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt_timezone.utc)
    zone = get_zone(tz_name)
    local = parsed.astimezone(zone)
    reference = now or datetime.now(zone)
    if reference.tzinfo is None:
        reference = reference.replace(tzinfo=zone)
    else:
        reference = reference.astimezone(zone)
    return _display(local, bool(has_time), reference)


def _resolve_hour(hour: int, mer: str, part: str) -> int:
    """Apply documented conventions; hour may exceed 24 pre-rollover."""
    mer = (mer or "").strip().lower()
    token = part.split()[-1] if part and part.split() else ""
    token = _strip_accents(token)
    if mer:
        if mer.startswith("p"):
            return hour if hour >= 12 else hour + 12
        return 0 if hour == 12 else hour          # "12 am" -> 00:00
    if token == "mañana":
        return 0 if hour == 12 else hour
    if token == "tarde":
        return hour if hour >= 12 else hour + 12
    if token == "noche":
        return 0 if hour == 12 else (hour if hour >= 12 else hour + 12)
    # no marker: 1-6 -> afternoon; 7-11 -> morning; 12 noon; 0 midnight
    if 1 <= hour <= 6:
        return hour + 12
    return hour


def _display(dt: datetime, has_time: bool, today: datetime) -> str:
    day = dt.date()
    today_d = today.date()
    tomorrow_d = today_d + timedelta(days=1)
    if day == today_d:
        label = "hoy"
    elif day == tomorrow_d:
        label = "mañana"
    else:
        label = f"{DAY_ABBR_EN[day.weekday()]} {day.day:02d} {MONTH_ABBR_EN[day.month]}"
    if has_time:
        hh = dt.strftime("%H:%M")
        return f"{label} a las {hh}"
    return label


def parse_due(raw_text: str, tz_name: str = "America/Santiago",
              now: Optional[datetime] = None) -> tuple[DueDate, str]:
    """Parse the first/dominant date phrase.

    Returns (DueDate, cleaned_text) where cleaned_text has every matched
    date/time phrase removed and leftover connectors tidied. When no date
    pattern matches, DueDate.iso_utc is None and the text is returned as-is.
    """
    text = " ".join((raw_text or "").lower().split())
    zone = get_zone(tz_name)
    now = now or datetime.now(zone)
    if now.tzinfo is None:
        now = now.replace(tzinfo=zone)

    matched_spans: list[tuple[int, int]] = []
    due: Optional[datetime] = None
    has_time = False
    hour_val: Optional[int] = None
    minute_val = 0
    meridian, part = "", ""

    # ---- explicit time or relative delta ------------------------------
    m = _TIME_RE.search(text)
    if m:
        if m.group("hour") is not None:
            hour_val = int(m.group("hour"))
            if m.group("min"):
                minute_val = int(m.group("min"))
        else:
            hour_val = NUMBER_WORDS[m.group("word")]
        matched_spans.append(m.span())
        meridian = (m.group("mer") or "")
        part = (m.group("part") or "")
        hour_val = _resolve_hour(hour_val, meridian, part)
    elif (fm := _FIXED_TIME_RE.search(text)):
        matched_spans.append(fm.span())
        hour_val = 12 if fm.group("fixed") == "mediodia" else 0
    elif (enm := _EN_IN_RE.search(text)):
        matched_spans.append(enm.span())
        qty = int(enm.group("n") or NUMBER_WORDS.get(enm.group("w") or "", 0))
        if qty:
            unit = enm.group("unit")
            delta = {"m": timedelta(minutes=qty),
                     "h": timedelta(hours=qty),
                     "d": timedelta(days=qty),
                     "s": timedelta(weeks=qty)}[unit[0]]
            due = now + delta
            has_time = True
            relative = True

    # ---- day ----------------------------------------------------------
    date_node: Optional[datetime] = None          # naive date resolved to zone
    dm = _DATE_MONTH_RE.search(text) or _DATE_NUM_RE.search(text)
    if dm:
        matched_spans.append(dm.span())
        day = int(dm.group("d"))
        month = dm.group("m")
        month = MONTHS[month] if month in MONTHS else int(month)
        year = dm.groupdict().get("y")
        year = int(year) if year else (now.year if
                                       (month, day) >= (now.month, now.day)
                                       else now.year + 1)
        if year < 100:
            year += 2000
        try:
            date_node = now.replace(year=year, month=month, day=day)
        except ValueError:
            date_node = None
    if date_node is None:
        wm = _WEEKDAY_RE.search(text)
        if wm:
            matched_spans.append(wm.span())
            target = WEEKDAYS[_strip_accents(wm.group("wl"))]
            days_ahead = (target - now.weekday()) % 7
            if days_ahead == 0:
                days_ahead = 7 if (not has_time or wm.group("next")) else 0
            elif wm.group("next"):
                days_ahead += 7
            date_node = (now + timedelta(days=days_ahead)).replace(tzinfo=now.tzinfo)
    if date_node is None:
        dwm = _DAY_WORD_RE.search(text)
        if dwm:
            matched_spans.append(dwm.span())
            word = _strip_accents(dwm.group("day"))
            offset = {"hoy": 0, "manana": 1, "pasado manana": 2}[word]
            date_node = (now + timedelta(days=offset)).replace(tzinfo=now.tzinfo)

    if date_node is not None and hour_val is not None:
        due = date_node.replace(hour=min(hour_val, 23) % 24 if hour_val < 24 else 0,
                                minute=minute_val, second=0, microsecond=0)
        has_time = True
    elif date_node is not None:
        due = date_node.replace(hour=0, minute=0, second=0, microsecond=0)
    elif hour_val is not None and not due:
        candidate = now.replace(hour=min(hour_val, 23), minute=minute_val,
                                second=0, microsecond=0)
        if candidate <= now:
            candidate += timedelta(days=1)
        due = candidate
        has_time = True

    if due is None:
        return DueDate(None, None, False, ""), text

    # ---- cleaned text -------------------------------------------------------
    cleaned = text
    for start, end in sorted(matched_spans, reverse=True):
        cleaned = cleaned[:start] + " " + cleaned[end:]
    # tidy connectors left behind by the removals
    cleaned = re.sub(r"\b(?:para|estimados?)\b\s*$|^el\b", "", cleaned)
    cleaned = re.sub(r"\s+(?:de|para)\s+(?:las|los|a|el|la)\b.*$", "", cleaned)
    cleaned = re.sub(r"\b(?:el|de)\s*$", "", cleaned)
    cleaned = re.sub(r"\bpara\s+", " ", cleaned)
    cleaned = re.sub(r"\s+a\s+las?\s*$", "", cleaned)
    cleaned = re.sub(r"[\s,;.:-]+", " ", cleaned).strip(" ,;:.-")
    cleaned = re.sub(r"(^|\s)(?:al?|la|las|el)\s+$", "", cleaned)

    display = _display(due, has_time, now)
    iso_utc = due.astimezone(dt_timezone.utc)
    return (DueDate(iso_utc.isoformat().replace("+00:00", "Z"),
                    due, has_time, display),
            cleaned)
