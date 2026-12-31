"""Ordered CLI tracking queues, stored independently of the optional GUI database."""
from __future__ import annotations

import json
import logging
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import NotRequired, TypedDict

from filelock import FileLock, Timeout

from src.shared.creator_urls import identity, source_url
from src.shared.file_io import atomic_write, private_backup
from src.shared.paths import data_dir
from src.shared.provider_routing import ContentKind, route_url

_LOG = logging.getLogger(__name__)
_MODES = ("videos", "uploads", "both")
_DATABASE = "model_database.json"


class ModelStoreError(ValueError):
    """A tracking error that can be shown without exposing private URLs."""


class ModelState(TypedDict):
    downloaded: list[str]
    pending: list[str]
    mode: NotRequired[str]


def _profile(url: str) -> str:
    if isinstance(url, str):
        try:
            return source_url(url)
        except ValueError:
            pass
    raise ModelStoreError("Enter a supported public profile or collection URL.")


def tracked_video(url: str) -> tuple[str, str]:
    """Return the public video identity and the URL to keep for downloads."""
    if isinstance(url, str):
        url = url.strip()
        try:
            route = route_url(url)
            if route.kind == ContentKind.VIDEO:
                return identity(route.provider, url), url
        except ValueError:
            pass
    raise ModelStoreError("A tracked item needs a supported public video URL.")


def _videos(urls: Iterable[str]) -> Iterator[tuple[str, str]]:
    if isinstance(urls, (str, bytes)):
        raise ModelStoreError("Expected a sequence of video URLs.")
    for url in urls:
        yield tracked_video(url)


def _unique_fields(pairs: list[tuple[str, object]]) -> dict:
    # json.loads otherwise silently discards earlier histories for a repeated key.
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate tracking database key")
    return result


@dataclass
class _Profile:
    # Each dict retains the first URL in discovery order for a provider identity.
    downloaded: dict[str, str] = field(default_factory=dict)
    pending: dict[str, str] = field(default_factory=dict)
    mode: str | None = None
    extra: dict = field(default_factory=dict)

    def snapshot(self) -> ModelState:
        row: ModelState = {"downloaded": list(self.downloaded.values()), "pending": list(self.pending.values())}
        if self.mode is not None:
            row["mode"] = self.mode
        return row


@dataclass
class _Database:
    profiles: dict[str, _Profile] = field(default_factory=dict)
    damaged: bool = False
    changed: bool = False

    def load(self, url: str, row: dict) -> None:
        if not isinstance(row, dict) or not any(isinstance(row.get(k), list) for k in ("downloaded", "pending")):
            self.damaged = True
            return
        profile = self.profiles.setdefault(_profile(url), _Profile())
        for name, value in row.items():
            if name in ("downloaded", "pending"):
                continue
            if name == "mode":
                if value not in _MODES or profile.mode not in (None, value):
                    self.damaged = True
                else:
                    profile.mode = value
            elif profile.extra.setdefault(name, value) != value:
                self.damaged = True
        for name, queue in (("downloaded", profile.downloaded), ("pending", profile.pending)):
            values = row.get(name, [])
            if not isinstance(values, list):
                self.damaged = True
                continue
            for value in values:
                try:
                    key, link = tracked_video(value)
                except ModelStoreError:
                    self.damaged = True
                    continue
                if queue is profile.downloaded:
                    profile.pending.pop(key, None)
                if key not in profile.downloaded:
                    queue.setdefault(key, link)


class ModelStore:
    def __init__(
        self,
        path: str | Path | None = None,
        legacy_paths: Iterable[str | Path] | None = None,
    ) -> None:
        self.path = Path(path) if path is not None else data_dir() / _DATABASE
        if legacy_paths is None:
            legacy_paths = (Path.cwd() / _DATABASE,) if path is None else ()
        self.legacy_paths = tuple(map(Path, legacy_paths))

    def _read(self, path: Path) -> _Database:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique_fields)
        except (ValueError, RecursionError):
            raise ModelStoreError("Invalid tracking database JSON. Restore or repair the file before retrying.") from None
        if not isinstance(raw, dict) or "schema" in raw:
            raise ModelStoreError("Expected a tracking database keyed by profile URL.")
        db = _Database()
        for url, row in raw.items():
            try:
                db.load(url, row)
            except ModelStoreError:
                db.damaged = True
        if raw and not db.profiles:
            raise ModelStoreError("No readable profiles in the tracking database. The file was left unchanged.")
        return db

    def _write(self, db: _Database) -> None:
        rows = {url: {**profile.extra, **profile.snapshot()} for url, profile in db.profiles.items()}
        data = json.dumps(rows, indent=2, ensure_ascii=False) + "\n"
        atomic_write(self.path, data.encode("utf-8"), durable=True)

    @contextmanager
    def _transaction(self) -> Iterator[_Database]:
        # Lock a stable sidecar because atomic publication replaces the database inode.
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with FileLock(f"{self.path}.lock", timeout=10, mode=0o600):
                migrating = False
                try:
                    db = self._read(self.path)
                except FileNotFoundError:
                    legacy = next((p for p in self.legacy_paths if not p.is_symlink() and p.is_file()), None)
                    migrating = legacy is not None
                    db = self._read(legacy) if legacy else _Database()
                if db.damaged:
                    if migrating:
                        raise ModelStoreError("Repair the legacy tracking database before importing it.")
                    _LOG.warning("Some tracking data is invalid. Only readable entries will be used.")
                yield db
                if migrating or db.changed:
                    if db.damaged:
                        backup = private_backup(self.path)
                        _LOG.warning("Saved the original tracking database as %s before repair.", backup.name)
                    self._write(db)
        except Timeout:
            raise ModelStoreError("The tracking database is busy. Retry after the other operation finishes.") from None

    def models(self) -> list[tuple[str, ModelState]]:
        with self._transaction() as db:
            return [(url, profile.snapshot()) for url, profile in db.profiles.items()]

    def add(self, url: str, *, mode: str | None = None) -> bool:
        url = _profile(url)
        if mode is not None and mode not in _MODES:
            raise ModelStoreError("Choose videos, uploads or both.")
        with self._transaction() as db:
            if url in db.profiles:
                return False
            db.profiles[url] = _Profile(mode=mode)
            db.changed = True
            return True

    def remove(self, url: str) -> bool:
        url = _profile(url)
        with self._transaction() as db:
            db.changed = db.profiles.pop(url, None) is not None
            return db.changed

    def track(self, model_url: str, discovered: Iterable[str], *, mode: str) -> int:
        """Explicitly subscribe or change scan mode and merge a preview in one write."""
        if mode not in _MODES:
            raise ModelStoreError("Choose videos, uploads or both.")
        return self._merge(model_url, discovered, mode)

    def update_pending(self, model_url: str, discovered: Iterable[str]) -> int:
        """A background scan must never recreate a removed subscription."""
        return self._merge(model_url, discovered, None)

    def _merge(self, url: str, discovered: Iterable[str], mode: str | None) -> int:
        url = _profile(url)
        with self._transaction() as db:
            if mode is not None:
                profile = db.profiles.setdefault(url, _Profile())
                db.changed = profile.mode != mode
                profile.mode = mode
            elif (profile := db.profiles.get(url)) is None:
                return 0
            before = len(profile.pending)
            for key, link in _videos(discovered):
                if key not in profile.downloaded:
                    profile.pending.setdefault(key, link)
            added = len(profile.pending) - before
            db.changed |= added > 0
            return added

    def mark_downloaded(self, model_url: str, video_url: str) -> None:
        self.mark_downloaded_many(model_url, [video_url])

    def mark_downloaded_many(self, model_url: str, video_urls: Iterable[str]) -> None:
        completed = dict(_videos(video_urls))
        if not completed:
            return
        url = _profile(model_url)
        with self._transaction() as db:
            if profile := db.profiles.get(url):
                for key in completed:
                    if link := profile.pending.pop(key, None):
                        profile.downloaded[key] = link
                        db.changed = True

    def counts(self, model_url: str) -> tuple[int, int]:
        url = _profile(model_url)
        with self._transaction() as db:
            profile = db.profiles.get(url)
            return (len(profile.downloaded), len(profile.pending)) if profile else (0, 0)
