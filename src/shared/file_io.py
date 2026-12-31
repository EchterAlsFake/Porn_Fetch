"""Atomic file publication and cancellation-safe worker I/O."""
import asyncio
import os
import shutil
import tempfile
from pathlib import Path

from .async_utils import wait_for_completion


async def run_worker(function, *args, on_cancel=None, **kwargs):
    """Wait for a worker to release its files before propagating cancellation."""
    return await wait_for_writer(asyncio.to_thread(function, *args, **kwargs), on_cancel)


async def wait_for_writer(operation, on_cancel):
    """Stop cooperatively so cancelling a task cannot detach a writer thread."""
    return await wait_for_completion(asyncio.create_task(operation), on_cancel)


def private_backup(path: Path) -> Path:
    """Keep an exact private copy before replacing a partially recoverable file."""
    descriptor, name = tempfile.mkstemp(prefix=f"{path.name}.", suffix=".bak", dir=path.parent)
    backup = Path(name)
    try:
        with os.fdopen(descriptor, "wb") as target, path.open("rb") as source:
            shutil.copyfileobj(source, target)
            target.flush()
            os.fsync(target.fileno())
    except OSError:
        backup.unlink(missing_ok=True)
        raise
    return backup


def atomic_write(path: Path, data: bytes, *, durable: bool = False) -> None:
    descriptor, temporary = tempfile.mkstemp(prefix=".pornfetch-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            stream.flush()
            if durable:
                os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def image_extension(data: bytes) -> str | None:
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return ".gif"
    if data[4:12] in (b"ftypavif", b"ftypavis"):
        return ".avif"
    return None
