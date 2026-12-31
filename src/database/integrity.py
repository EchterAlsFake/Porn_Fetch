"""Background verification of persisted desktop downloads against saved hashes."""
from __future__ import annotations

import asyncio
from itertools import batched
from pathlib import Path

from src.shared.file_integrity import file_digest, stat_fingerprint
from src.shared.file_io import run_worker
from src.shared.provider_routing import ContentKind, route_url

from . import migrations
from .constants import VIDEO_COLLECTION
from .creators import VIDEOS, now, quoted
from .transfer import request

MIGRATION_NAME, MIGRATION = migrations.DOWNLOAD_INTEGRITY
FINGERPRINT_MIGRATION_NAME, FINGERPRINT_MIGRATION = migrations.INTEGRITY_FINGERPRINT

PROBLEMS = {"missing", "changed", "unreadable"}
ERRORS = {
    "missing": "Integrity check: the downloaded file is missing. Restore it to its saved location or download it again.",
    "changed": "Integrity check: the file differs from its saved SHA-256 checksum. It may have been edited or corrupted. The original checksum has been kept.",
    "unreadable": "Integrity check: the downloaded file could not be read. Check that the drive is connected and readable.",
}


# Failed retries can retain an earlier successful checksum. Only recover
# failures that were actually diagnosed by an integrity check.
TRACKED_FILES = ('status = "completed" || (status = "failed" && '
                 '(integrity = "changed" || integrity = "missing" || integrity = "unreadable"))')
_VERDICT_FIELDS = ("status", "output_path", "sha256", "file_fingerprint", "integrity", "integrity_checked", "job")


async def tracked_files(repo):
    """Yield the same single-file records for verification and relocation."""
    for collection in (VIDEOS, VIDEO_COLLECTION):
        async for row in repo.all(collection, filter=TRACKED_FILES):
            # CLI gallery records name an entire album directory. A missing
            # video or one replaced by a directory must still fail verification.
            if collection == VIDEO_COLLECTION and not row.get("sha256"):
                try:
                    if route_url(row.get("url") or "").kind == ContentKind.GALLERY:
                        continue
                except ValueError:
                    pass  # Keep checking legacy URLs without a current route.
            yield collection, row


def _observe(path):
    try:
        return "", stat_fingerprint(Path(path).lstat())
    except FileNotFoundError:
        return "missing", None
    except (OSError, ValueError):
        return "unreadable", None


def _count(result, detected, baseline):
    result["checked"] += 1
    result["baselines"] += int(baseline)
    for state in detected:
        result[state] += 1


async def _flush(repo, pending, stop, result, changed):
    """The caller holds both library locks. Recheck affected rows and paths."""
    current = {}
    for collection in (VIDEOS, VIDEO_COLLECTION):
        ids = [row["id"] for _, updates, _, _ in pending.values() for table, row, _ in updates
               if table == collection]
        for group in batched(ids, 100):
            if stop.is_set():
                return
            page = await repo.page(collection, size=100, filter=" || ".join(f"id = {quoted(key)}" for key in group))
            current.update(((collection, row["id"]), row) for row in page["items"])

    observations = await run_worker(lambda: {path: _observe(path) for path in pending})
    requests = []
    for path, (observed, updates, detected, baseline) in pending.items():
        valid = observations[path] == observed
        for collection, previous, _ in updates:
            row = current.get((collection, previous["id"]))
            if row is None or any(row.get(k) != previous.get(k) for k in _VERDICT_FIELDS):
                valid = False
                break
        if not valid:
            result["skipped"] += 1
            continue
        _count(result, detected, baseline)
        requests.extend(request("PATCH", collection, row["id"], data) for collection, row, data in updates)
    for group in batched(requests, 100):
        if stop.is_set():
            return
        await repo.client.request("POST", "/api/batch", {"requests": list(group)})
        changed()


async def verify_downloads(repo, write_lock, history_lock, stop, *, full=False, pause=None,
                           progress=lambda done, total: None, changed=lambda: None,
                           bytes_per_second=64 * 1024 * 1024):
    groups = {}
    async for collection, row in tracked_files(repo):
        if stop.is_set():
            return None
        value = row.get("output_path", "")
        if not value or value.startswith(("content:", "mediastore:", "file:")) or not Path(value).is_absolute():
            continue
        groups.setdefault(value, []).append((collection, row))
    result = dict.fromkeys(("checked", "unchanged", "hashed", "baselines", "missing", "changed", "unreadable", "skipped"), 0)
    pending = {}
    pending_count = 0

    async def flush():
        if pending and not stop.is_set():
            async with write_lock, history_lock:
                await _flush(repo, pending, stop, result, changed)
            pending.clear()

    progress(0, len(groups))
    for done, (path, references) in enumerate(sorted(groups.items()), 1):
        while pause is not None and pause.is_set() and not stop.is_set():
            await asyncio.sleep(.05)
        if stop.is_set():
            return None
        known = {row["sha256"] for _, row in references if row.get("sha256")}
        shared_checksum = next(iter(known)) if len(known) == 1 else ""
        problem, fingerprint = await run_worker(_observe, path)
        digest = ""
        if not problem:
            states = {row.get("integrity") for _, row in references}
            cached = not full and len(known) == 1 and len(states) == 1 and states <= {"ok", "changed"} and all(
                row.get("sha256") == shared_checksum and row.get("file_fingerprint") == fingerprint
                and row.get("status") == ("completed" if "ok" in states else "failed") for _, row in references)
            if cached:
                result["checked"] += 1
                result["unchanged"] += 1
                result["changed"] += int("changed" in states)
                progress(done, len(groups))
                continue  # No content reads, record fetches, timestamps or writes.
            try:
                digest, fingerprint = await run_worker(file_digest, path, stop, on_cancel=stop.set,
                                                       pause=pause, bytes_per_second=bytes_per_second)
                result["hashed"] += 1
            except FileNotFoundError:
                problem, fingerprint = "missing", None
            except InterruptedError:
                if stop.is_set():
                    return None
                result["skipped"] += 1
                progress(done, len(groups))
                continue
            except OSError:
                problem = "unreadable"
        updates = []
        detected, baseline = set(), False
        for collection, previous in references:
            expected = previous.get("sha256") or shared_checksum
            state = problem or ("changed" if (expected and expected != digest) or (not expected and len(known) > 1) else "ok")
            data = {"integrity": state}
            if digest:
                data.update(integrity_checked=now(), file_fingerprint=fingerprint)
            if not previous.get("sha256") and shared_checksum:
                data["sha256"] = shared_checksum
            if state == "ok":
                if not expected:
                    data["sha256"] = digest
                    baseline = True
                if previous.get("integrity") in PROBLEMS:
                    data["status"] = "completed"
                if collection == VIDEOS:
                    data.update(error="", progress=100)
            else:
                detected.add(state)
                data["status"] = "failed"
                if collection == VIDEOS:
                    data["error"] = ERRORS[state]
            # Repeated missing/unreadable verdicts also need no database writes.
            data = {key: value for key, value in data.items() if previous.get(key) != value}
            if data:
                updates.append((collection, previous, data))
        if updates:
            # A read error can occur even if stat succeeded.
            observed = ("", fingerprint) if fingerprint else (problem, None)
            pending[path] = observed, updates, detected, baseline
            pending_count += len(updates)
        else:
            _count(result, detected, baseline)
        progress(done, len(groups))
        if pending_count >= 100:
            await flush()
            pending_count = 0
    await flush()
    return None if stop.is_set() else result
