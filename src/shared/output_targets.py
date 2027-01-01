"""Shared destination selection for desktop transfers and CLI batches."""
from __future__ import annotations

import hashlib
import json
import logging
import os
from collections.abc import Callable
from pathlib import Path
from threading import Lock
from urllib.parse import urlsplit

from .creator_urls import identity
from .download_options import MEDIA_NAME_BYTES, bounded_media_path, filename_component
from .file_integrity import file_fingerprint
from .file_io import atomic_write, media_export_name
from .library_export import ExportOptions, export_paths, library_video_path, load_export
from .media_identity import legacy_identities
from .paths import shared_data_dir
from .provider_routing import ContentKind, route_url


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def video_owner_keys(url: str) -> tuple[str, ...]:
    """The first key is written for new files. Remaining hashes are read-only aliases."""
    if not url:
        return ("",)
    try:
        route = route_url(url)
        if route.kind == ContentKind.VIDEO:
            key = identity(route.provider, url)
            return tuple(_digest(item) for item in (key, *legacy_identities(key, url)))
    except ValueError:
        pass
    return (_digest(url),)


def source_key(url: str, *, gallery: bool = False) -> str:
    """Use stable public IDs without writing URLs or credentials to disk."""
    if not gallery:
        return video_owner_keys(url)[0]
    if not url:
        return ""
    try:
        route = route_url(url)
        if route.kind == ContentKind.GALLERY:
            album = [part for part in urlsplit(url).path.split("/") if part][1]
            return _digest(f"{route.provider}:album:{album}")
    except ValueError:
        pass
    return _digest(url)


def _record(resolved: Path) -> Path:
    key = _digest(os.path.normcase(str(resolved)))
    return shared_data_dir() / "output-owners" / key[:2] / key[2:]


def _fingerprint(path: Path, gallery: bool) -> dict:
    if gallery:
        # Directory timestamps change with each downloaded image.
        info = path.stat()
        return {"device": info.st_dev, "inode": info.st_ino}
    return file_fingerprint(path)


def remember_output(path: Path, owner: str, *, gallery: bool = False) -> None:
    if not owner:
        return
    record = _record(path.resolve())
    data = {"source": owner, "file": _fingerprint(path, gallery)}
    record.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    atomic_write(record, json.dumps(data).encode())


def _owner(resolved: Path, gallery: bool) -> str | None:
    """None denotes an unregistered legacy path, empty denotes a changed file."""
    try:
        data = json.loads(_record(resolved).read_bytes())
    except FileNotFoundError:
        return None
    except ValueError:
        return ""
    if not isinstance(data, dict) or data.get("file") != _fingerprint(resolved, gallery):
        return ""
    return data["source"] if isinstance(data.get("source"), str) else ""


def check_owner(path: Path, owner: str, *aliases: str) -> None:
    if owner and path.is_file() and _owner(path.resolve(), False) not in (None, owner, *aliases):
        raise ValueError("This file changed or belongs to a different source")


def record_video(path: Path, owner: str) -> None:
    try:
        if path.is_file():  # A mobile export may already have removed the staged file.
            remember_output(path, owner)
    except OSError:
        logging.getLogger(__name__).warning("Video saved, but its destination record could not be updated.")


def finish_unremuxed(path: Path) -> Path:
    """Keep the checkpoint name until the HLS transfer (or MP4 fallback) succeeds."""
    destination = path.with_name(media_export_name(path))
    if destination == path:
        return path
    # Never overwrite a file that appeared after destination selection.
    if os.name == "nt":
        path.rename(destination)
    else:
        os.link(path, destination)
        path.unlink()
    return destination


def video_destination(original: Path, media, options: ExportOptions,
                      has_state: Callable[[Path], bool]) -> tuple[Path, bool]:
    """Look for legacy and current checkpoints before applying an optional layout."""
    if has_state(original):
        return original, True
    bounded = bounded_media_path(original)
    if bounded != original and has_state(bounded):
        return bounded, True
    if media is not None:
        bounded = library_video_path(bounded, media, options)
    return bounded, False


def output_paths(path: Path, layout: str | None) -> tuple[Path, ...]:
    if not layout:
        return (path,)
    nfo, manifest, poster = export_paths(path, layout)
    artwork = (path.with_name(poster + ext) for ext in (".jpg", ".jpeg", ".png", ".webp"))
    return path, nfo, manifest, *artwork


def _sidecar_conflict(paths: tuple[Path, ...], layout: str, owner: str, exists: bool) -> bool:
    video, _, manifest, *_ = paths
    if any(path.is_symlink() or (path.exists() and not path.is_file()) for path in paths[1:]):
        return True
    if manifest.is_file():
        try:
            # Also check the source when the user moved an existing library.
            metadata, _ = load_export(video, layout)
        except (ValueError, KeyError, TypeError, AttributeError):
            return True
        return bool(owner and source_key(metadata.source_url) != owner)
    return not exists and any(path.exists() for path in paths[1:])


def _numbered(path: Path, number: int, gallery: bool) -> Path:
    if number == 1:
        return path
    stem, suffix = (path.name, "") if gallery else (path.stem, path.suffix)
    return path.with_name(filename_component(f"{stem} ({number}){suffix}", max_bytes=MEDIA_NAME_BYTES))


class OutputTargets:
    """One reservation set per batch or GUI queue. Call from worker threads."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._used: set[Path] = set()
        self._jobs: dict[str, tuple[Path, ...]] = {}
        self._next: dict[Path, int] = {}
        self._known: dict[tuple[Path, str], int] = {}

    def release(self, job: str) -> None:
        with self._lock:
            self._used.difference_update(self._jobs.pop(job, ()))
            # Released numbers can be reused or may now have an on-disk owner.
            self._next.clear()
            self._known.clear()

    def reserve_video(self, original: Path, media, options: ExportOptions, has_state: Callable[[Path], bool],
                      *, blocked: tuple[Path, ...] = (), job: str | None = None,
                      unremuxed: bool = False, skip_existing: bool = False) -> Path:
        path, fixed = video_destination(original, media, options, has_state)
        layout = options.layout if options.mode == "jellyfin" else None
        owner, *aliases = video_owner_keys(media.url)
        return self.reserve(path, owner=owner, aliases=tuple(aliases), layout=layout, exact=fixed,
                            blocked=blocked, job=job, unremuxed=unremuxed, reuse_stream=skip_existing and not fixed)

    def reserve(self, path: Path, *, exact: bool = False, owner: str = "", aliases: tuple[str, ...] = (), gallery: bool = False,
                layout: str | None = None, job: str | None = None, blocked: tuple[Path, ...] = (),
                unremuxed: bool = False, reuse_stream: bool = False) -> Path:
        # Resolve the shared parent once. Leaf symlinks are never valid targets.
        base = path.parent.resolve() / path.name
        unavailable = {p.resolve() for p in blocked}
        # A numbered video in the same scene folder would still use movie.nfo
        # and poster.*. No amount of renaming can resolve that conflict.
        exact = exact or layout == "scene-folder"
        with self._lock:
            if job is not None and job in self._jobs:
                raise ValueError("This job already has a reserved destination")
            owners = (owner, *aliases)
            number = 1 if exact else next((self._known.pop((base, key)) for key in owners if (base, key) in self._known),
                                          self._next.get(base, 1))
            while True:
                candidate = _numbered(base, number, gallery)
                keys = output_paths(candidate, layout)
                # Until the bytes arrive, HLS may produce TS or an actual MP4.
                # Reserve both names. Only reuse a TS we recorded for this video.
                if unremuxed and candidate.suffix.lower() == ".mp4":
                    stream = candidate.with_suffix(".ts")
                    keys = (*keys, stream)
                    if stream.exists() or stream.is_symlink():
                        saved = _owner(stream, False) if not stream.is_symlink() and stream.is_file() else None
                        if saved and saved not in owners:
                            self._known[base, saved] = number
                        if (not reuse_stream or not saved or saved not in owners or candidate.exists()
                                or candidate.is_symlink() or Path(f"{stream}.raw-state.json").exists()):
                            if exact:
                                raise ValueError("The transport stream destination is already in use")
                            number += 1
                            continue
                        candidate = stream
                conflict = not self._used.isdisjoint(keys) or not unavailable.isdisjoint(keys)
                if not conflict:
                    if candidate.is_symlink():
                        raise ValueError("A download destination cannot be a symbolic link")
                    exists = candidate.exists()
                    if exists and not (candidate.is_dir() if gallery else candidate.is_file()):
                        conflict = True
                    elif exists:
                        saved = _owner(candidate, gallery) if owner else None
                        if saved and saved not in owners:
                            self._known[base, saved] = number
                        # Preserve the configured skip/overwrite policy for old
                        # unregistered base files. Never adopt a numbered file.
                        conflict = (saved not in owners if saved is not None
                                    else not exact and (gallery or number != 1))
                    if layout and not conflict:
                        conflict = _sidecar_conflict(keys, layout, owner, exists)
                if not conflict:
                    break
                if exact:
                    raise ValueError("This destination is already in use or belongs to a different source")
                number += 1
            self._used.update(keys)
            if job is not None:
                self._jobs[job] = keys
            if not exact:
                self._next[base] = max(number + 1, self._next.get(base, 1))
            return path.with_name(candidate.name)
