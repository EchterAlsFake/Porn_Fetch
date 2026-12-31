"""CLI pause persistence and download lifecycle. The controller runs on the event loop."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import StrEnum
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qsl, urlencode, urlsplit

from src.shared.creator_urls import source_url
from src.shared.download_recovery import clear_transfer_files, partial_marker, preserve_queue
from src.shared.file_io import atomic_write
from src.shared.paths import data_dir

logger = logging.getLogger(__name__)


class DownloadState(StrEnum):
    PENDING = "pending"
    DOWNLOADING = "downloading"
    PAUSED = "paused"
    CANCELLED = "cancelled"
    COMPLETED = "completed"
    FAILED = "failed"


def get_resume_paths(target: str | Path, *, state_directory: Path | None = None) -> tuple[Path, Path]:
    """Return HLS persistence paths, optionally under an isolated state root."""
    key = hashlib.sha256(str(Path(target).resolve()).encode()).hexdigest()[:20]
    resume = (state_directory if state_directory is not None else data_dir()) / "resume"
    state_path = resume / "states" / key
    segment_dir = resume / "segments" / key
    return state_path, segment_dir


def has_resume_state(target: str | Path, *, state_directory: Path | None = None) -> bool:
    """Return whether HLS segments/state or a RAW checkpoint exist for *target*."""
    state_path, segment_dir = get_resume_paths(target, state_directory=state_directory)
    if state_path.exists() or partial_marker(state_path).exists():
        return True
    if Path(f"{target}.raw-state.json").exists():
        return True
    if segment_dir.exists() and any(segment_dir.iterdir()):
        return True
    return False


def clear_resume_state(
    target: str | Path, *, state_directory: Path | None = None, partial_url: str = "", completed: bool = False,
) -> bool:
    """Retain recovery evidence when an existing output cannot be safely purged."""
    checkpoint, segments = get_resume_paths(target, state_directory=state_directory)
    try:
        return clear_transfer_files(Path(target), checkpoint, segments, partial_url=None if completed else partial_url)
    except OSError:
        logger.warning("Could not clear all temporary download files", exc_info=True)
        return False


def matches_job(item, url, target, kind):
    return (valid_paused_job(item) and item["url"] == url and item.get("kind", "video") == kind
            and Path(item["target"]).resolve() == Path(target).resolve())


def valid_paused_job(item: Any) -> bool:
    """Reject unusable jobs without removing them when updating other entries."""
    if not isinstance(item, dict):
        return False
    for field in ("url", "target"):
        value = item.get(field)
        if not isinstance(value, str) or not value.strip() or "\0" in value:
            return False
    return (item.get("kind", "video") in ("video", "gallery")
            and isinstance(item.get("quality", "best"), (str, int)))


def paused_origin(value: object) -> str:
    """Keep only public listing identities, without session or tracking parameters."""
    if not isinstance(value, str) or not value:
        return ""
    try:
        parts = urlsplit(value)
        query = [(k, v) for k, v in parse_qsl(parts.query) if k in {"playlist_id", "id"}]
        return source_url(parts._replace(query=urlencode(query), fragment="").geturl())
    except ValueError:
        return ""  # Optional history metadata must never block pause or resume.


class PausedStore:
    """Persist and track paused download jobs to allow later resumption."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or (data_dir() / "paused_downloads.json")

    def load(self, *, updating=False) -> list[dict[str, Any]]:
        try:
            data = json.loads(self.path.read_bytes())
            if isinstance(data, list):
                return data
        except FileNotFoundError:
            return []
        except (ValueError, UnicodeError):
            pass
        except OSError:
            if updating:
                raise
            logger.warning("Could not read the paused downloads")
            return []
        if updating:
            preserve_queue(self.path)
        logger.warning("The paused downloads file is invalid")
        return []

    def load_valid(self) -> tuple[list[dict[str, Any]], int]:
        """Read resumable jobs and count invalid records without changing the saved queue."""
        saved = self.load()
        jobs = [job for job in saved if valid_paused_job(job)]
        return jobs, len(saved) - len(jobs)

    def save(self, items: list[dict[str, Any]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(self.path, json.dumps(items, indent=2).encode())

    def add(
        self,
        url: str,
        target: str | Path,
        title: str,
        quality: str | int,
        kind: str = "video",
        provider: str = "",
        *,
        origin_url: str = "",
    ) -> None:
        items = self.load(updating=True)
        resolved = str(Path(target).resolve())
        items = [
            i for i in items
            if not matches_job(i, url, resolved, kind)
        ]
        job = {
            "url": url,
            "target": resolved,
            "title": title,
            "quality": str(quality),
            "kind": kind,
            "provider": provider,
            "paused_at": datetime.now(timezone.utc).isoformat(),
        }
        if origin := paused_origin(origin_url):
            job["origin_url"] = origin
        items.append(job)
        self.save(items)

    def remove_job(self, url, target, kind="video") -> None:
        items = self.load()
        remaining = [item for item in items if not matches_job(item, url, target, kind)]
        if len(remaining) != len(items):
            self.save(remaining)

    def purge(self, item) -> bool:
        return self.purge_many([item]) == 0

    def purge_many(self, selected) -> int:
        """Only purge the exact rows confirmed by the user. Rewrite the queue once."""
        items = self.load(updating=True)
        counts = Counter(Path(row["target"]).resolve() for row in items if valid_paused_job(row))
        wanted = {(row["url"], row["target"], row.get("kind", "video")): row for row in selected}
        remaining = []
        removed = 0
        for item in items:
            if not valid_paused_job(item):
                remaining.append(item)
                continue
            url, target, kind = item["url"], item["target"], item.get("kind", "video")
            if wanted.get((url, target, kind)) != item or counts[Path(target).resolve()] != 1:
                remaining.append(item)
                continue
            if kind == "video" and not clear_resume_state(target, state_directory=self.path.parent, partial_url=url):
                remaining.append(item)
                continue
            removed += 1
        if removed:
            self.save(remaining)
        return len(wanted) - removed


class DownloadController:
    """Controls one job from its event loop."""

    def __init__(
        self,
        *,
        url: str | None = None,
        target: Path | str | None = None,
        title: str | None = None,
        quality: str | int | None = None,
        kind: str = "video",
        provider: str = "",
        origin_url: str = "",
        on_state_change: Callable[[DownloadState], None] | None = None,
        state_directory: Path | None = None,
    ) -> None:
        self.url = url
        self.target = Path(target) if target else None
        self.title = title or ""
        self.quality = quality
        self.kind = kind
        self.provider = provider
        self.origin_url = origin_url
        self.on_state_change = on_state_change
        self.state_directory = state_directory
        self.paused_store = PausedStore(
            state_directory / "paused_downloads.json" if state_directory is not None else None
        )
        self._download_running = False
        self._started = False
        self.cleanup_on_cancel = False

        self._state: DownloadState = DownloadState.PENDING
        self._stop_event: asyncio.Event = asyncio.Event()

    @property
    def stop_event(self) -> asyncio.Event:
        return self._stop_event

    @property
    def state(self) -> DownloadState:
        return self._state

    @property
    def is_paused(self) -> bool:
        return self._state == DownloadState.PAUSED

    @property
    def is_cancelled(self) -> bool:
        return self._state == DownloadState.CANCELLED

    @property
    def is_active(self) -> bool:
        return self._state in (DownloadState.PENDING, DownloadState.DOWNLOADING)

    def set_state(self, new_state: DownloadState) -> None:
        if self._state != new_state:
            self._state = new_state
            if self.on_state_change:
                self.on_state_change(new_state)

    def pause(self) -> None:
        """Pause downloading. The partial segments/data are preserved."""
        if self.state == DownloadState.COMPLETED:
            return
        self.set_state(DownloadState.PAUSED)
        self._stop_event.set()
        if self.url and self.target:
            self.paused_store.add(
                url=self.url,
                target=self.target,
                title=self.title or self.target.name,
                quality=self.quality or "best",
                kind=self.kind,
                provider=self.provider,
                origin_url=self.origin_url,
            )

    def pause_on_interrupt(self) -> bool:
        """Return whether a resumable job was saved, preserving the original interrupt."""
        try:
            self.pause()
            return bool(self.is_paused and self.url and self.target)
        except Exception:
            return False

    def cancel(self, cleanup: bool = False) -> None:
        """Only purge an unfinished transfer after the provider has stopped."""
        if self.state == DownloadState.COMPLETED:
            return
        self.cleanup_on_cancel = cleanup
        self.set_state(DownloadState.CANCELLED)
        self._stop_event.set()
        if not self._download_running:
            self.finish_cancel()

    def finish_cancel(self) -> None:
        if self.target is None:
            return
        if self.cleanup_on_cancel and self._started and self.kind == "video":
            if not clear_resume_state(self.target, state_directory=self.state_directory, partial_url=self.url or ""):
                logger.warning("Kept unverified partial files and recovery information")
                return
        self.paused_store.remove_job(self.url, self.target, self.kind)

    @contextmanager
    def transferring(self):
        self._started = self._download_running = True
        try:
            yield
        finally:
            self._download_running = False
            if self.is_cancelled:
                self.finish_cancel()

    def resume(self) -> None:
        """Reset the stop event to allow downloading to resume."""
        self._started = False
        self._stop_event = asyncio.Event()
        self.cleanup_on_cancel = False
        self.set_state(DownloadState.DOWNLOADING)


@dataclass(frozen=True, slots=True)
class DownloadOutcome:
    status: str
    path: Path | None  # An album can stop before its destination is known.
    missing_segments: tuple[int, ...] = ()
    skipped: bool = False
    metadata_written: bool = False
    export_warnings: tuple[str, ...] = ()


@contextmanager
def track_failures(controller: DownloadController | None):
    try:
        yield
    except (asyncio.CancelledError, KeyboardInterrupt):
        if controller and controller.is_active:
            controller.stop_event.set()
            controller.set_state(DownloadState.CANCELLED)
        raise
    except Exception:
        if controller and controller.is_active:
            controller.set_state(DownloadState.FAILED)
        raise
