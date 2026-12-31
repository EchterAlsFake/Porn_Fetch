"""Public playback rules shared by the GUI and CLI."""

import inspect
import re
from copy import deepcopy
from dataclasses import replace
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from base_api import is_resource_gone
from base_api.modules.errors import AccessDeniedError, RegionBlocked

from .errors import provider_errors
from .media import VideoObject
from .provider_parsing import parse_length

RESTRICTED_HOSTS = frozenset({
    "pornhubpremium.com", "xvideos.red", "xhamsterpremium.com", "faphouse.com",
    "bellesaplus.co", "bellesaplus.com",
})
RESTRICTED_MESSAGE = "Porn Fetch downloads only publicly available media. This item is paid or restricted."
UNAVAILABLE_MESSAGE = (
    "The website did not provide a downloadable video while signed out. "
    "It may be paid, private, or no longer available."
)


class RestrictedMediaError(ValueError):
    def __init__(self) -> None:
        super().__init__(RESTRICTED_MESSAGE)


class PublicMediaUnavailableError(ValueError):
    def __init__(self) -> None:
        super().__init__(UNAVAILABLE_MESSAGE)


def restricted_host(url: str) -> bool:
    host = (urlsplit(url).hostname or "").casefold().rstrip(".")
    return any(host == domain or host.endswith("." + domain) for domain in RESTRICTED_HOSTS)


def restricted_url(url: str) -> bool:
    parsed = urlsplit(url)
    return parsed.username is not None or parsed.password is not None or restricted_host(url)


def check_public_host(url: str) -> None:
    if restricted_url(url):
        raise RestrictedMediaError()


def page_url_parts(url: str):
    """Check page addresses independently of provider and guest access rules."""
    parts = urlsplit(url)
    if (parts.scheme not in {"http", "https"} or not parts.hostname or parts.port not in (None, 80, 443)
            or not url.isprintable() or "\\" in parts.netloc or any(c.isspace() for c in parts.netloc)):
        raise ValueError("Invalid public media URL.")
    if parts.username is not None:
        raise RestrictedMediaError()
    return parts


def public_url_parts(url: str):
    parts = page_url_parts(url)
    check_public_host(url)
    return parts


def account_media(media) -> bool:
    return getattr(getattr(media, "core", None), "account_only", False) is True


def listed_value(media, name, default=None):
    """Read already loaded listing data without fetching authenticated details."""
    fields = getattr(type(media), "__dataclass_fields__", None)
    if fields is not None and name not in fields:
        return default
    check = getattr(type(media), "is_field_loaded", None)
    if check is not None and not check(media, name):
        return default
    value = getattr(media, name, default)
    if inspect.iscoroutine(value):
        value.close()
        return default
    return default if value is None or callable(value) or inspect.isawaitable(value) else value


def first_media_value(media, *names, read=listed_value):
    """Read aliases lazily, preserving real zero durations and timestamps."""
    for name in names:
        value = read(media, name)
        if value is not None and value != "":
            return value
    return None


def restricted_media(media) -> bool:
    return (listed_value(media, "is_premium") is True or listed_value(media, "is_private") is True
            or (type(media).__module__.startswith("redgifs_api.") and listed_value(media, "published") is False)
            or any(restricted_url(url) for field in ("url", "resolved_url")
                   if isinstance(url := listed_value(media, field), str)))


def require_public_media(media) -> None:
    if account_media(media) or restricted_media(media):
        raise RestrictedMediaError()


def porntrex_image_fragment(parts) -> str:
    """Keep the numeric photo identity when stripping private URL parameters."""
    if (parts.hostname in {"porntrex.com", "www.porntrex.com"}
            and re.fullmatch(r"/albums/[0-9]+/[^/]+/?", parts.path)
            and re.fullmatch(r"image-[0-9]+", parts.fragment)):
        return parts.fragment
    return ""


def public_media_query(parts) -> str:
    """Keep watch IDs only on the provider that requires them."""
    host = parts.hostname or ""
    pornhub = any(host == domain or host.endswith("." + domain)
                  for domain in ("pornhub.com", "pornhubpremium.com"))
    if pornhub and parts.path.rstrip("/") in {"/view_video.php", "/video/show"}:
        for key, val in parse_qsl(parts.query):
            if key == "viewkey":
                return urlencode({key: val})
    return ""


def guest_account_url(url: str) -> str:
    """Keep the watch identifier while discarding account query data."""
    parts = urlsplit(url)
    return urlunsplit(("https", parts.hostname or "", parts.path, public_media_query(parts), porntrex_image_fragment(parts)))


def persistence_snapshot(video: VideoObject) -> VideoObject:
    """Detach mutable queue metadata and strip account URL parameters before storage."""
    url = guest_account_url(video.url) if video.is_from_account else video.url
    return replace(
        video, url=url, video_id=url if video.video_id == video.url else video.video_id,
        tags=deepcopy(video.tags), qualities=deepcopy(video.qualities),
        missing_segments=deepcopy(video.missing_segments), file_fingerprint=deepcopy(video.file_fingerprint),
        source_video=None, thumbnail_data=None,
    )


def account_video_row(media, provider: str) -> VideoObject:
    url = guest_account_url(str(listed_value(media, "url", "")))
    video_id = str(listed_value(media, "video_id") or listed_value(media, "image_id", ""))
    length = first_media_value(media, "length_seconds", "duration", "length")
    return VideoObject(
        url=url, title=str(listed_value(media, "title", video_id or "Untitled video")),
        author=str(listed_value(media, "author_name", "")), length=parse_length(length, video_source=provider),
        tags=None, thumbnail_url="", video_id=video_id, publish_date=None, qualities=[], status="pending",
        is_from_account=True, provider_restricted=restricted_media(media),
    )


def rejected_public_media(error: BaseException) -> bool:
    for current in provider_errors(error, include_context=True):
        if isinstance(current, (RestrictedMediaError, PublicMediaUnavailableError, AccessDeniedError, RegionBlocked)):
            return True
        if is_resource_gone(current):
            return True
        status = getattr(current, "status_code", None) or getattr(getattr(current, "response", None), "status_code", None)
        if status in {401, 403, 404, 410, 451}:
            return True
    return False
