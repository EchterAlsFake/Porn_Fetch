"""One-time, read-only import of the former Peewee history into PocketBase."""
from __future__ import annotations

import json
import logging
import math
import sqlite3
import threading
from contextlib import closing
from datetime import datetime
from itertools import batched
from pathlib import Path
from typing import Any

from src.shared.file_io import atomic_write, run_worker
from src.shared.provider_parsing import absolute_date
from src.shared.public_media import guest_account_url, page_url_parts

from .client import PocketBaseClient
from .constants import ORIGIN_COLLECTION, VIDEO_COLLECTION
from .creators import CreatorRepository, record_id
from .errors import PocketBaseError
from .transfer import batch, request

logger = logging.getLogger(__name__)


def _format_date(value: Any) -> str:
    if isinstance(value, datetime):
        if value.tzinfo:
            return value.astimezone().isoformat(timespec="milliseconds")
        return value.isoformat(timespec="milliseconds")
    return str(value) if value else ""


def _load_json(value: Any) -> list:
    """Peewee stored these list fields as JSON text, sometimes as UTF-8 bytes."""
    try:
        if isinstance(value, (str, bytes)):
            value = json.loads(value)
        if isinstance(value, list) and all(type(item) in (str, int, float) for item in value):
            # Reject non-finite numbers and unpaired surrogates before sending a batch.
            json.dumps(value, allow_nan=False, ensure_ascii=False).encode()
            return value
    except (ValueError, RecursionError):
        pass
    return []


def _text(value: Any) -> str:
    return str(value) if isinstance(value, (str, int, float)) else ""


def _flag(value: Any) -> bool:
    return value == 1 or _text(value).strip().lower() in {"1", "true", "yes", "on"}


def _size(value: Any) -> float:
    try:
        number = float(value)
    except (ValueError, TypeError, OverflowError):
        return 0
    return number if math.isfinite(number) and number > 0 else 0


def _account_url(raw: str) -> str:
    try:
        page_url_parts(raw)
        return guest_account_url(raw)
    except ValueError:
        return ""


def _video(record: dict) -> dict:
    row = {field: _text(record.get(field)) for field in (
        "url", "title", "video_id", "author", "length", "thumbnail_url", "status",
        "identifier", "output_path", "selected_quality", "origin_iterator_url",
    )}
    row["url"] = row["url"].strip()
    row["origin_iterator_url"] = row["origin_iterator_url"].strip()
    account = _flag(record.get("is_from_account"))
    if account:
        raw = row["url"]
        row["url"] = _account_url(raw)
        for key in ("video_id", "identifier", "title"):
            if row[key].strip() == raw:
                row[key] = row["url"]
        row["thumbnail_url"] = ""
    return {
        **row,
        "is_from_account": account,
        "is_hls": _flag(record.get("is_hls")),
        "file_size_mb": _size(record.get("file_size_mb")),
        "publish_date": _format_date(absolute_date(record.get("publish_date"))),
        "downloaded_at": _format_date(absolute_date(record.get("downloaded_at"))),
        "tags": _load_json(record.get("tags_json")),
        "qualities": _load_json(record.get("qualities_json")),
        "missing_segments": _load_json(record.get("missing_segments")),
    }


def _read_legacy_sqlite(path: Path, stop: threading.Event | None = None) -> tuple[list[dict], list[dict]]:
    """Read both tables from one snapshot. An unknown schema is not an empty import."""
    with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as connection:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA trusted_schema=OFF")
        connection.execute("BEGIN")
        tables = {row[0].lower() for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {"originiterator", "videorecord"} <= tables:
            raise sqlite3.DatabaseError("Unrecognized legacy history tables")
        sources = list(connection.execute("SELECT url, name FROM originiterator"))
        cursor = connection.execute("SELECT * FROM videorecord")
        if "url" not in {column[0] for column in cursor.description}:
            raise sqlite3.DatabaseError("Missing legacy video URL column")
        videos = []
        account_sources = {}
        for record in cursor:
            if stop is not None and stop.is_set():
                raise InterruptedError("History import cancelled")
            video = _video(dict(record))
            source = video["origin_iterator_url"]
            if video["is_from_account"] and source.lower().startswith(("https://", "http://")):
                account_sources[source] = _account_url(source)
            videos.append(video)

    origins = []
    for row in sources:
        url = _text(row["url"]).strip()
        name = _text(row["name"]).strip()
        clean = account_sources.get(url, url)
        origins.append({"url": clean, "name": clean if name == url else name or "Unknown Source"})
    for video in videos:
        source = video["origin_iterator_url"]
        video["origin_iterator_url"] = account_sources.get(source, source)
    return origins, videos


def _missing_records(origins, videos, origin_ids, known):
    """Generate inserts in dependency order, including relations within the same batch."""
    for origin in origins:
        url = origin["url"]
        if url and url not in origin_ids:
            origin_ids[url] = record_id(ORIGIN_COLLECTION, url)
            yield request("POST", ORIGIN_COLLECTION, body=dict(origin, id=origin_ids[url]))
    for video in videos:
        if not video["url"] or video["url"] in known:
            continue
        known.add(video["url"])
        video["origin_iterator"] = origin_ids.get(video["origin_iterator_url"], "")
        yield request("POST", VIDEO_COLLECTION, body=video)


async def import_legacy_sqlite(client: PocketBaseClient, path: Path, directory: Path) -> None:
    """Resume by URL without replacing newer PocketBase records or their checksums."""
    marker = directory / ".sqlite_import_complete"
    if marker.exists() or not path.is_file():
        return
    stop = threading.Event()
    try:
        origins, videos = await run_worker(_read_legacy_sqlite, path, stop, on_cancel=stop.set)
        repo = CreatorRepository(client)
        origin_ids = {row["url"]: row["id"] async for row in repo.all(ORIGIN_COLLECTION, fields="id,url")}
        known = {row["url"] async for row in repo.all(VIDEO_COLLECTION, fields="id,url")}
        before = len(known)
        for group in batched(_missing_records(origins, videos, origin_ids, known), 500):
            await batch(repo, list(group))
        added = len(known) - before
        if any(not row["url"] for rows in (origins, videos) for row in rows):
            logger.warning("Skipped legacy history rows without usable URLs. Will retry on next startup.")
            return
        await run_worker(atomic_write, marker, f"Imported {added} video records\n".encode(), durable=True)
    except (sqlite3.Error, OSError, ValueError, PocketBaseError) as error:
        # Legacy data is optional. Leave the marker absent so a repaired file can be retried.
        logger.warning("Legacy history import incomplete (%s). Will retry on next startup.", type(error).__name__)
        return
    logger.info("Imported %d legacy SQLite video records into PocketBase", added)
