"""Task-scoped numeric counters. No request headers, addresses or bodies are retained."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass


@dataclass
class Activity:
    started: int = 0
    finished: int = 0
    received: int = 0


_current: ContextVar[Activity | None] = ContextVar("transfer_activity", default=None)


@contextmanager
def observe(activity: Activity):
    token = _current.set(activity)
    try:
        yield
    finally:
        _current.reset(token)


async def measured_request(request, *args, **kwargs):
    activity = _current.get()
    if activity is None:
        return await request(*args, **kwargs)
    activity.started += 1
    try:
        response = await request(*args, **kwargs)
        if kwargs.get("stream"):
            # RAW range responses return as soon as headers arrive. Count only
            # consumed chunks, excluding bytes retained from a previous run.
            chunks = response.aiter_content

            async def measured_chunks(*params, **options):
                async for block in chunks(*params, **options):
                    activity.received += len(block)
                    yield block

            response.aiter_content = measured_chunks
        else:
            activity.received += getattr(response, "download_size", 0) or 0
        return response
    finally:
        activity.finished += 1
