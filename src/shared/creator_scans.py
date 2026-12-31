"""Strict, listing-only traversal of the providers' unified pagination API."""
from urllib.parse import parse_qs, urlsplit

from .async_utils import closing_stream
from .creator_urls import identity
from .provider_routing import listing_config, pornhub_streams, redgifs_image, redgifs_listing, unwrap_scrape_result
from .public_media import listed_value


async def discover(target, route, *, iterator_config=None, progress=None):
    """Traverse from page one once, without loading every video's player page.

    Native PaginatedStreams expose a terminal summary. Provider async-generator
    facades use the strict all-pages contract: errors must raise/yield and ordinary
    exhaustion is successful. No finite page limit or custom skip handler is used.
    """
    config = listing_config(iterator_config)
    options = dict(pages="all", start_page=1, iterator_config=config)
    if hasattr(target, "__aiter__"):
        streams = (target,)  # XVideos constructs its playlist stream in the resolver.
    elif route.provider == "pornhub" and route.profile_mode in {"both", "uploads"} and hasattr(target, "get_uploads"):
        streams = pornhub_streams(target, route.profile_mode, **options)
    else:
        name = redgifs_listing(target) if route.provider == "redgifs" else next(
            (n for n in ("get_videos", "videos") if callable(getattr(target, n, None))), None)
        if name is None:
            raise ValueError("This source does not expose a video listing.")
        if route.provider == "youjizz" and "/profile/user/" in route.url:
            options["sort"] = parse_qs(urlsplit(route.url).query).get("order", ["recent"])[0]
        streams = (getattr(target, name)(**options),)
    seen = set()
    completed_pages = 0
    progress = progress if progress is not None else {}
    for stream in streams:
        async with closing_stream(stream):
            async for result in stream:
                page_index = getattr(result, "page_index", None)
                if isinstance(page_index, int):
                    progress["pages"] = max(progress.get("pages", 0), completed_pages + page_index + 1)
                video = unwrap_scrape_result(result)
                if route.provider == "redgifs" and redgifs_image(video):
                    continue
                if route.provider == "porn" and urlsplit(listed_value(video, "link_url", "")).path.startswith("/out/"):
                    continue
                key = identity(route.provider, video.url, listed_value(video, "video_id"))
                if key in seen:
                    continue
                seen.add(key)
                yield key, video
        summary = getattr(stream, "summary", None)
        if summary is not None:
            progress["pages"] = max(progress.get("pages", 0), completed_pages + getattr(summary, "pages", 0))
        completed_pages = progress.get("pages", completed_pages)
        if summary is not None and not summary.exhausted:
            raise ValueError(f"Source traversal is {summary.status}; the listing is incomplete.")
