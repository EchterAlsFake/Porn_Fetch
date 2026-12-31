"""Private SQLite state shared by GUI and CLI licensing clients."""
from __future__ import annotations

import asyncio
import json
import math
import os
import sqlite3
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from src.shared.file_io import run_worker

from .crypto import LicenseError


class LicenseStateError(LicenseError):
    """Storage failure, distinct from an invalid replacement key."""

    def __init__(self):
        super().__init__("Local license state is unreadable; do not reset it automatically")


def _number(value) -> bool:
    return type(value) in (float, int) and math.isfinite(value)


def _validate_state(state) -> None:
    if not isinstance(state, dict) or not isinstance(state.get("licenses"), dict):
        raise LicenseStateError()
    installation = uuid.UUID(state["installation_id"])
    if installation.version != 4 or str(installation) != state["installation_id"]:
        raise LicenseStateError()
    if "last_seen" in state and not _number(state["last_seen"]):
        raise LicenseStateError()

    licenses = state["licenses"]
    for license_id, record in licenses.items():
        if (not isinstance(license_id, str) or not isinstance(record, dict)
                or not isinstance(record.get("key"), str)
                or not _number(record.get("first_import"))
                or not isinstance(record.get("activated"), bool)):
            raise LicenseStateError()
        for field in ("retry_at", "renewed", "last_successful_validation", "permit_expiry"):
            if field in record and not _number(record[field]):
                raise LicenseStateError()
        if record.get("license_expiry") is not None and not _number(record["license_expiry"]):
            raise LicenseStateError()
        if type(record.get("failures", 0)) is not int or record.get("failures", 0) < 0:
            raise LicenseStateError()
        if not isinstance(record.get("offline", False), bool):
            raise LicenseStateError()
        for field in ("blocked", "failure", "permit", "emergency_permit"):
            if record.get(field) is not None and not isinstance(record[field], str):
                raise LicenseStateError()

    active = state.get("active")
    if active is not None and (not isinstance(active, str) or active not in licenses):
        raise LicenseStateError()
    if "pending_deactivation" in state:
        pending = state["pending_deactivation"]
        if (not isinstance(pending, dict) or not active or pending.get("license_id") != active
                or pending.get("installation_id") != state["installation_id"]
                or not _number(pending.get("retry_at"))):
            raise LicenseStateError()


class _Transaction:
    """One connection, used sequentially by joined workers until commit or rollback."""

    def __init__(self, path: Path):
        self.path = path
        self.connection: sqlite3.Connection | None = None
        self.original = None

    def begin(self) -> dict:
        path = self.path
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise LicenseStateError()
        try:
            descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(descriptor)
        # The parent can be an existing shared application directory.
        if os.name != "nt" and path.stat().st_mode & 0o077:
            path.chmod(0o600)

        db = self.connection = sqlite3.connect(path, timeout=0.1, check_same_thread=False)
        db.execute("BEGIN IMMEDIATE")
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='state'").fetchone():
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table'").fetchone():
                raise LicenseStateError()
            db.execute("CREATE TABLE state (id INTEGER PRIMARY KEY, value TEXT NOT NULL)")
            return {"installation_id": str(uuid.uuid4()), "licenses": {}}
        row = db.execute("SELECT value FROM state WHERE id=1").fetchone()
        if not row:
            raise LicenseStateError()
        self.original = row[0]
        state = json.loads(self.original)
        _validate_state(state)
        return state

    def finish(self, state: dict | None = None) -> None:
        db, self.connection = self.connection, None
        if db is None:
            return
        try:
            if state is not None:
                encoded = json.dumps(state)
                if self.original != encoded:
                    db.execute("INSERT OR REPLACE INTO state (id, value) VALUES (1, ?)", (encoded,))
                db.commit()
        finally:
            db.close()  # Rolls back an interrupted check, including a failed guest check.


@asynccontextmanager
async def license_state(path: Path):
    """Serialize checks across processes without blocking the GUI on disk or lock waits."""
    transaction = _Transaction(path)
    deadline = asyncio.get_running_loop().time() + 30
    try:
        try:
            while True:
                try:
                    state = await run_worker(transaction.begin)
                    break
                except sqlite3.OperationalError as error:
                    if (getattr(error, "sqlite_errorcode", None) not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)
                            or asyncio.get_running_loop().time() >= deadline):
                        raise
                    await run_worker(transaction.finish)
                    await asyncio.sleep(0.05)
        except (sqlite3.Error, OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError, OverflowError):
            raise LicenseStateError() from None
        yield state
        try:
            await run_worker(transaction.finish, state)
        except (sqlite3.Error, OSError, ValueError, TypeError, RecursionError, OverflowError):
            raise LicenseStateError() from None
    finally:
        if transaction.connection is not None:
            await run_worker(transaction.finish)
