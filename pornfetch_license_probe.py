#!/usr/bin/env python3
"""Privacy-preserving emergency licensing diagnostic for the Porn Fetch source checkout.

Run in repository root with its virtual environment:
  .venv/bin/python ~/Downloads/pornfetch_license_probe.py

The original licensing.sqlite3 is opened read-only and backed up into a private
TemporaryDirectory. All license-state mutations happen only in that copy.
The same signed key is transmitted to your existing licensing servers just as
Porn Fetch would do. This script prints no keys, request bodies, tokens, IDs,
file paths, remote error bodies, or exception messages.
"""
from __future__ import annotations

import asyncio
import json
import sqlite3
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace


def state_summary(db_path: Path) -> tuple[str, str, str, bool]:
    with sqlite3.connect(db_path) as db:
        row = db.execute("SELECT value FROM state WHERE id=1").fetchone()
    if not row:
        return ("no_record", "", "", False)
    state = json.loads(row[0])
    active = state.get("active")
    if not active:
        return ("no_active_license", "", "", False)
    rec = state.get("licenses", {}).get(active, {})
    return (
        "active_license_present",
        str(rec.get("blocked")),
        str(rec.get("failure")),
        bool(rec.get("emergency_permit")),
    )


async def diagnose(copy_dir: Path) -> None:
    from src.licensing import client as licensing_module
    from src.licensing.service import create_license_service

    # Force direct service routing for this diagnostic; no Tor preference changed.
    settings = SimpleNamespace(service_transport="direct")
    service = create_license_service(settings, state_path=copy_dir)
    core = service.core
    original_request = core.request
    original_verify = licensing_module.verify_emergency_permit
    events = {"primary": 0, "emergency": 0}

    async def traced_request(url: str, **kwargs):
        if url.startswith("https://licenses.pornfetch.to/"):
            label = "PRIMARY"
            events["primary"] += 1
        elif url == licensing_module.EMERGENCY_URL:
            label = "EMERGENCY"
            events["emergency"] += 1
        else:
            label = "OTHER"
        try:
            response = await original_request(url, **kwargs)
            print(f"{label}: HTTP {response.status_code}")
            return response
        except Exception as error:
            code = getattr(error, "code", None)
            print(f"{label}: exception={type(error).__name__}, curl_code={code!s}")
            raise

    def traced_verify(*args, **kwargs):
        try:
            result = original_verify(*args, **kwargs)
            print("EMERGENCY PERMIT: signature/claims verified")
            return result
        except Exception as error:
            print(f"EMERGENCY PERMIT: verification_exception={type(error).__name__}")
            raise

    core.request = traced_request
    licensing_module.verify_emergency_permit = traced_verify
    try:
        print("BEFORE:", state_summary(copy_dir / "licensing.sqlite3"))
        try:
            status = await service.check(force=True)
            print(f"RESULT: state={status.state}, allowed={status.allowed}, failure={status.failure}")
        except Exception as error:
            print(f"RESULT: exception={type(error).__name__} (details intentionally hidden)")
        print("AFTER:", state_summary(copy_dir / "licensing.sqlite3"))
        print(f"REQUEST COUNTS: primary={events['primary']}, emergency={events['emergency']}")
    finally:
        licensing_module.verify_emergency_permit = original_verify
        await service.close()


def main() -> int:
    if not (Path("src/licensing/client.py").is_file() and Path("src/licensing/production.json").is_file()):
        print("ERROR: Start this script in the Porn_Fetch repository root.")
        return 1
    from src.shared.paths import shared_data_dir
    original = shared_data_dir() / "licensing.sqlite3"
    if not original.is_file():
        print("ERROR: No existing licensing database found at the app's shared-data location.")
        return 1
    with tempfile.TemporaryDirectory(prefix="pf-license-diagnostic-") as temporary:
        target = Path(temporary) / "licensing.sqlite3"
        # SQLite's backup API creates a consistent snapshot even in WAL mode.
        with sqlite3.connect(f"file:{original}?mode=ro", uri=True) as source:
            with sqlite3.connect(target) as destination:
                source.backup(destination)
        asyncio.run(diagnose(Path(temporary)))
    print("DONE: Temporary database copy deleted. Original license data unchanged.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        print(f"ERROR: {type(error).__name__} (details intentionally hidden)")
        sys.exit(1)
