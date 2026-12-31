"""Summarize the latest history record for each URL for both the GUI and CLI."""
from __future__ import annotations

import math
from collections import Counter
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

from .error_reporting import redact_log_text


def status_bucket(status: str | None) -> str:
    normalized = (status or "").strip().lower()
    if normalized in {"complete", "completed", "downloaded", "finished", "success", "successful"}:
        return "successful"
    if "fail" in normalized or "error" in normalized:
        return "failed"
    return "other"


def _recorded_size(value) -> float:
    try:
        size = float(value)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    return size if math.isfinite(size) and size > 0 else 0.0


def _source_name(name: str) -> str:
    # Old imports may have used a private URL as a display name.
    text = redact_log_text(" ".join(name.split()), hide_urls=True)
    return text if text and text != "[redacted]" else "Unknown Source"


def dashboard_stats(enabled: bool, origins: dict[str, dict], videos: Iterable[dict]) -> dict[str, Any]:
    by_id = {row["id"]: row for row in origins.values() if row.get("id")}
    sources = {}
    totals = {"successful": 0, "failed": 0, "other": 0}
    size = 0.0
    last_activity = None
    last_downloaded = ""
    for video in videos:
        bucket = status_bucket(video.get("status"))
        totals[bucket] += 1
        size += _recorded_size(video.get("file_size_mb"))
        # PocketBase dates use ISO 8601. Imported rows may have a different
        # offset or lack the UTC suffix. Keep the original value for callers.
        stamp = video.get("downloaded_at")
        if stamp:
            try:
                date = datetime.fromisoformat(stamp)
            except (TypeError, ValueError):
                pass
            else:
                if date.tzinfo is None:
                    date = date.replace(tzinfo=UTC)
                if last_activity is None or date > last_activity:
                    last_activity, last_downloaded = date, stamp

        # A display name is not an identifier. Recover legacy URL-only links
        # without sending those URLs to the dashboard or terminal.
        relation = video.get("origin_iterator") or ""
        url = video.get("origin_iterator_url") or ""
        origin = by_id.get(relation) or origins.get(url) or {}
        key = (origin.get("id") or relation, "" if origin.get("id") else url)
        if key not in sources:
            name = _source_name(origin.get("name") or "") if any(key) else "Direct downloads"
            sources[key] = {"name": name, "total": 0, "successful": 0, "failed": 0, "other": 0}
        sources[key]["total"] += 1
        sources[key][bucket] += 1

    # Disambiguate repeated names consistently across refreshes and retries.
    names = Counter(row["name"] for row in sources.values())
    numbers = Counter()
    for key in sorted(sources):
        row = sources[key]
        name = row["name"]
        if names[name] > 1:
            numbers[name] += 1
            row["name"] = f"{name} ({numbers[name]})"
    finished = totals["successful"] + totals["failed"]
    return {
        "enabled": enabled,
        "total": sum(totals.values()),
        **totals,
        "successRate": round(100 * totals["successful"] / finished) if finished else 0,
        "totalSizeMb": round(size, 1),
        "lastDownloaded": last_downloaded,
        "sources": sorted(sources.values(), key=lambda row: (-row["total"], row["name"].casefold())),
    }
