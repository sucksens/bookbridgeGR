"""Fechas y horas locales del puente según la zona horaria de TZ (.env)."""
from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

UTC = timezone.utc
_OFFSET_RE = re.compile(r"^(?:UTC|GMT)?([+-])(\d{1,2})(?::?(\d{2}))?$", re.I)


@lru_cache(maxsize=32)
def _resolve(name: str):
    text = (name or "").strip()
    if not text or text.upper() in ("UTC", "Z", "GMT", "ETC/UTC", "ETC/GMT"):
        return UTC
    try:
        return ZoneInfo(text)
    except (ZoneInfoNotFoundError, ValueError):
        match = _OFFSET_RE.match(text)
        if match:
            sign = 1 if match.group(1) == "+" else -1
            hours = int(match.group(2))
            minutes = int(match.group(3) or 0)
            if hours <= 23 and minutes <= 59:
                return timezone(sign * timedelta(hours=hours, minutes=minutes))
        return UTC


def resolve_tz(name):
    """tzinfo para un nombre IANA; UTC si falta o no se reconoce."""
    return _resolve(str(name or ""))


def now_local(tz) -> datetime:
    return datetime.now(tz)


def parse_iso_datetime(value):
    """Convierte una fecha/hora ISO de Grimmory en datetime UTC; None si no vale."""
    if isinstance(value, datetime):
        return value.astimezone(UTC)
    text = str(value or "").strip()
    if not text:
        return None
    candidate = text
    if candidate.endswith(("Z", "z")):
        candidate = candidate[:-1] + "+00:00"
    for option in (candidate, candidate.replace(" ", "T", 1)):
        try:
            parsed = datetime.fromisoformat(option)
        except ValueError:
            continue
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        return parsed.astimezone(UTC)
    return None


def local_date_of(value, tz):
    """Fecha local (date) de una fecha ISO, fecha pura o datetime; None si no vale."""
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    text = str(value or "").strip()
    if not text:
        return None
    if len(text) == 10 and text[4] == "-" and text[7] == "-":
        try:
            return date.fromisoformat(text)
        except ValueError:
            return None
    parsed = parse_iso_datetime(text)
    return parsed.astimezone(tz).date() if parsed else None


def local_day_bounds_utc(day: date, tz):
    """Inicio y fin (exclusivo) del día local en UTC."""
    start = datetime.combine(day, time.min, tzinfo=tz)
    end = datetime.combine(day + timedelta(days=1), time.min, tzinfo=tz)
    return start.astimezone(UTC), end.astimezone(UTC)


def split_interval_minutes(start: datetime, end: datetime, tz):
    """Reparte [start, end) en tramos (fecha_local, segundos) cuando cruza medianoche."""
    if end <= start:
        return []
    start = start.astimezone(UTC)
    end = end.astimezone(UTC)
    out = []
    cursor = start
    while cursor < end:
        day = cursor.astimezone(tz).date()
        _day_start, next_midnight = local_day_bounds_utc(day, tz)
        segment_end = min(end, next_midnight)
        if segment_end <= cursor:
            break
        out.append((day, (segment_end - cursor).total_seconds()))
        cursor = segment_end
    return out
