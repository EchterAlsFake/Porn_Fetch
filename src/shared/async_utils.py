"""Cancellation handling for work that must release its resources before returning."""
import asyncio
from contextlib import aclosing, nullcontext


def closing_stream(stream):
    """Provider streams may be plain async iterables without an aclose hook."""
    return aclosing(stream) if callable(getattr(stream, "aclose", None)) else nullcontext(stream)


async def wait_for_completion(task: asyncio.Future, on_cancel=None):
    """Join an owned task even across repeated cancellation of the waiter."""
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        if on_cancel is not None:
            on_cancel()
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                continue
            except Exception:
                break
        if not task.cancelled():
            task.exception()
        raise
