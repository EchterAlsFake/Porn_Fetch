"""Compact public rows built only from fields already supplied by a provider."""

from .media import VideoObject
from .provider_metadata import author_name, native_media_id, public_url, source_identity, text
from .provider_parsing import parse_length
from .provider_routing import ContentKind, route_url
from .public_media import first_media_value, listed_value, require_public_media


def listing_video(media, provider: str) -> VideoObject | None:
    """Keep unknown fields empty. A URL alone needs the normal detail lookup."""
    require_public_media(media)
    title = listed_value(media, "title")
    url = listed_value(media, "url")
    if provider == "redgifs" and not title:
        # The public feed has captions, while the actual title belongs to
        # the watch page. Use a short row label until the user selects it.
        description = listed_value(media, "description")
        caption = description.strip() if isinstance(description, str) else ""
        title = caption.splitlines()[0][:160] if caption else listed_value(media, "video_id")
    if not isinstance(title, str) or not title.strip() or not isinstance(url, str) or not url:
        return None
    # A deferred row must be resolvable by its public URL, even after restart.
    try:
        route = route_url(url)
    except ValueError:
        return None
    if route.provider != provider or route.kind != ContentKind.VIDEO:
        return None

    identifier = native_media_id(listed_value(media, "image_id") or listed_value(media, "video_id"), title)
    if not identifier:
        page = public_url(url)
        if not page:
            return None
        _, identifier = source_identity(provider, page)
    author = author_name(media, read=listed_value) or text(listed_value(media, "author"))
    thumbnail = first_media_value(media, "thumbnail_url", "thumbnail", "poster_url")
    return VideoObject(
        url=url, title=title, author=author or "", video_id=identifier,
        thumbnail_url=thumbnail if isinstance(thumbnail, str) else "",
        length=parse_length(first_media_value(media, "length_seconds", "duration", "length"), video_source=provider),
        tags=None, publish_date=None, qualities=[], status="pending",
    )
