"""Public listing limits and tracked-model discovery for both terminal modes."""
from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import aclosing
from typing import Any

from src.shared.access import public_collection_items
from src.shared.file_io import run_worker
from src.shared.media import VideoObject
from src.shared.media_errors import raise_page_error, stops_listing
from src.shared.provider_routing import unwrap_scrape_result
from src.shared.public_media import listed_value, require_public_media

from .model_store import ModelStore, tracked_video
from .providers import ClientPool


def set_position(media: VideoObject, index: int, origin: str = "") -> None:
    media.index = index
    if origin:
        media.origin_iterator_url = origin
        media.origin_iterator_name = media.author or origin


async def collection_items(
    pool: ClientPool, url: str, premium: bool, limit: int, *, profile_mode: str | None = None,
) -> AsyncIterator[tuple[int, Any]]:
    """Apply both limits before filtering, without pulling one extra result."""
    stream = pool.media_stream(url, pages=5, raw_results=True, profile_mode=profile_mode)
    items = public_collection_items(stream, premium)
    async with aclosing(items):
        for index in range(1, limit + 1):
            try:
                item = await anext(items)
            except StopAsyncIteration:
                return
            raise_page_error(item)
            yield index, item


async def scan_model(
    pool: ClientPool, store: ModelStore, url: str, premium: bool, limit: int,
    on_error: Callable[[Exception, int], Awaitable[None]] | None = None,
    *, profile_mode: str | None = None,
) -> int:
    """Collect only public URLs already present in the listing, without detail lookups."""
    urls = []
    items = collection_items(pool, url, premium, limit, profile_mode=profile_mode)
    async with aclosing(items):
        while True:
            try:
                index, result = await anext(items)
            except StopAsyncIteration:
                break
            except Exception:
                if urls and on_error is not None:
                    await run_worker(store.update_pending, url, urls)
                raise
            try:
                video = unwrap_scrape_result(result)
                require_public_media(video)
                link = listed_value(video, "url")
                if not link:
                    raise ValueError("Missing video URL")
                if on_error is not None:
                    # In best-effort mode reject bad rows individually before the atomic merge.
                    tracked_video(str(link))
                urls.append(str(link))
            except Exception as error:
                if on_error is None:
                    raise
                await on_error(error, index)
                if stops_listing(error):
                    break
    return await run_worker(store.update_pending, url, urls)
