"""Portable PocketBase library exports and transactional imports.

Only application records are imported. A native PocketBase snapshot is included
for independent recovery, but imported schemas and executable migrations are
never installed into the running application.
"""
from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import secrets
import shutil
import tempfile
import threading
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile

from src.shared.file_io import run_worker, wait_for_writer

from .constants import CREATOR_ITEM_COLLECTION, ORIGIN_COLLECTION, VIDEO_COLLECTION
from .creators import MEMBERSHIPS, SCANS, SUBSCRIPTIONS, VIDEOS, now

MAX_MANIFEST = 256 * 1024 * 1024
COLLECTIONS = (ORIGIN_COLLECTION, VIDEO_COLLECTION, SUBSCRIPTIONS, VIDEOS, MEMBERSHIPS, SCANS)
RELATIONS = {VIDEO_COLLECTION: {"origin_iterator": ORIGIN_COLLECTION},
             VIDEOS: {"owner": SUBSCRIPTIONS},
             MEMBERSHIPS: {"subscription": SUBSCRIPTIONS, "video": VIDEOS},
             SCANS: {"subscription": SUBSCRIPTIONS}}
NATURAL_KEYS = {ORIGIN_COLLECTION: ("url",), VIDEO_COLLECTION: ("url",),
                SUBSCRIPTIONS: ("url",), VIDEOS: ("identity",),
                MEMBERSHIPS: ("subscription", "video")}


async def records(repo):
    return {name: [r async for r in repo.all(name)] for name in COLLECTIONS}


async def _table_state(repo, name, *, deletes=None):
    # Repository traversal is ordered by ID. Counts alone miss edits and
    # substitutions, and these collections have no common revision field.
    digest = hashlib.sha256()

    def update(rows):
        for row in rows:
            digest.update(json.dumps(row, sort_keys=True, ensure_ascii=False).encode("utf-8"))

    count, group = 0, []
    async for row in repo.all(name):
        count += 1
        if deletes is not None:
            deletes.append(request("DELETE", name, row["id"]))
        group.append(row)
        if len(group) == 100:
            await run_worker(update, group)
            group.clear()
    if group:
        await run_worker(update, group)
    return count, digest.digest()


async def replacement_state(repo) -> dict[str, tuple[int, bytes]]:
    """Describe every table Replace clears without retaining a second library."""
    return {name: await _table_state(repo, name) for name in (*COLLECTIONS, CREATOR_ITEM_COLLECTION)}


async def batch(repo, requests):
    """One PocketBase transaction, including large libraries; restore API limits."""
    if not requests:
        return
    client = repo.client
    payload = {"requests": requests}
    size = await run_worker(lambda: len(json.dumps(payload, ensure_ascii=False).encode("utf-8")))
    timeout = max(client.timeout, 180)
    async with client.batch_settings_lock:
        previous = (await client.request("GET", "/api/settings"))["batch"]
        try:
            await client.request("PATCH", "/api/settings", {"batch": {
                "enabled": True, "maxRequests": max(100, len(requests)), "timeout": 120,
                "maxBodySize": max(2097152, size * 2)}}, timeout=timeout)
            await client.request("POST", "/api/batch", payload, timeout=timeout)
        finally:
            await client.request("PATCH", "/api/settings", {"batch": previous}, timeout=timeout)


def request(method, collection, id="", body=None):
    result = {"method": method, "url": f"/api/collections/{collection}/records" + (f"/{id}" if id else "")}
    if body is not None:
        result["body"] = body
    return result


async def native_backup(repo, data_directory):
    name = "pornfetch_" + secrets.token_hex(12) + ".zip"
    await repo.client.request("POST", "/api/backups", {"name": name}, timeout=max(repo.client.timeout, 180))
    path = Path(data_directory) / "backups" / name
    if path.is_symlink() or not path.is_file():
        raise ValueError("PocketBase did not create a local backup. Check its backup storage settings.")
    return path


def _publish(temporary, destination):
    # Publish a complete, private ZIP without replacing an existing backup.
    if os.name == "nt":
        temporary.rename(destination)  # On Windows rename refuses existing files.
        return
    try:
        os.link(temporary, destination)
        return
    except OSError as error:
        if error.errno not in {errno.EPERM, errno.ENOTSUP, errno.ENOSYS}:
            raise

    # Removable drives may lack hard links. Reserve the destination exclusively.
    with temporary.open("rb") as source:
        fd = os.open(destination, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "wb") as output:
            try:
                shutil.copyfileobj(source, output)
                output.flush()
                os.fsync(fd)
            except BaseException:
                if destination.exists() and os.path.samestat(destination.lstat(), os.fstat(fd)):
                    destination.unlink()
                raise


def _write_export(destination, data, backup, stop):
    manifest = json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8")
    if len(manifest) > MAX_MANIFEST:
        raise ValueError("The library manifest is too large.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as folder:
        temporary = Path(folder) / "library.zip"
        with os.fdopen(os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as output:
            with ZipFile(output, "w", ZIP_DEFLATED) as archive:
                archive.writestr("library.json", manifest)
                archive.write(backup, "pocketbase.zip", compress_type=ZIP_STORED)
            output.flush()
            os.fsync(output.fileno())
        if not stop.is_set():
            _publish(temporary, destination)


async def export_library(repo, data_directory, destination):
    destination = Path(destination).expanduser().absolute()
    # Avoid building a full backup for a known collision. _publish still
    # protects against another writer creating the file during export.
    if await run_worker(os.path.lexists, destination):
        raise FileExistsError("Choose a new archive name. Existing files are never overwritten.")
    data = {"format": "pornfetch-library", "version": 1, "exported_at": now(), "collections": await records(repo)}
    backup = None
    stop = threading.Event()

    async def create_backup():
        nonlocal backup
        backup = await native_backup(repo, data_directory)

    try:
        await wait_for_writer(create_backup(), None)
        await run_worker(_write_export, destination, data, backup, stop, on_cancel=stop.set)
    finally:
        if backup is not None:
            await repo.client.request("DELETE", f"/api/backups/{backup.name}")
    return sum(len(rows) for rows in data["collections"].values())


def read_library(path) -> dict:
    try:
        with ZipFile(path) as archive:
            entries = [item for item in archive.infolist() if item.filename == "library.json"]
            if len(entries) != 1:
                raise ValueError("Choose an export with exactly one library manifest.")
            if entries[0].file_size > MAX_MANIFEST:
                raise ValueError("The library manifest is too large.")
            data = json.loads(archive.read(entries[0]))
    except (BadZipFile, RecursionError, RuntimeError) as error:
        raise ValueError("Could not read the library export.") from error
    if (not isinstance(data, dict) or data.get("format") != "pornfetch-library"
            or type(data.get("version")) is not int or data["version"] != 1):
        raise ValueError("Choose a supported Porn Fetch library export.")
    tables = data.get("collections")
    return _validate_tables(tables)


def _validate_tables(tables) -> dict:
    if not isinstance(tables, dict) or set(tables) != set(COLLECTIONS):
        raise ValueError("The export is missing library collections.")
    ids_by_table = {}
    for name, rows in tables.items():
        if not isinstance(rows, list) or any(not isinstance(r, dict) for r in rows):
            raise ValueError(f"Invalid records in {name}.")
        ids, keys = set(), set()
        for row in rows:
            identifier = row.get("id")
            if (not isinstance(identifier, str) or not re.fullmatch(r"[a-zA-Z0-9]{15}", identifier)
                    or identifier in ids):
                raise ValueError(f"Invalid or duplicate record IDs in {name}.")
            ids.add(identifier)
            key = tuple(row.get(field) for field in NATURAL_KEYS.get(name, ("id",)))
            if any(not isinstance(value, str) or not value.strip() for value in key) or key in keys:
                raise ValueError(f"Invalid or duplicate record keys in {name}.")
            keys.add(key)
            if name in {VIDEO_COLLECTION, VIDEOS}:
                checksum = row.get("sha256", "")
                if not isinstance(checksum, str) or (checksum and not re.fullmatch("[a-fA-F0-9]{64}", checksum)):
                    raise ValueError(f"Invalid checksum in {name}.")
        ids_by_table[name] = ids
    for table, relations in RELATIONS.items():
        for row in tables[table]:
            for field, target in relations.items():
                value = row.get(field, "")
                # Removed subscription owners are permitted on retained shared jobs.
                if not isinstance(value, str) or (value and value not in ids_by_table[target] and field != "owner"):
                    raise ValueError(f"The export contains a broken {table}.{field} relation.")
    return tables


async def import_library(repo, tables, mode, *, expected_state=None):
    if mode not in {"merge", "replace"}:
        raise ValueError("Choose whether to merge or replace the library.")
    await run_worker(_validate_tables, tables)
    current = await records(repo) if mode == "merge" else {}
    operations = []
    if mode == "replace":
        # The obsolete draft table must not repopulate retained legacy rows.
        for name in (*reversed(COLLECTIONS), CREATOR_ITEM_COLLECTION):
            state = await _table_state(repo, name, deletes=operations)
            if expected_state is not None and state != expected_state.get(name):
                raise ValueError("The library changed since the preview. Open the archive again to review the changes.")
    maps = {name: {} for name in COLLECTIONS}
    for name in COLLECTIONS:
        schema = await repo.client.request("GET", f"/api/collections/{name}")
        fields = {f["name"] for f in schema["fields"]} - {"id", "created", "updated"}
        existing = current[name] if mode == "merge" else []
        keys = NATURAL_KEYS.get(name, ("id",))
        index = {tuple(r.get(k, "") for k in keys): r for r in existing}
        used_ids = {r["id"] for r in existing}
        for incoming in tables[name]:
            row = {k: v for k, v in incoming.items() if k in fields}
            if name in {VIDEOS, VIDEO_COLLECTION}:
                # A fingerprint belongs to a local filesystem, never an import.
                row["file_fingerprint"] = None
                row["sha256"] = row.get("sha256", "").lower()
            for field, target in RELATIONS.get(name, {}).items():
                row[field] = maps[target].get(row.get(field), "")
            key = tuple(row.get(k, incoming["id"] if k == "id" else "") for k in keys)
            old = index.get(key)
            id = old["id"] if old else incoming["id"]
            while old is None and id in used_ids:
                id = secrets.token_hex(8)[:15]
            maps[name][incoming["id"]] = id
            if old:
                # Preserve local preferences, memberships and saved partial jobs.
                partial = old.get("job") or old.get("snapshot") or old.get("status") in {
                    "pending", "preparing", "queued", "downloading", "paused",
                }
                if (name in {VIDEOS, VIDEO_COLLECTION} and row.get("status") == "completed"
                        and old.get("status") != "completed" and not partial):
                    payload = {
                        "status": "completed", "output_path": row.get("output_path", ""),
                        "sha256": row["sha256"], "file_fingerprint": None,
                        "integrity": row.get("integrity", ""), "integrity_checked": row.get("integrity_checked", ""),
                    }
                    if name == VIDEOS:
                        payload.update(progress=100, job="", snapshot=None, error="")
                    operations.append(request("PATCH", name, id, payload))
                continue
            if name == SUBSCRIPTIONS:
                row.update(startup=False, automatic=False)
                if row.get("status") == "scanning":
                    row["status"] = "stopped"
            if name == VIDEOS:
                row.update(job="", snapshot=None)
                if row.get("status") in {"pending", "preparing", "queued", "downloading"}:
                    row["status"] = "paused"
                if row.get("status") != "completed":
                    row["progress"] = 0
            if name == SCANS and row.get("status") == "running":
                row.update(status="cancelled", finished=now())
            row["id"] = id
            operations.append(request("POST", name, body=row))
            used_ids.add(id)
            index[key] = row
    await batch(repo, operations)
    return len(operations)
