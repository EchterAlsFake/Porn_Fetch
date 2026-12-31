"""Bounded async iteration with cooperative worker cleanup."""
from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine
from typing import Any, TypeVar, cast

from src.shared.access import MAX_CONCURRENCY

T = TypeVar("T")
R = TypeVar("R")


def validate_concurrency(value: int, name: str = "concurrency") -> None:
    if type(value) is not int or not 1 <= value <= MAX_CONCURRENCY:
        raise ValueError(f"{name} must be an integer between 1 and {MAX_CONCURRENCY}")


async def run_until_stopped(operation: Callable[[], Coroutine[Any, Any, None]], stop: asyncio.Event) -> None:
    """Stop an in-flight operation and join it before returning to the caller."""
    if stop.is_set():
        return
    work = asyncio.create_task(operation())
    stopped = asyncio.create_task(stop.wait())
    try:
        await asyncio.wait((work, stopped), return_when=asyncio.FIRST_COMPLETED)
        if work.done():
            work.result()
    finally:
        stopped.cancel()
        work.cancel()
        await asyncio.gather(work, stopped, return_exceptions=True)


async def run_workers(
    items: AsyncIterator[T], operation: Callable[[T], Awaitable[None]], concurrency: int,
) -> None:
    """Stream items with bounded prefetch. Stop handing out work on the first failure."""
    validate_concurrency(concurrency)
    queue: asyncio.Queue[T] = asyncio.Queue(maxsize=concurrency)
    closing = False

    async def produce() -> None:
        nonlocal closing
        try:
            async for item in items:
                await queue.put(item)
        except BaseException:
            queue.shutdown(immediate=True)
            raise
        finally:
            close = getattr(items, "aclose", None)
            if close is not None:
                closing = True
                try:
                    await close()
                except BaseException:
                    queue.shutdown(immediate=True)
                    raise
        queue.shutdown()

    async def consume() -> None:
        worker = asyncio.current_task()
        while True:
            try:
                item = await queue.get()
            except asyncio.QueueShutDown:
                return
            try:
                await operation(item)
                # A handler may catch cancellation to persist partial work. Propagate
                # it so the producer cannot be stranded with no consumers.
                if worker is not None and worker.cancelling():
                    raise asyncio.CancelledError
            except BaseException:
                # Close admission here, before gather gets another event-loop turn.
                queue.shutdown(immediate=True)
                raise
            finally:
                queue.task_done()

    producer = asyncio.create_task(produce())
    workers = []
    try:
        workers.extend(asyncio.create_task(consume()) for _ in range(concurrency))
        # Keep iterator cleanup in its original task, even if the caller cancels.
        await asyncio.gather(asyncio.shield(producer), *workers)
    finally:
        if not closing:
            producer.cancel()
        for worker in workers:
            if not worker.cancelling():
                worker.cancel()
        await asyncio.gather(producer, *workers, return_exceptions=True)


async def bounded_map(
    items: list[T], operation: Callable[[T], Awaitable[R]], concurrency: int,
) -> list[R]:
    """Preserve input order without creating one task per item."""
    validate_concurrency(concurrency)
    if not items:
        return []
    results: list[R | None] = [None] * len(items)

    async def indexed_items():
        for index, item in enumerate(items):
            yield index, item

    async def dispatch(indexed: tuple[int, T]) -> None:
        index, item = indexed
        results[index] = await operation(item)

    await run_workers(indexed_items(), dispatch, min(concurrency, len(items)))
    return cast(list[R], results)
