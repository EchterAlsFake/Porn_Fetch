"""Move completed media or relink an externally moved folder without overwrites."""
from __future__ import annotations

import asyncio
import hashlib
import os
import shutil
import stat
import threading
import time
from pathlib import Path, PureWindowsPath

from src.shared.file_integrity import file_digest, file_sha256, stat_fingerprint
from src.shared.file_io import run_worker
from src.shared.output_targets import output_paths

from .creators import SUBSCRIPTIONS, VIDEOS
from .integrity import tracked_files
from .transfer import batch, request


def source_path(value):
    if os.name != "nt" and PureWindowsPath(value).is_absolute():
        return PureWindowsPath(value)
    return Path(value).expanduser()


def mapped_path(value, old, new):
    if not value or str(value).startswith(("content:", "mediastore:", "file:")):
        return None
    path, old = source_path(str(value)), source_path(str(old))
    if not path.is_absolute():
        return None
    try:
        relative = path.relative_to(old)
        if ".." in relative.parts:
            return None
        return new.joinpath(*relative.parts)
    except ValueError:
        return None


async def plan_relocation(repo, old_folder, new_folder, mode):
    old_folder, new_folder = old_folder.strip(), new_folder.strip()
    if mode not in {"move", "locate"}:
        raise ValueError("Choose Move files or Locate moved files.")
    if not old_folder or not new_folder:
        raise ValueError("Choose both the old and new folders.")
    if any(v.startswith(("content:", "mediastore:", "file:")) for v in (old_folder, new_folder)):
        raise ValueError("Moving or locating files requires local filesystem folders.")
    rows = [entry async for entry in tracked_files(repo)]
    subscriptions = [row async for row in repo.all(SUBSCRIPTIONS)]
    stop = threading.Event()
    return await run_worker(_plan, rows, subscriptions, old_folder, new_folder, mode, stop, on_cancel=stop.set)


def _check_path(path):
    if path.resolve() != path or path.is_symlink() or path.is_junction():
        raise ValueError("Moving or locating files through symbolic links is not supported. Choose the actual folder.")


def _fingerprint(path):
    _check_path(path)
    return stat_fingerprint(path.lstat())


def _is_file(path):
    # Permission errors and disconnected drives must not clear saved paths.
    try:
        return stat.S_ISREG(path.lstat().st_mode)
    except FileNotFoundError:
        return False


def _plan(rows, subscriptions, old_folder, new_folder, mode, stop):
    old = source_path(old_folder)
    new = Path(new_folder).expanduser()
    if not old.is_absolute() or not new.is_absolute():
        raise ValueError("Enter full folder paths. The new folder must be on this computer.")
    if os.name != "nt" and isinstance(old, PureWindowsPath):
        if mode == "move":
            raise ValueError("Use Locate moved files to relink folders from another operating system.")
    else:
        old = old.resolve()
    new = new.resolve()
    if new.exists() and not new.is_dir():
        raise ValueError("Choose a folder as the new location, not a file.")
    if old == new or old in new.parents or new in old.parents:
        raise ValueError("Choose separate folders that are not inside one another.")
    operations, files, relinks = [], {}, {}
    completed_paths, missing = set(), set()
    checksums = {}
    for collection, row in rows:
        target = mapped_path(row.get("output_path"), old, new)
        if target is None:
            continue
        source = Path(row["output_path"])
        _check_path(target)
        if mode == "move":
            _check_path(source)
        if mode == "move" and _is_file(source):
            files[source] = target
            if row.get("sha256"):
                checksums.setdefault(source, set()).add(row["sha256"])
        elif _is_file(target):
            expected = relinks.setdefault(target, set())
            if row.get("sha256"):
                expected.add(row["sha256"])
        elif mode == "locate":
            raise ValueError(f"A completed video is missing from the new folder: {target.name}. Keep the same filenames and subfolders.")
        else:
            missing.add(str(source))
            payload = {"status": "failed", "output_path": ""}
            if collection == VIDEOS:
                payload.update(progress=0, job="", snapshot=None,
                    error="The recorded file is missing. Download again to save it to the new destination.")
            operations.append(request("PATCH", collection, row["id"], payload))
            continue
        completed_paths.add(str(target))
        payload = {"output_path": str(target), "file_fingerprint": None}
        if collection == VIDEOS and row.get("snapshot"):
            payload["snapshot"] = dict(row["snapshot"], output_path=str(target), file_fingerprint=None)
        operations.append(request("PATCH", collection, row["id"], payload))
    folders = 0
    for row in subscriptions:
        target = mapped_path(row.get("folder"), old, new)
        if target is not None:
            _check_path(target)
            folders += 1
            operations.append(request("PATCH", SUBSCRIPTIONS, row["id"], {"folder": str(target)}))
    if not operations:
        raise ValueError("No completed downloads or subscription destinations use that old folder.")
    fingerprints = {target: _fingerprint(target) for target in relinks}
    if mode == "move":
        for source in tuple(files):
            for layout in ("alongside", "scene-folder"):
                _, nfo, manifest, *artwork = output_paths(source, layout)
                if layout == "scene-folder" and not manifest.is_file():
                    continue
                for companion in (nfo, manifest, *artwork):
                    if _is_file(companion):
                        files[companion] = new / companion.relative_to(old)
        for source, target in files.items():
            fingerprints[source] = _fingerprint(source)
            _check_path(target)
            if target.exists():
                raise ValueError(f"The destination already contains {target.name}. No files were changed.")
    # Windows can reuse the same last-write timestamp for consecutive writes.
    # Preview legacy files and sidecars without a stored digest by content.
    preview = {}
    if os.name == "nt":
        for path in fingerprints:
            if not checksums.get(path) and not relinks.get(path):
                preview[path] = file_sha256(path, stop)
    return {"operations": operations, "files": files, "relinks": relinks, "videos": len(completed_paths), "folders": folders,
            "missing": sorted(missing), "mode": mode, "old": str(old), "new": str(new),
            "fingerprints": fingerprints, "checksums": checksums, "preview": preview}


def _unchanged(path, expected):
    if _fingerprint(path) != expected:
        raise ValueError(f"The file changed during the operation: {path.name}.")


def _remove_unchanged(path, expected):
    try:
        _unchanged(path, expected)
        path.unlink()
    except (OSError, ValueError):
        return False
    return True


def _refresh_copy(target, copied):
    # Closing the writer on Windows and preserving source metadata can change
    # timestamps. Neither operation should change the identity or size.
    current = _fingerprint(target)
    if any(copied[target][key] != current[key] for key in ("device", "inode", "size")):
        raise ValueError(f"The copy was replaced during the operation: {target.name}.")
    copied[target] = current


def _copy_files(plan, copied, stop, report):
    original = plan["fingerprints"]
    for target, expected in plan["relinks"].items():
        _unchanged(target, original[target])
        if target in plan["preview"] and file_sha256(target, stop) != plan["preview"][target]:
            raise ValueError(f"The file changed during the operation: {target.name}.")
        if expected and expected != {file_digest(target, stop)[0]}:
            raise ValueError(f"The file at the new location does not match its saved checksum: {target.name}.")
    total = sum(int(original[path]["size"]) for path in plan["files"])
    done, last_report = 0, 0
    report(done, total)
    for source, target in plan["files"].items():
        if stop.is_set():
            raise InterruptedError("Move cancelled")
        _unchanged(source, original[source])
        _check_path(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256()
        with source.open("rb") as reader, target.open("xb") as writer:
            try:
                if stat_fingerprint(os.fstat(reader.fileno())) != original[source]:
                    raise ValueError(f"The file changed during the operation: {source.name}.")
                while chunk := reader.read(1024 * 1024):
                    if stop.is_set():
                        raise InterruptedError("Move cancelled")
                    writer.write(chunk)
                    digest.update(chunk)
                    done += len(chunk)
                    stamp = time.monotonic()
                    if stamp - last_report >= .1:
                        report(done, total)
                        last_report = stamp
                writer.flush()
                os.fsync(writer.fileno())
            finally:
                copied[target] = stat_fingerprint(os.fstat(writer.fileno()))
        _refresh_copy(target, copied)
        _unchanged(source, original[source])
        expected = plan["checksums"].get(source)
        if source in plan["preview"] and plan["preview"][source] != digest.hexdigest():
            raise ValueError(f"The file changed during the operation: {source.name}.")
        if expected and expected != {digest.hexdigest()}:
            raise ValueError(f"The original file does not match its saved checksum: {source.name}.")
        if file_digest(target, stop)[0] != digest.hexdigest():
            raise ValueError(f"Could not verify the copied file: {target.name}.")
        _unchanged(target, copied[target])
        _unchanged(source, original[source])
        shutil.copystat(source, target, follow_symlinks=False)
        _refresh_copy(target, copied)

    for path, fingerprint in original.items():
        _unchanged(path, fingerprint)
    for path, fingerprint in copied.items():
        _unchanged(path, fingerprint)
    report(done, total)


def _remove_originals(plan, copied, stop):
    retained = 0
    for source, target in plan["files"].items():
        try:
            _unchanged(target, copied[target])
            if os.name == "nt":
                # The database transaction can take time. Keep both copies on
                # any doubt, including a same-size edit with a preserved mtime.
                expected = plan["checksums"].get(source) or {plan["preview"][source]}
                _unchanged(source, plan["fingerprints"][source])
                if {file_sha256(source, stop), file_sha256(target, stop)} != expected:
                    retained += 1
                    continue
                _unchanged(target, copied[target])
        except (OSError, ValueError):
            retained += 1
            continue
        if not _remove_unchanged(source, plan["fingerprints"][source]):
            retained += 1
    return retained


async def apply_relocation(repo, plan, *, progress=lambda done, total: None, paths_updated=None):
    copied = {}
    loop = asyncio.get_running_loop()
    stop = threading.Event()

    def report(done, total):
        loop.call_soon_threadsafe(progress, done, total)

    def rollback():
        for path, fingerprint in copied.items():
            _remove_unchanged(path, fingerprint)

    try:
        await run_worker(_copy_files, plan, copied, stop, report, on_cancel=stop.set)
        progress(0, 0)  # Saving paths has no byte-based progress.
    except BaseException:
        await run_worker(rollback)
        raise
    try:
        await batch(repo, plan["operations"])
    except Exception as error:
        # A timeout can arrive after commit. Keep both copies so either set of
        # recorded paths remains valid, and never delete originals on uncertainty.
        raise ValueError("The path update could not be confirmed. Original files and any new copies were kept. Check the library paths before retrying; Locate moved files can finish relinking.") from error
    if paths_updated is not None:
        await paths_updated()
    return await run_worker(_remove_originals, plan, copied, stop, on_cancel=stop.set)
