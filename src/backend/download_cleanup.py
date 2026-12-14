"""Plan cleanup without following links or deleting the queue or completed media."""
import asyncio
import itertools
import re
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QFile, QIODevice, QUrl

from src.backend.android_storage import SHARED_DOWNLOADS, folder_destination, save_shared_download


@dataclass(frozen=True)
class Candidate:
    path: Path
    size: int
    modified: int
    inode: int
    export: str = ""


def snapshot(path, export=""):
    stat = path.lstat()
    return Candidate(path, stat.st_size, stat.st_mtime_ns, stat.st_ino, export)


def plan_cleanup(cache: Path, output: Path, private: Path | None, destination: str):
    """Include only recognized download artifacts. Never recurse through a user's library."""
    files = []

    def add(path, export=""):
        if not path.is_symlink() and path.is_file():
            files.append(snapshot(path, export))

    if not cache.is_symlink():
        for name in ("segments", "states"):
            folder = cache / name
            if folder.is_symlink() or not folder.is_dir():
                continue
            for path in folder.iterdir():
                if path.is_symlink():
                    continue
                if name == "states":
                    # A standalone .public marker may belong to a resumable
                    # direct download whose data lives in another folder.
                    if path.suffix == ".public" and not path.with_suffix("").is_file():
                        continue
                    if re.fullmatch(r"[a-f0-9]{32}(?:\.public|\.tmp|\.unverified-[a-f0-9]{32})?", path.name):
                        add(path)
                elif path.is_dir() and re.fullmatch(r"[a-f0-9]{32}(?:\.unverified-[a-f0-9]{32})?", path.name):
                    for part in path.iterdir():
                        if re.fullmatch(r"seg_\d+\.ts(?:\.tmp)?", part.name):
                            add(part)

    folders = {output}
    if private and not cache.is_symlink():
        folders.update((private, cache / "creator-downloads"))
    for folder in folders:
        if folder.is_symlink() or not folder.is_dir():
            continue
        for path in folder.iterdir():
            # Only retired RAW downloads have a matching retired sidecar.
            if re.fullmatch(r".+\.raw-state\.json\.unverified-[a-f0-9]{32}", path.name) and not path.is_symlink() and path.is_file():
                base, suffix = path.name.rsplit(".raw-state.json.unverified-", 1)
                add(path.with_name(f"{base}.unverified-{suffix}"))
                add(path)
            elif re.fullmatch(r".+\.tmp\.unverified-[a-f0-9]{32}", path.name):
                add(path)
            elif (private and destination and folder in (private, cache / "creator-downloads")
                  and path.suffix.lower() in {".mp4", ".mkv", ".jpg", ".jpeg", ".webm", ".mov"}
                  and not Path(f"{path}.raw-state.json").exists()):
                add(path, destination)
    return files


def matches_export(source, target, stop):
    """A skipped export can have the same name but different contents."""
    if not target.startswith("content://") and source.samefile(target):
        return False
    remote = QFile(target)
    if not remote.open(QIODevice.OpenModeFlag.ReadOnly):
        return False
    try:
        if remote.size() != source.stat().st_size or not remote.size():
            return False
        with source.open("rb") as stream:
            while chunk := stream.read(1024 * 1024):
                if stop.is_set() or bytes(remote.read(len(chunk))) != chunk:
                    return False
        return remote.atEnd() and remote.error() == QFile.FileError.NoError
    finally:
        remote.close()


def remove_checked(item, stop, target=None):
    path = item.path
    if any(p.is_symlink() for p in path.parents) or path.is_symlink():
        return 0
    if item.export and (not target or Path(f"{path}.raw-state.json").exists()
                        or not matches_export(path, target, stop)):
        return 0
    if stop.is_set() or snapshot(path, item.export) != item:
        return 0
    path.unlink()
    if path.name.startswith("seg_") and path.parent.parent.name == "segments":
        try:
            path.parent.rmdir()
        except OSError:
            pass  # Other segments remain.
    return item.size


def remove_parts(batch, stop):
    freed = 0
    for item in batch:
        if stop.is_set():
            break
        try:
            freed += remove_checked(item, stop)
        except OSError:
            continue
    return freed


async def clean(files, stop):
    freed = 0
    # Thousands of HLS segments should not require thousands of Qt event-loop turns.
    for batch in itertools.batched((f for f in files if not f.export), 256):
        if stop.is_set():
            return freed
        freed += await asyncio.to_thread(remove_parts, batch, stop)
    for item in (f for f in files if f.export):
        if stop.is_set():
            break
        try:
            target = None
            if item.export == SHARED_DOWNLOADS:
                target = await save_shared_download(item.path, True, lookup_only=True)
            elif item.export:
                target = folder_destination(QUrl(item.export), item.path.name)
            freed += await asyncio.to_thread(remove_checked, item, stop, target)
        except (ValueError, OSError):
            continue  # Keep inaccessible files and copies we cannot verify.
    return freed
