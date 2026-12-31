"""Explicit metadata mappings for the audited providers; never load another source."""
from __future__ import annotations

import hashlib
import html
import inspect
import math
import re
from urllib.parse import urljoin, urlsplit, urlunsplit

from base_api.modules.errors import DataNotLoadedError

from .library_metadata import Credit, LibraryMetadata
from .media_identity import public_video_id, short_path
from .provider_parsing import absolute_date, parse_duration_seconds
from .provider_routing import PROVIDER_MODULES
from .public_media import porntrex_image_fragment, public_media_query, public_url_parts

# Fields refer to the native video, not VideoObject.author (whose role varies).
PROVIDER_FIELDS = {
    "beeg": (None, "duration", "publish_date", "author", "tags", None, "thumbnail"),
    "bellesa": ("description", "duration", "publish_date", None, "tags", "categories", "thumbnail_url"),
    "empflix": ("description", "duration", "publish_date", "author_name", "tags", "categories", "thumbnail_url"),
    "eporner": ("description", "length_seconds", "publish_date", "uploader", "tags", "categories", "thumbnail"),
    "porn": (None, "duration", None, None, "tags", None, "thumbnail_url"),
    "porndoe": ("description", "duration", "publish_date", None, "tags", "categories", "thumbnail_url"),
    "pornhat": ("description", "duration", "publish_date", None, "tags", None, "thumbnail_url"),
    "pornhub": ("description", "duration", "publish_date", "author_name", "tags", "categories", "thumbnail"),
    "porntrex": ("description", "duration", "publish_date", "author", "tags", "categories", "thumbnail"),
    "redgifs": ("description", "duration", "publish_date", "author", "tags", None, "thumbnail_url"),
    "redtube": (None, "duration", "publish_date", "author_name", "tags", "categories", "thumbnail"),
    "spankbang": ("description", "length", None, "author", "tags", None, "thumbnail"),
    "thumbzilla": ("description", "duration", "publish_date", "author_name", None, None, "thumbnail"),
    "tnaflix": ("description", "duration", "publish_date", "author_name", "tags", "categories", "thumbnail_url"),
    "tube8": ("description", "duration", "publish_date", "author_name", None, None, "thumbnail"),
    "xfreehd": (None, "length", "publish_date", "author", "tags", "categories", "thumbnail"),
    "xhamster": ("description", "duration", "created_timestamp", "uploader_name", "tags", "categories", "thumbnail"),
    "xnxx": ("description", "length", "publish_date", "author", "tags", None, "thumbnail"),
    "xvideos": ("description", "length", "publish_date", "author_name", "tags", None, "thumbnail_url"),
    "youporn": (None, "length", "publish_date", "uploader_name", "tags", "categories", "thumbnail"),
    "youjizz": ("description", "duration", "publish_date", "author_name", "tags", None, "thumbnail_url"),
}
CAST_FIELDS = {
    "bellesa": "pornstars", "empflix": "pornstars", "porn": "pornstars_names",
    "porndoe": "pornstars", "pornhat": "pornstars", "pornhub": "pornstars",
    "redtube": "pornstars_names", "tnaflix": "pornstars", "xhamster": "pornstars",
    "eporner": "performers", "xvideos": "performers", "youporn": "performers",
}


def value(source, name):
    if not name:
        return None
    try:
        # Some APIs expose async properties. Inspect first to avoid creating an
        # unawaited coroutine or interpreting a generator as descriptive data.
        descriptor = inspect.getattr_static(source, name, None)
        if isinstance(descriptor, property) and inspect.iscoroutinefunction(descriptor.fget):
            return None
        result = getattr(source, name, None)
    except (AttributeError, RuntimeError, DataNotLoadedError):
        return None
    if inspect.iscoroutine(result):
        result.close()
        return None
    return None if callable(result) or inspect.isawaitable(result) else result


def text(raw) -> str | None:
    if not isinstance(raw, str):
        return None
    result = html.unescape(re.sub(r"<[^>]+>", " ", raw))
    result = " ".join(result.split())
    return None if result.casefold() in {"", "n/a", "none", "null", "not available"} else result


def author_name(source, *, read=value) -> str | None:
    """Prefer a usable display name without requesting another profile."""
    info = read(source, "author_information")
    if isinstance(info, dict) and (name := text(info.get("name"))):
        return name
    for field in ("author_name", "uploader", "uploader_name"):
        if name := text(read(source, field)):
            return name
    return None


def public_url(raw, base="", *, artwork=False) -> str | None:
    if not isinstance(raw, str) or not raw.strip() or not raw.isprintable():
        return None
    try:
        url = public_url_parts(urljoin(base, raw.strip()))
    except ValueError:
        return None
    # Signed thumbnail links are transient. Only portable page IDs belong in JSON.
    query = url.query if artwork else public_media_query(url)
    return urlunsplit((url.scheme, url.netloc, url.path, query, porntrex_image_fragment(url)))


def labels(raw) -> list[str]:
    if isinstance(raw, str):
        raw = raw.split(",")
    if isinstance(raw, dict):
        raw = list(raw)
    if not isinstance(raw, (tuple, list)):
        return []
    return list(dict.fromkeys(label for item in raw if (label := text(item.get("name") if isinstance(item, dict) else item))))


def _links(raw) -> list | tuple:
    if isinstance(raw, str):
        return [raw]
    return raw if isinstance(raw, (tuple, list)) else ()


def credits(raw, urls=(), base="") -> list[Credit]:
    if not isinstance(raw, (list, tuple)):
        raw = [raw] if raw else []
    urls = _links(urls)
    result: dict[str, Credit] = {}
    for index, item in enumerate(raw):
        name = text(item.get("name") if isinstance(item, dict) else item)
        if not name:
            continue
        url = item.get("url") if isinstance(item, dict) else None
        if not url and index < len(urls):
            url = urls[index]
        if name not in result or not result[name].url:
            result[name] = Credit(name, public_url(url, base))
    return list(result.values())


def publication(raw) -> str | None:
    # Relative display dates change on every export and cannot establish a release date.
    parsed = absolute_date(text(raw) if isinstance(raw, str) else raw)
    return parsed.date().isoformat() if parsed else None


def native_media_id(raw, title) -> str:
    """Some listings repeat the title or a temporary player URL in the ID field."""
    if isinstance(raw, bool) or not isinstance(raw, (str, int)):
        return ""
    identifier = str(raw).strip()
    if identifier == title or "://" in identifier or identifier.startswith("//"):
        return ""
    return identifier


def source_identity(provider: str, url: str, source=None) -> tuple[str, str]:
    parts = urlsplit(url)
    path = parts.path
    kind = "short" if type(source).__name__ == "Short" or short_path(provider, path) else "video"
    if provider == "porntrex" and (fragment := porntrex_image_fragment(parts)):
        return "image", fragment.removeprefix("image-")
    if provider == "beeg" and (key := value(source, "key")):
        return kind, str(key)
    if provider == "pornhat" and (identifier := native_media_id(value(source, "video_id"), value(source, "title"))):
        return kind, identifier
    if key := public_video_id(provider, url):
        return kind, key
    if source is not None and (identifier := native_media_id(value(source, "video_id"), value(source, "title"))):
        return kind, identifier
    return kind, "url-" + hashlib.sha256(url.encode()).hexdigest()[:24]


def collect_library_metadata(provider: str, source, prepared) -> LibraryMetadata:
    description, duration, date, author, tags, categories, image = PROVIDER_FIELDS[provider]
    url = public_url(prepared.url)
    if url is None:
        raise ValueError("Metadata needs a public video page URL without credentials")
    kind, identity = source_identity(provider, url, source)
    if provider == "redgifs" and getattr(type(source), "expected_type", None) == 2:
        kind = "image"
    snapshot = LibraryMetadata(provider, kind, identity, url, prepared.title)
    snapshot.description = text(value(source, description))
    if snapshot.description == text(prepared.title):
        snapshot.description = None
    raw_duration = value(source, duration)
    snapshot.duration_seconds = parse_duration_seconds(raw_duration, provider, precise=True)
    raw = value(source, date)
    snapshot.publication_raw = str(raw) if raw is not None else None
    snapshot.publication_kind = "fact_created" if provider == "beeg" else "platform_created" if provider in {"redgifs", "xhamster"} else "platform_upload"
    if raw is None or (provider in {"xnxx", "xvideos"} and value(source, "publish_date_source") != "uploadDate"):
        snapshot.publication_kind = "unknown"
    # Older XVideos/XNXX parsers merge uploadDate with an unrelated page comment.
    if provider not in {"xnxx", "xvideos"} or value(source, "publish_date_source") == "uploadDate":
        snapshot.publication_date = publication(raw) if provider != "beeg" else None
    snapshot.tags, snapshot.categories = labels(value(source, tags)), labels(value(source, categories))
    image_url = value(source, image)
    if isinstance(image_url, list):
        image_url = next(iter(image_url), None)
    snapshot.image_url = public_url(image_url, url, artwork=True)
    base = url
    author_links = {"xfreehd": "author_url", "redtube": "author_url", "redgifs": "author_link", "youporn": "author_link", "xvideos": "author_link", "pornhub": "author_link"}
    if names := credits(value(source, author), [value(source, author_links.get(provider))], base):
        snapshot.uploader = names[0]
    cast_urls = _links(value(source, "authors_urls" if provider == "eporner" else "pornstars_urls"))
    snapshot.performers = credits(value(source, CAST_FIELDS.get(provider)), cast_urls, base)
    snapshot.performer_urls = list(dict.fromkeys(link for item in cast_urls if (link := public_url(item, base))))
    if provider == "bellesa":
        snapshot.content_providers = credits(value(source, "content_providers"), base=base) or credits(value(source, "author"), [value(source, "author_link")], base)
    elif provider == "porndoe":
        snapshot.producers = credits(value(source, "producers"), base=base)
        snapshot.publishers = credits(value(source, "publishers"), base=base)
        if not snapshot.producers and not snapshot.publishers:
            snapshot.publishers = credits(value(source, "author_name"), [value(source, "author_link")], base)
    elif provider in {"porn", "pornhat"}:
        snapshot.channels = credits(value(source, "author_name"), [value(source, "author_link")], base)
    elif provider == "beeg":
        # The existing author can be either an owner or person tag.
        snapshot.uploader = None
    if kind == "short":
        snapshot.performers, snapshot.performer_urls = [], []
        snapshot.categories = []
        if provider == "pornhub":
            snapshot.description = text(value(source, "meta_description"))
            snapshot.publication_date = snapshot.publication_raw = None
            snapshot.publication_kind = "unknown"
            snapshot.categories = labels(value(source, "categories"))
        elif provider == "xhamster":
            snapshot.description = None
            snapshot.uploader = next(iter(credits(value(source, "author"), [value(source, "author_link")], base)), None)
            snapshot.publication_raw = str(value(source, "created_at") or "") or None
            snapshot.publication_date = publication(value(source, "created_at"))
            snapshot.publication_kind = "platform_created" if snapshot.publication_raw else "unknown"
    if snapshot.description == text(prepared.title):
        snapshot.description = None
    if raw_duration is not None and snapshot.duration_seconds is None:
        snapshot.extras["duration_display"] = str(raw_duration)
    extra_fields = {
        "views", "likes", "dislikes", "rating", "rating_percent", "rating_percentage",
        "rating_value", "rating_count", "rating_votes", "rate", "niche_ids", "action_tags",
        "is_vr", "has_audio", "width", "height", "primary_category", "owners", "people",
    }
    for name in extra_fields:
        item = value(source, name)
        # Keep the documented scalar/list fields and timestamped action tags.
        # Avoid serializing arbitrary nested provider payloads or non-finite floats.
        if isinstance(item, (str, int)) or (isinstance(item, float) and math.isfinite(item)):
            snapshot.extras[name] = item
        elif isinstance(item, list) and name in {"niche_ids", "owners", "people"}:
            snapshot.extras[name] = [entry for entry in item if isinstance(entry, (str, int))]
        elif name == "action_tags" and isinstance(item, dict):
            snapshot.extras[name] = {tag: stamp for tag, stamp in item.items()
                                     if isinstance(tag, str) and isinstance(stamp, int)}
    return snapshot


assert set(PROVIDER_FIELDS) == set(PROVIDER_MODULES)
