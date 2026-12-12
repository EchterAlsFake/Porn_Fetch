"""Provider-neutral media preparation for terminal and batch consumers."""
from __future__ import annotations

import inspect
import logging
import re
from datetime import datetime
from typing import Any

from src.shared.download_options import is_porntrex_image, porntrex_image_qualities
from src.shared.media import VideoObject
from src.shared.provider_parsing import parse_length, parse_publish_date
from src.shared.public_media import require_public_media

logger = logging.getLogger(__name__)


async def prepare_video(video: Any, provider: str) -> VideoObject:
    require_public_media(video)
    loaders = getattr(video, "loader_methods", {}) or {}
    source = "api" if provider in {"beeg", "redgifs", "bellesa"} and "api" in loaders else "html"
    if source in loaders:
        await video.load_sources(source)
    if provider == "redgifs":
        await video.load_sources("html")
    config = _value(_value(video, "core"), "configuration")
    if provider == "eporner" and "api" in loaders and not getattr(config, "strict_language", False):
        await video.load_sources("api")
    require_public_media(video)

    title = _value(video, "title") or _value(video, "video_id") or "Untitled"
    author = await _author(video, provider)
    qualities = await available_qualities(video)
    tags = _value(video, "tags") or _value(video, "categories") or _value(video, "action_tags") or []
    if isinstance(tags, str):
        tags = [item.strip() for item in tags.split(",") if item.strip()]
    elif isinstance(tags, dict):
        tags = list(tags)
    else:
        tags = [str(item) for item in (tags or [])]

    length = _value(video, "length_seconds") or _value(video, "duration") or _value(video, "length")
    prepared = VideoObject(
        url=str(_value(video, "url") or ""),
        title=str(title or "Untitled"),
        author=str(author or "N/A"),
        length=parse_length(length, video_source=provider),
        tags=tags,
        thumbnail_url=str(
            _value(video, "thumbnail_url") or _value(video, "thumbnail") or ""
        ),
        video_id=str(_value(video, "video_id") or _value(video, "image_id") or title),
        publish_date=_date(_value(video, "publish_date") or _value(video, "created_at")
                           or _value(video, "created_timestamp") or _value(video, "date_ago")),
        qualities=qualities,
        status="pending",
        source_video=video,
    )
    from src.shared.provider_metadata import collect_library_metadata
    prepared.library_metadata = collect_library_metadata(provider, video, prepared)
    return prepared


async def available_qualities(video: Any) -> list[int]:
    if is_porntrex_image(video):
        return await porntrex_image_qualities(video)
    if type(video).__module__.split(".", 1)[0] == "youjizz_api":
        from src.shared.youjizz import available_qualities as youjizz_qualities
        return await youjizz_qualities(video)
    if type(video).__module__.split(".", 1)[0] == "porn_api":
        from src.shared.porn import available_qualities as porn_qualities
        return await porn_qualities(video)
    if type(video).__module__.split(".", 1)[0] == "bellesa_api":
        await video.load_fields("available_qualities")
        return list(video.available_qualities or [])
    if type(video).__module__.split(".", 1)[0] == "redgifs_api":
        from src.shared.redgifs import available_qualities as redgifs_qualities
        return await redgifs_qualities(video)
    if type(video).__module__.split(".", 1)[0] == "pornhat_api":
        # Pornhat resolves its player redirects in a separate lazy media source.
        return await video.get_available_qualities()
    if type(video).__module__.split(".", 1)[0] == "porndoe_api":
        await video.load_fields("video_qualities")
        return sorted({int(item) for item in video.video_qualities or []})
    if _value(video, "is_hls") is False:
        # The YouPorn API exposes one preselected MP4, with no quality variants.
        # Do not send a direct MP4 URL to the HLS manifest parser.
        return []
    hls = _value(video, "m3u8_base_url")
    if hls:
        core = _value(video, "core") or _value(_value(video, "client"), "core")
        return sorted({int(item) for item in await core.list_available_qualities(hls)})

    qualities = _value(video, "video_qualities")
    if callable(qualities):
        # Eporner and XFreeHD expose a method over already-loaded HTML fields,
        # not a BaseMedia field that can be passed to load_fields().
        values = qualities()
    else:
        if "video_qualities" in getattr(video, "__dataclass_fields__", {}):
            await video.load_fields("video_qualities")
        values = _value(video, "video_qualities") or _value(video, "available_qualities") or []
    if inspect.isawaitable(values):
        values = await values
    result: set[int] = set()
    for item in values or []:
        match = re.search(r"\d+", str(item))
        if match:
            result.add(int(match.group()))
    return sorted(result)


async def _author(video: Any, provider: str) -> str:
    if provider == "porn":
        from src.shared.porn import author_name
        return author_name(video)
    if provider == "youjizz":
        return str(_value(video, "author_name") or "N/A")
    if provider == "bellesa":
        return str(_value(video, "author") or "N/A")
    # 1. Author information dictionary (e.g. PornHub)
    info = _value(video, "author_information")
    if isinstance(info, dict) and info.get("name"):
        return str(info["name"])

    # 2. Direct string fields
    for field in ("author_name", "uploader", "uploader_name"):
        val = _value(video, field)
        if isinstance(val, str) and val.strip():
            return val.strip()

    # 3. Pornstars list (e.g. XHamster)
    pornstars = _value(video, "pornstars")
    if pornstars:
        if isinstance(pornstars, (list, tuple, set)):
            names = [str(p) for p in pornstars if p]
            if names:
                return ", ".join(names)
        elif isinstance(pornstars, str) and pornstars.strip():
            return pornstars.strip()

    # 4. Check video.author (could be str, coroutine, property, or method)
    author_attr = getattr(video, "author", None)
    if author_attr is not None:
        try:
            val = author_attr() if callable(author_attr) else author_attr
            if inspect.isawaitable(val):
                val = await val
            if isinstance(val, str) and val.strip():
                return val.strip()
            name = getattr(val, "name", None)
            if name and isinstance(name, str) and name.strip():
                return name.strip()
        except Exception as error:
            logger.debug("Provider author property failed: %s", type(error).__name__)

    # 5. Check video.get_author (e.g. XVideos)
    getter = getattr(video, "get_author", None)
    if getter is not None:
        try:
            val = getter() if callable(getter) else getter
            if inspect.isawaitable(val):
                val = await val
            if isinstance(val, str) and val.strip():
                return val.strip()
            name = getattr(val, "name", None)
            if name and isinstance(name, str) and name.strip():
                return name.strip()
        except Exception as error:
            logger.debug("Provider get_author failed: %s", type(error).__name__)

    return "N/A"


def _value(value: Any, name: str) -> Any:
    try:
        return getattr(value, name, None)
    except Exception as error:
        logger.debug("Provider attribute %s failed: %s", name, type(error).__name__)
        return None


def _date(value: Any) -> datetime | None:
    return parse_publish_date(value)
