"""Prepare native public media for display, filtering, naming and export."""
from __future__ import annotations

import inspect
import logging
from typing import Any

from .media import VideoObject
from .media_errors import stops_listing
from .media_qualities import available_qualities
from .provider_metadata import author_name, collect_library_metadata, labels, native_media_id, text, value
from .provider_parsing import parse_length, parse_publish_date
from .provider_routing import PROVIDER_MODULES, eporner_video_id
from .public_media import first_media_value, require_public_media

logger = logging.getLogger(__name__)


async def _load_metadata(video: Any, provider: str, strict_language: bool | None) -> None:
    loaders = getattr(video, "loader_methods", {}) or {}
    if provider == "eporner":
        # Localized listing URLs may have a different prefix from canonical pages.
        if identifier := eporner_video_id(video.url):
            video.video_id = identifier
        if strict_language is None:
            config = getattr(getattr(video, "core", None), "configuration", None)
            strict_language = getattr(config, "strict_language", False)
        sources = ("html",) if strict_language else ("html", "api")
    elif provider == "redgifs":
        sources = ("api", "html")
    elif provider in {"beeg", "bellesa"} and "api" in loaders:
        sources = ("api",)
    else:
        sources = ("html",)
    for source in sources:
        if source in loaders:
            await video.load_sources(source)


async def _author(video: Any, provider: str) -> str:
    if provider == "porn":
        from .porn import author_name as scene_author
        return scene_author(video)
    if provider == "xhamster" and (names := labels(value(video, "pornstars"))):
        return ",".join(names)
    if name := author_name(video):
        return name

    # Avoid fetching profiles for missing optional metadata. Older XVideos and
    # YouPorn pages can still supply an author through a separate lookup.
    if provider in PROVIDER_MODULES and provider not in {"xvideos", "youporn"}:
        return text(value(video, "author")) or "N/A"
    if provider == "youporn" and not getattr(video, "author_link", True):
        return "N/A"
    for field in ("author", "get_author"):
        try:
            author = getattr(video, field, None)
            if callable(author):
                author = author()
            if inspect.isawaitable(author):
                author = await author
            if name := text(author if isinstance(author, str) else getattr(author, "name", None)):
                return name
        except Exception as error:
            if stops_listing(error):
                raise
            logger.debug("Optional %s lookup failed (%s)", field, type(error).__name__)
    return "N/A"


async def prepare_video(video: Any, provider: str, *, strict_language: bool | None = None) -> VideoObject:
    require_public_media(video)
    await _load_metadata(video, provider, strict_language)
    require_public_media(video)
    title = value(video, "title")
    identifier = native_media_id(value(video, "image_id") or value(video, "video_id"), title)
    duration = first_media_value(video, "length_seconds", "duration", "length", read=value)
    published = first_media_value(video, "publish_date", "created_at", "created_timestamp", "date_ago", read=value)
    tags = value(video, "tags") or value(video, "categories") or value(video, "action_tags")
    author = await _author(video, provider)
    qualities = await available_qualities(video, provider)
    require_public_media(video)
    prepared = VideoObject(
        url=str(video.url), title=str(title or identifier or "untitled"), author=author,
        length=parse_length(duration, video_source=provider), tags=labels(tags),
        thumbnail_url=str(value(video, "thumbnail_url") or value(video, "thumbnail") or value(video, "poster_url") or ""),
        video_id=identifier, publish_date=parse_publish_date(published),
        qualities=qualities, status="pending", source_video=video,
    )
    metadata = collect_library_metadata(provider, video, prepared)
    prepared.library_metadata = metadata
    if not identifier:
        # The library already extracts a stable ID from public URL paths and
        # hashes unrecognized paths, without tracking parameters or credentials.
        prepared.video_id = metadata.source_id
    return prepared
