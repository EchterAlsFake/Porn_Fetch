"""Atomic desktop queue snapshots. Native objects, cookies and sessions are excluded."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
from dataclasses import fields
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from src.shared.media import VideoObject
from src.shared.provider_routing import ContentKind, route_url
from src.shared.public_media import guest_account_url, restricted_host

SAVED_FIELDS = {field.name for field in fields(VideoObject)} - {"source_video", "thumbnail_data", "thumbnail_url", "library_metadata"}


def public_checkpoint_marker(checkpoint: Path) -> Path:
    return checkpoint.with_name(f"{checkpoint.name}.public")


def has_range_validator(state: Path) -> bool:
    """Only reuse a paused URL if the downloader can send If-Range."""
    try:
        saved = json.loads(state.read_text())
    except (OSError, ValueError):
        return False
    if not isinstance(saved, dict):
        return False
    etag = saved.get("etag")
    return bool(saved.get("last_modified")) or (
        isinstance(etag, str) and etag.startswith('"') and etag.endswith('"') and len(etag) >= 2
    )


def new_checkpoint_session(directory: Path) -> None:
    """Retire signed media links on explicit sign-out without deleting partial files."""
    from src.shared.library_export import _atomic_write

    directory.mkdir(parents=True, exist_ok=True)
    _atomic_write(directory / ".session", uuid4().hex.encode("ascii"))


def prepare_public_checkpoint(output: Path, checkpoint: Path, segments: Path, url: str, quality: str,
                              scope: str = "") -> str:
    """Keep resumes tied to a guest download of this item and quality."""
    marker = public_checkpoint_marker(checkpoint)
    revision = checkpoint.parent / ".session"
    try:
        generation = revision.read_text(encoding="ascii")
    except FileNotFoundError:
        generation = ""
    fingerprint = hashlib.sha256(json.dumps([str(output.resolve()), url, quality, scope, generation]).encode()).hexdigest()
    if marker.is_file() and marker.read_text(encoding="ascii", errors="replace") == fingerprint:
        return fingerprint

    # Move aside legacy state and partial bytes. The native HLS downloader can
    # otherwise use saved segment URLs without fetching the current manifest.
    suffix = f".unverified-{uuid4().hex}"
    raw_state = Path(f"{output}.raw-state.json")
    if raw_state.is_file():
        for path in (output, raw_state):
            if path.exists():
                path.rename(path.with_name(path.name + suffix))
    if checkpoint.exists() or segments.exists():
        for path in (Path(f"{output}.tmp"), segments, checkpoint):
            if path.exists():
                path.rename(path.with_name(path.name + suffix))
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(fingerprint, encoding="ascii")
    return fingerprint


def discard_changed_hls_quality(checkpoint: Path, segments: Path, quality: str) -> bool:
    """Never label cached segments from one resolution as a different selection."""
    if not checkpoint.is_file():
        return False
    try:
        saved_quality = json.loads(checkpoint.read_text())["quality"]
    except (OSError, ValueError, KeyError, TypeError):
        return False  # The native downloader handles an unreadable checkpoint.
    if str(saved_quality) == str(quality):
        return False
    if segments.exists():
        shutil.rmtree(segments)
    checkpoint.unlink()
    return True


def queue_record(video: VideoObject, progress: int = 0, *, status: str = 'cancelled') -> dict:
    record = {name: getattr(video, name) for name in SAVED_FIELDS}
    if video.is_from_account:
        record["url"] = guest_account_url(video.url)
    record["publish_date"] = video.publish_date.isoformat() if video.publish_date else None
    record["output_path"] = str(Path(video.output_path).resolve()) if video.output_path else None
    # Only an explicitly unstarted row is safe to treat as new. Legacy rows
    # may have a checkpoint even at zero percent.
    record["status"] = "pending" if status == "pending" and not progress else "cancelled"
    record["progress"] = int(progress)
    return record


def read_queue(path: Path) -> list[tuple[VideoObject, int]]:
    if not path.exists():
        return []
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or payload.get("schema") != 1 or not isinstance(payload.get("rows"), list):
        raise ValueError("Unsupported saved download queue")
    rows, identifiers = [], set()
    for saved in payload["rows"]:
        if not isinstance(saved, dict):
            raise ValueError("Invalid saved download row")
        identifier = saved.get("identifier")
        if (not isinstance(identifier, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", identifier)
                or identifier in identifiers):
            raise ValueError("Invalid or duplicate saved download identifier")
        url = guest_account_url(saved["url"]) if saved.get("is_from_account") else saved["url"]
        is_restricted = restricted_host(url)
        if not is_restricted and route_url(url).kind != ContentKind.VIDEO:
            raise ValueError("Saved queue contains an unsupported video URL")
        values = {name: saved[name] for name in SAVED_FIELDS if name in saved}
        values["url"] = url
        if is_restricted:
            values["provider_restricted"] = True
        values["publish_date"] = datetime.fromisoformat(saved["publish_date"]) if saved.get("publish_date") else None
        values["output_path"] = Path(saved["output_path"])
        values["thumbnail_url"] = ""
        values["source_video"] = None
        values["status"] = "pending" if saved.get("status") == "pending" and not saved.get("progress") else "cancelled"
        rows.append((VideoObject(**values), max(0, min(99, int(saved.get("progress", 0))))))
        identifiers.add(identifier)
    return rows


def write_queue(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=".queue-", dir=path.parent, text=True)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump({"schema": 1, "rows": rows}, stream, ensure_ascii=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)
