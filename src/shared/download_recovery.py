"""Atomic queue snapshots and transfer checkpoint ownership for both frontends."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
from datetime import datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from uuid import uuid4

from src.shared.download_options import filename_component
from src.shared.file_io import atomic_write, private_backup
from src.shared.media import VideoObject, normalize_quality
from src.shared.provider_routing import ContentKind, route_url
from src.shared.public_media import guest_account_url, persistence_snapshot, restricted_host

# Only persist fields needed to resume. New provider/session fields are private by default.
SAVED_FIELDS = (
    "identifier", "url", "video_id", "title", "author", "length", "tags", "qualities",
    "selected_quality", "index", "origin_iterator_url", "origin_iterator_name",
    "is_hls", "missing_segments", "is_from_account", "provider_restricted",
    "export_destination", "sha256", "file_fingerprint", "pending_template", "pending_directory",
)


def valid_job_id(value: object) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value) is not None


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
    if isinstance(etag, str) and re.fullmatch(r'"[!#-~]*"', etag):
        return True
    modified = saved.get("last_modified")
    if not isinstance(modified, str) or not modified.isprintable():
        return False
    try:
        return parsedate_to_datetime(modified).tzinfo is not None
    except (ValueError, OverflowError):
        return False


def new_checkpoint_session(directory: Path) -> None:
    """Retire signed media links on explicit sign-out without deleting partial files."""
    directory.mkdir(parents=True, exist_ok=True)
    atomic_write(directory / ".session", uuid4().hex.encode("ascii"))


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

    # Cleanup pairs a retired video with its RAW state by basename.
    raw_suffix = ".raw-state.json"
    retired = output.name
    budget = 255 - len(suffix) - len(raw_suffix)
    if len(retired.encode("utf-8")) > budget:
        retired = filename_component(retired, max_bytes=budget)
    raw_state = Path(f"{output}{raw_suffix}")
    if raw_state.is_file():
        for path, name in ((output, retired), (raw_state, retired + raw_suffix)):
            if path.exists():
                path.rename(path.with_name(name + suffix))
    if checkpoint.exists() or segments.exists():
        temporary = Path(f"{output}.tmp")
        for path in (temporary, segments, checkpoint):
            if path.exists():
                name = retired + ".tmp" if path == temporary else path.name
                path.rename(path.with_name(name + suffix))
    marker.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(marker, fingerprint.encode("ascii"))
    return fingerprint


def discard_changed_hls_quality(checkpoint: Path, segments: Path, quality: str) -> bool:
    """Never label cached segments from one resolution as a different selection."""
    if not checkpoint.is_file():
        return False
    try:
        saved_quality = json.loads(checkpoint.read_text())["quality"]
    except (OSError, ValueError, KeyError, TypeError):
        return False  # The native downloader handles an unreadable checkpoint.
    try:
        if normalize_quality(saved_quality) == normalize_quality(quality):
            return False
    except (ValueError, TypeError):
        if saved_quality == quality:
            return False
    if segments.exists():
        shutil.rmtree(segments)
    checkpoint.unlink()
    return True


def queue_snapshot(video: VideoObject, progress: float = 0, *, status: str = "cancelled") -> dict:
    """Detach mutable metadata before handing the snapshot to a worker."""
    video = persistence_snapshot(video)
    record = {name: getattr(video, name) for name in SAVED_FIELDS}
    record["publish_date"] = video.publish_date.isoformat() if video.publish_date else None
    record["output_path"] = video.output_path
    # Legacy rows can have a checkpoint even at zero percent.
    record["status"] = "pending" if status == "pending" and not progress else "cancelled"
    record["progress"] = int(progress)
    return record


def resolve_snapshot(record: dict) -> dict:
    """Resolve the destination off the GUI thread for queue saves."""
    output = record["output_path"]
    return dict(record, output_path=str(Path(output).resolve()) if output else None)


def queue_record(video: VideoObject, progress: float = 0, *, status: str = "cancelled") -> dict:
    return resolve_snapshot(queue_snapshot(video, progress, status=status))


def _read_row(saved: dict, identifiers: set[str]) -> tuple[VideoObject, int]:
    if not isinstance(saved, dict):
        raise ValueError("Invalid saved download row")
    identifier = saved.get("identifier")
    if not valid_job_id(identifier) or identifier in identifiers:
        raise ValueError("Invalid or duplicate saved download identifier")
    for field in ("url", "title", "author", "video_id"):
        if not isinstance(saved.get(field), str):
            raise ValueError(f"Invalid saved {field}")
    for field in ("is_from_account", "provider_restricted"):
        if not isinstance(saved.get(field, False), bool):
            raise ValueError(f"Invalid saved {field}")
    for field in ("length", "index"):
        if saved.get(field) is not None and (type(saved[field]) is not int or saved[field] < 0):
            raise ValueError(f"Invalid saved {field}")
    for field in ("pending_template", "pending_directory", "origin_iterator_url", "origin_iterator_name",
                  "export_destination", "sha256"):
        if saved.get(field) is not None and not isinstance(saved[field], str):
            raise ValueError(f"Invalid saved {field}")
    if saved.get("is_hls") is not None and not isinstance(saved["is_hls"], bool):
        raise ValueError("Invalid saved media type")
    missing = saved.get("missing_segments")
    if missing is not None and (not isinstance(missing, list) or
                                any(type(index) is not int or index < 0 for index in missing)):
        raise ValueError("Invalid saved missing segments")
    if saved.get("file_fingerprint") is not None and not isinstance(saved["file_fingerprint"], dict):
        raise ValueError("Invalid saved fingerprint")
    if not isinstance(saved.get("qualities"), list):
        raise ValueError("Invalid saved qualities")
    if saved.get("tags") is not None and (
        not isinstance(saved["tags"], list) or not all(isinstance(tag, str) for tag in saved["tags"])
    ):
        raise ValueError("Invalid saved tags")
    url = guest_account_url(saved["url"]) if saved.get("is_from_account") else saved["url"]
    is_restricted = restricted_host(url)
    if not is_restricted and route_url(url).kind != ContentKind.VIDEO:
        raise ValueError("Saved queue contains an unsupported video URL")
    values = {name: saved[name] for name in SAVED_FIELDS if name in saved}
    values["url"] = url
    values["qualities"] = [normalize_quality(q) for q in saved["qualities"]]
    selection = saved.get("selected_quality")
    if selection not in (None, "", "best", "half", "worst"):
        values["selected_quality"] = str(normalize_quality(selection))
    if is_restricted:
        values["provider_restricted"] = True
    values["publish_date"] = datetime.fromisoformat(saved["publish_date"]) if saved.get("publish_date") else None
    pending = values.get("pending_template")
    destination = saved.get("pending_directory" if pending else "output_path")
    if not isinstance(destination, str) or not destination.strip() or "\0" in destination:
        raise ValueError("Invalid download destination")
    if pending and (not isinstance(pending, str) or saved.get("output_path") or saved.get("is_from_account")):
        raise ValueError("Invalid unresolved download row")
    values["output_path"] = None if pending else Path(destination)
    values["thumbnail_url"] = ""
    progress = int(saved.get("progress", 0))
    values["status"] = "pending" if saved.get("status") == "pending" and not progress else "cancelled"
    return VideoObject(**values), max(0, min(99, progress))


def read_queue(path: Path, *, rejected: list[int] | None = None) -> list[tuple[VideoObject, int]]:
    """Strict by default. Recovery can collect invalid row numbers and keep valid entries."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return []
    payload = json.loads(text)
    if (not isinstance(payload, dict) or type(payload.get("schema")) is not int or payload["schema"] != 1
            or not isinstance(payload.get("rows"), list)):
        raise ValueError("Unsupported saved download queue")
    rows, identifiers = [], set()
    for number, saved in enumerate(payload["rows"], 1):
        try:
            row = _read_row(saved, identifiers)
        except (ValueError, KeyError, TypeError, OverflowError) as error:
            if rejected is None:
                raise ValueError(f"Invalid download queue row {number}") from error
            rejected.append(number)
            continue
        identifiers.add(saved["identifier"])
        rows.append(row)
    return rows


preserve_queue = private_backup


def write_queue(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=".queue-", dir=path.parent, text=True)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump({"schema": 1, "rows": rows}, stream, ensure_ascii=False, allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def partial_marker(checkpoint: Path) -> Path:
    return checkpoint.with_name(checkpoint.name + ".partial")


def _partial_identity(output: Path, url: str) -> dict:
    from .file_integrity import file_fingerprint

    return {"source": hashlib.sha256(url.encode()).hexdigest(),
            "output": str(output.resolve()), "file": file_fingerprint(output)}


def owns_partial(output: Path, checkpoint: Path, url: str) -> bool:
    """A paused queue entry or a matching filename alone never authorizes deletion."""
    try:
        saved = json.loads(partial_marker(checkpoint).read_bytes())
        return not output.is_symlink() and saved == _partial_identity(output, url)
    except (OSError, ValueError):
        return False


def check_destination(output: Path, checkpoint: Path, url: str) -> None:
    """Reject ambiguous output before the provider can truncate or move it."""
    if output.is_symlink() or (output.exists() and not output.is_file()):
        raise ValueError("The download destination must be a regular file")
    if partial_marker(checkpoint).exists() and output.exists() and not owns_partial(output, checkpoint, url):
        raise ValueError("The partial file changed or belongs to a different source. Choose another destination.")


def remember_partial(output: Path, checkpoint: Path, url: str) -> None:
    """Capture the file after the provider's writers have stopped."""
    if output.is_file() and not output.is_symlink():
        atomic_write(partial_marker(checkpoint), json.dumps(_partial_identity(output, url)).encode())


def clear_transfer_files(output: Path, checkpoint: Path, segments: Path, *, partial_url: str | None = None) -> bool:
    """Remove recovery files after success, or purge only a verified partial on cancellation."""
    raw = Path(f"{output}.raw-state.json")
    marker = partial_marker(checkpoint)
    if partial_url is not None and output.is_symlink():
        return False
    if partial_url is not None and output.exists():
        if owns_partial(output, checkpoint, partial_url):
            output.unlink()
        elif marker.exists() or raw.exists():
            # Legacy, edited or replaced files must keep their incomplete status.
            return False
    # Only HLS assembly owns the sibling .tmp, never a RAW transfer.
    if checkpoint.is_file() or segments.is_dir():
        Path(f"{output}.tmp").unlink(missing_ok=True)
    if raw.is_file():
        Path(f"{raw}.tmp").unlink(missing_ok=True)
    for path in (checkpoint, public_checkpoint_marker(checkpoint), marker, Path(f"{checkpoint}.tmp"), raw):
        path.unlink(missing_ok=True)
    if segments.exists():
        shutil.rmtree(segments)
    return True
