"""Drain writers before closing their services and relocating local history."""

import asyncio
import shutil
from pathlib import Path

from src.backend import clients
from src.backend.update_service import service_core
from src.shared.tor_runtime import runtime


def move_database(source: Path, destination: Path) -> None:
    if not source.is_dir() or destination.exists() or destination.is_relative_to(source):
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(source), str(destination))


async def stop_tasks(backend) -> None:
    downloads = set(backend._download_tasks.values())
    for job in tuple(backend._download_tasks):
        backend.stop_download(job)
    background = backend._background_tasks - downloads
    if backend._proxy_test_task is not None:
        background.add(backend._proxy_test_task)
    for task in background:
        task.cancel()
    await asyncio.gather(*background, return_exceptions=True)

    if downloads:
        _, pending = await asyncio.wait(downloads, timeout=30)
        if pending:
            backend.logger.warning("Cancelling %d downloads after shutdown grace period", len(pending))
            for task in pending:
                task.cancel()
        await asyncio.gather(*downloads, return_exceptions=True)


async def shutdown_services(backend, settings) -> None:
    """A failed close must not prevent unrelated services from being closed."""
    async def close(name, operation):
        try:
            await operation()
            return True
        except (Exception, asyncio.CancelledError):
            backend.logger.exception("Could not close %s", name)
            return False

    creators = backend.creator_bridge
    if creators is not None:
        await close("creator workers", creators.stop)
    await close("background tasks", lambda: stop_tasks(backend))
    recovery = getattr(backend, "_download_recovery", None)
    if recovery is not None:
        await close("download recovery", recovery.close)
    if creators is not None:
        await close("creator library", creators.close)

    database = backend.database_bridge
    database_closed = database is None or await close("database service", database.close)
    try:
        settings.sync()
    except Exception:
        backend.logger.exception("Could not persist settings")
        database_closed = False

    await close("network clients", clients.close_all_clients)
    await close("update transport", service_core.close)
    await close("Tor", lambda: asyncio.to_thread(runtime.stop))
    if backend._license_bridge is not None:
        await close("license service", backend._license_bridge.close)

    move = backend._pending_pocketbase_move
    if database_closed and move is not None:
        source, destination = move
        if destination == Path(settings.pocketbase_data_path).expanduser().resolve():
            await close("pending database move", lambda: asyncio.to_thread(move_database, source, destination))
