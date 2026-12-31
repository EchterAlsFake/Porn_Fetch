"""Resolve playable renditions once for both the GUI and CLI."""
from __future__ import annotations

import inspect
from collections.abc import Iterable
from typing import Any

from base_api.modules.static_functions import normalize_qualities

from .download_options import is_porntrex_image, porntrex_image_qualities
from .provider_metadata import value
from .provider_routing import media_provider


def _heights(values) -> list[int]:
    # A provider may expose one label. Never read its digits as separate streams.
    if isinstance(values, (str, int)):
        values = [values]
    if not isinstance(values, Iterable) or isinstance(values, (bytes, bytearray)):
        return []
    return normalize_qualities(values)


async def available_qualities(video: Any, provider: str | None = None) -> list[int]:
    """Return unique ascending heights, loading deferred playback only when needed."""
    provider = provider or media_provider(video)
    if "playback" in (getattr(video, "loader_methods", None) or {}):
        await video.load_sources("playback")
    if is_porntrex_image(video):
        return await porntrex_image_qualities(video)
    if provider == "youjizz":
        from .youjizz import available_qualities as renditions
        return await renditions(video)
    if provider == "porn":
        from .porn import available_qualities as renditions
        return await renditions(video)
    if provider == "redgifs":
        from .redgifs import available_qualities as renditions
        return await renditions(video)
    if provider == "bellesa":
        await video.load_fields("available_qualities")
        return _heights(video.available_qualities)
    if provider == "pornhat":
        return _heights(await video.get_available_qualities())
    if provider == "porndoe":
        # The downloader uses the progressive files even if HLS is also listed.
        await video.load_fields("video_qualities")
        return _heights(video.video_qualities)
    if value(video, "is_hls") is False:
        # YouPorn's single MP4 has no verifiable resolution.
        return []
    if master := value(video, "m3u8_base_url"):
        core = getattr(video, "core", None) or video.client.core
        return _heights(await core.list_available_qualities(master))

    # Eporner and XFreeHD expose a method, other providers have lazy fields.
    if "video_qualities" in getattr(video, "__dataclass_fields__", {}):
        await video.load_fields("video_qualities")
    for field in ("video_qualities", "available_qualities"):
        qualities = getattr(video, field, None)
        if callable(qualities):
            qualities = qualities()
        if inspect.isawaitable(qualities):
            qualities = await qualities
        if heights := _heights(qualities):
            return heights
    return []


def permitted_quality(video, preferred, available, premium: bool) -> str:
    """Only request concrete, permitted streams. YouPorn also has a single unlabeled MP4."""
    from .media import select_allowed_quality

    if media_provider(video) == "youporn" and getattr(video, "is_hls", None) is False:
        return "best" if premium else ""
    return select_allowed_quality(preferred, _heights(available), premium)


async def provider_quality(video, selected: str) -> str | int:
    """Map the approved height to the provider's download label."""
    provider = media_provider(video)
    if provider == "redgifs":
        # Keep the actual height through checkpointing and signed URL renewal.
        from .redgifs import selected_height
        return await selected_height(video, selected)
    if provider == "youjizz":
        from .youjizz import quality_label
        return await quality_label(video, selected)
    if provider == "xfreehd":
        from .media import xfreehd_quality
        return xfreehd_quality(selected)
    return selected
