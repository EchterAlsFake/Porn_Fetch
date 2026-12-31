"""Pure provider value normalization shared by frontend adapters."""
from __future__ import annotations

import math
import re
from datetime import UTC, datetime, timedelta

from dateutil.relativedelta import relativedelta

_RELATIVE_RE = re.compile(r"(\d+)\s*(second|minute|hour|day|week|month|year)s?\s+ago", re.I)
_DATE_FORMATS = ("%B %d, %Y", "%b %d, %Y", "%a, %d %b %Y %H:%M:%S %z", "%d.%m.%Y")


def absolute_date(value: object) -> datetime | None:
    """Preserve the provider's calendar date and offset for library exports."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(value, UTC)
        except (ValueError, OverflowError, OSError):
            return None
    if isinstance(value, datetime):
        return value
    text = re.sub(r"^published\s+on\s+", "", str(value).strip(), flags=re.I)
    if not text or not any(c.isdigit() for c in text):
        return None
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        pass
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def parse_publish_date(value: object) -> datetime | None:
    """Normalize absolute or relative listing timestamps to UTC."""
    try:
        if isinstance(value, str) and (match := _RELATIVE_RE.fullmatch(value.strip())):
            count, unit = int(match[1]), match[2].lower() + "s"
            delta = (relativedelta(**{unit: count}) if unit in {"months", "years"}
                     else timedelta(**{unit: count}))
            return datetime.now(UTC) - delta
        parsed = absolute_date(value)
        if parsed is None:
            return None
        return parsed.astimezone(UTC) if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    except (ValueError, OverflowError):
        return None


_SECONDS_SOURCES = frozenset({
    "pornhub", "phub", "eporner", "xhamster", "spankbang", "youporn", "beeg",
    "redtube", "tube8", "thumbzilla", "xfreehd", "empflix", "tnaflix", "porn",
    "porndoe", "pornhat", "redgifs", "bellesa", "youjizz",
})
_ISO_DURATION = re.compile(r"PT(?:(\d+(?:\.\d+)?)H)?(?:(\d+(?:\.\d+)?)M)?(?:(\d+(?:\.\d+)?)S)?", re.I)
_CLOCK_DURATION = re.compile(r"(?:(\d+):)?(\d+):(\d{1,2})")
_UNIT_DURATION = re.compile(
    r"(?:(\d+(?:\.\d+)?)\s*(?:hours?|hrs?|h)\s*)?"
    r"(?:(\d+(?:\.\d+)?)\s*(?:minutes?|mins?|m)\s*)?"
    r"(?:(\d+(?:\.\d+)?)\s*(?:seconds?|secs?|s))?", re.I,
)


def parse_duration_seconds(raw: object, video_source: str | None = None, *, precise: bool = False) -> float | None:
    """Read provider durations, retaining fractional seconds when available.

    Bare numbers from minute-based providers and minute-only display labels
    are useful for filtering but do not establish an exact library runtime.
    """
    if raw is None or isinstance(raw, bool):
        return None
    text = raw.strip() if isinstance(raw, str) else ""
    if isinstance(raw, (int, float)) or re.fullmatch(r"\d+(?:\.\d+)?", text):
        try:
            seconds = float(raw if isinstance(raw, (int, float)) else text)
        except OverflowError:
            return None
        if (video_source or "").casefold() not in _SECONDS_SOURCES:
            if precise:
                return None
            seconds *= 60
    elif text:
        match = _CLOCK_DURATION.fullmatch(text)
        if match:
            hours, minutes, seconds_part = match.groups()
            if float(seconds_part) >= 60 or (hours is not None and float(minutes) >= 60):
                return None
        else:
            match = _ISO_DURATION.fullmatch(text)
            if not match:
                match = _UNIT_DURATION.fullmatch(text)
                if precise and match and not match[3]:
                    return None
            if not match or not any(match.groups()):
                return None
        seconds = sum(float(part or 0) * scale for part, scale in zip(match.groups(), (3600, 60, 1)))
    else:
        return None

    if not math.isfinite(seconds) or seconds < 0 or (precise and not 0 < seconds < 864000):
        return None
    return seconds


def parse_length(length: str | int | float | None, video_source: str | None = None) -> int | None:
    """Round to display minutes, keeping positive durations at one minute or more."""
    seconds = parse_duration_seconds(length, video_source)
    if seconds is None:
        return None
    return max(1, round(seconds / 60)) if seconds else 0
