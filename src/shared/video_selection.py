"""Translate editor drafts to the existing VideoFilters wire format."""
import re
from datetime import date, datetime

from src.shared.media import VideoFilters

TEXT_FIELDS = {"title": "title_regex", "author": "author_regex", "tags": "tags_regex"}
BOUNDS = {"duration": ("duration_minimum", "duration_maximum"),
          "quality": ("quality_minimum", "quality_maximum"),
          "date": ("published_after", "published_before"), "scope": ("start_index", "end_index")}
QUALITIES = ("144p", "240p", "360p", "480p", "720p", "1080p", "1440p", "4k")


def from_filters(values):
    """Existing wire patterns are always regex, even if they look literal."""
    rows = {}
    for field, key in TEXT_FIELDS.items():
        if values.get(key):
            rows[field] = {"op": "regex", "regex": values[key]}
    for field, (low, high) in BOUNDS.items():
        a, b = values.get(low), values.get(high)
        if field == "scope":
            a, b = a or None, b or None
        if a is None and b is None:
            continue
        op = "between"
        if field != "scope":
            if a is None:
                op = "max"
            elif b is None:
                op = "min"
        rows[field] = {"op": op, "lo": display_bound(field, a), "hi": display_bound(field, b)}
    return rows


def display_bound(field, value):
    if value is None:
        return ""
    if field == "quality":
        height = VideoFilters.quality_value(value)
        return "4k" if height == 2160 else f"{height}p"
    if field == "date":
        try:
            return datetime.fromisoformat(value).date().isoformat()
        except ValueError:
            pass  # Keep a malformed draft visible for correction.
    return str(value)


def bound(field, value):
    if not value:
        raise ValueError("required")
    if field == "quality":
        if value not in QUALITIES:
            raise ValueError("quality")
        return value
    if field == "date":
        try:
            if date.fromisoformat(value).isoformat() == value:
                return value
        except ValueError:
            pass
        raise ValueError("date")
    limit = 1000000 if field == "scope" else 9999
    minimum = 1 if field == "scope" else 0
    if not re.fullmatch(r"[0-9]{1,7}", value) or not minimum <= int(value) <= limit:
        raise ValueError(field)
    return int(value)


def text_pattern(row):
    op = row["op"]
    text = row.get("regex" if op == "regex" else "literal", "")
    if not text:
        raise ValueError("required")
    if op == "regex":
        re.compile(text, re.IGNORECASE)
        return text
    anchors = {"contains": ("", ""), "starts": (r"\A", ""),
               "ends": ("", r"\Z"), "exact": (r"\A", r"\Z")}
    prefix, suffix = anchors[op]
    return prefix + re.escape(text) + suffix


def range_values(field, row):
    low, high = BOUNDS[field]
    op = row["op"]
    if op not in ("min", "max", "between"):
        raise ValueError("invalid")
    values = {}
    for mode, name, key in (("min", "lo", low), ("max", "hi", high)):
        raw = row.get(name, "")
        if field == "scope" and not raw:
            continue
        if op in (mode, "between"):
            values[key] = bound(field, raw)
    if not values:
        raise ValueError("required")
    if low in values and high in values:
        a, b = values[low], values[high]
        if field == "quality":
            a, b = VideoFilters.quality_value(a), VideoFilters.quality_value(b)
        if a > b:
            raise ValueError("order")
    return values


def compile_selection(rows):
    values, errors = {}, {}
    for field, row in rows.items():
        try:
            if field in TEXT_FIELDS:
                values[TEXT_FIELDS[field]] = text_pattern(row)
            else:
                values.update(range_values(field, row))
        except (re.error, OverflowError, RecursionError):
            errors[field] = "regex"
        except ValueError as exc:
            errors[field] = str(exc)
        except (KeyError, TypeError):
            errors[field] = "invalid"
    if not errors:
        VideoFilters(**values).validate()
    return {"filters": {} if errors else values, "errors": errors}
