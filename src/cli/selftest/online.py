"""Opt-in provider diagnostics that perform real network requests."""
from __future__ import annotations

import asyncio
import time
from contextlib import aclosing

from src.shared.error_reporting import redact_log_text
from src.shared.media_preparation import prepare_video

from ..providers import ClientPool, route_url
from .models import TestResult


async def gallery_metadata(album) -> list[str]:
    title = getattr(album, "title", None)
    if not isinstance(title, str) or not title.strip() or title == "Untitled":
        raise AssertionError("Gallery has no meaningful title")
    images = await album.get_all_images()
    if not images or not all(isinstance(url, str) and url.startswith(("https://", "http://")) for url in images):
        raise AssertionError("Gallery has no usable image URLs")
    return images


def _error(error: Exception, timeout: float) -> str:
    if isinstance(error, (TimeoutError, asyncio.TimeoutError)):
        return f"Timed out after {timeout:.0f}s"
    return (redact_log_text(error, hide_urls=True).strip() or type(error).__name__).splitlines()[0][:160]


async def test_video(name: str, url: str, pool: ClientPool, timeout: float = 60.0) -> TestResult:
    started = time.perf_counter()
    try:
        async def load():
            route, source = await pool.resolve(url)
            return await prepare_video(source, route.provider)

        media = await asyncio.wait_for(load(), timeout)
        assert media.title and media.title != "Untitled"
        assert media.qualities
        details = f"{media.title[:35]} | {media.qualities}"
        return TestResult("Provider", name, url, True, details, time.perf_counter() - started)
    except Exception as error:
        return TestResult("Provider", name, url, False, "", time.perf_counter() - started, _error(error, timeout))


async def test_gallery(name: str, url: str, pool: ClientPool, timeout: float = 60.0) -> TestResult:
    started = time.perf_counter()
    try:
        async with asyncio.timeout(timeout):
            _route, album = await pool.resolve(url)
            images = await gallery_metadata(album)
        return TestResult("Gallery", name, url, True, f"{len(images)} image URLs", time.perf_counter() - started)
    except Exception as error:
        return TestResult("Gallery", name, url, False, "", time.perf_counter() - started, _error(error, timeout))


async def test_stream(category: str, name: str, url: str, pool: ClientPool, timeout: float = 60.0) -> TestResult:
    started = time.perf_counter()
    try:
        async def first_item():
            async with aclosing(pool.media_stream(url, pages=1)) as stream:
                return await anext(stream, None)

        item = await asyncio.wait_for(first_item(), timeout)
        assert item is not None
        route = route_url(url)
        return TestResult(category, name, url, True, f"{route.kind.value}: first item loaded", time.perf_counter() - started)
    except Exception as error:
        return TestResult(category, name, url, False, "", time.perf_counter() - started, _error(error, timeout))
