"""Qt-free provider routing and discovery shared by GUI and CLI."""
from __future__ import annotations

import inspect
import re
from dataclasses import dataclass, replace
from enum import StrEnum
from importlib import import_module
from typing import Any, AsyncIterator
from urllib.parse import parse_qs, urljoin, urlparse

from .async_utils import closing_stream
from .public_media import check_public_host, page_url_parts, porntrex_image_fragment, require_public_media
from .youjizz import COLLECTIONS as YOUJIZZ_COLLECTIONS


class ContentKind(StrEnum):
    VIDEO = "video"
    PROFILE = "profile"
    COLLECTION = "collection"
    GALLERY = "gallery"


@dataclass(frozen=True, slots=True)
class Route:
    provider: str
    kind: ContentKind
    url: str
    profile_mode: str | None = None


PROVIDER_MODULES = {
    "pornhub": "pornhub_api", "eporner": "eporner_api", "xnxx": "xnxx_api",
    "xvideos": "xvideos_api", "xhamster": "xhamster_api",
    "spankbang": "spankbang_api", "youporn": "youporn_api", "beeg": "beeg_api",
    "porntrex": "porntrex_api", "xfreehd": "xfreehd_api", "redtube": "redtube_api",
    "thumbzilla": "thumbzilla_api", "tube8": "tube8_api",
    "empflix": "empflix_api", "tnaflix": "tnaflix_api",
    "porndoe": "porndoe_api",
    "pornhat": "pornhat_api",
    "redgifs": "redgifs_api",
    "bellesa": "bellesa_api",
    "porn": "porn_api",
    "youjizz": "youjizz_api",
}


_MODULE_PROVIDERS = {module: provider for provider, module in PROVIDER_MODULES.items()}


def media_provider(video: Any) -> str | None:
    """Identify native media, including subclasses such as RedGIFs images."""
    for cls in type(video).__mro__:
        if provider := _MODULE_PROVIDERS.get(cls.__module__.partition(".")[0]):
            return provider
    return None


def provider_client_class(provider: str) -> type:
    module = PROVIDER_MODULES[provider]
    if provider in {"pornhub", "redtube", "tube8"}:
        # Keep older provider wheels from injecting preset access cookies, even
        # when their own code constructs a fresh client during a retry.
        constants = import_module(f"{module}.modules.consts")
        cookies = getattr(constants, "COOKIES", None)
        if cookies is not None:
            for name in cookies.keys() - {"cookieBannerState", "platform"}:
                cookies.pop(name, None)
    if provider == "tube8":
        from .tube8 import Client

        return Client
    return import_module(module).Client


HOST_PATTERNS = {
    "pornhub": r"(?:^|\.)pornhub(?:premium)?\.com$",
    "eporner": r"(?:^|\.)eporner\.com$",
    "xnxx": r"(?:^|\.)(?:xnxx\d*\.com|xnxx\.es|xnxx-(?:ru|arabic|india)\.com)$",
    "xvideos": r"(?:^|\.)xvideos\d*\.com$",
    "xhamster": r"(?:^|\.)xhamster(?:\d*\.com|\.desi)$",
    "spankbang": r"(?:^|\.)spankbang\.com$",
    "youporn": r"(?:^|\.)youporn\.com$",
    "beeg": r"(?:^|\.)beeg\.com$",
    "porntrex": r"(?:^|\.)porntrex\.com$",
    "xfreehd": r"(?:^|\.)xfreehd\.com$",
    "redtube": r"(?:^|\.)redtube\.com$",
    "thumbzilla": r"(?:^|\.)thumbzilla\.com$",
    "tube8": r"(?:^|\.)tube8\.(?:com|fr|es)$",
    "empflix": r"(?:^|\.)empflix\.com$",
    "tnaflix": r"(?:^|\.)tnaflix\.com$",
    "porndoe": r"(?:^|\.)porndoe\.com$",
    "pornhat": r"^(?:(?:www\.)?pornhat\.(?:com|one)|(?:de|fr|it|es|pt|hi)\.pornhat\.com)$",
    "redgifs": r"^(?:www\.|media\.)?redgifs\.com$",
    "bellesa": r"^(?:www\.)?bellesa\.co$",
    "youjizz": r"^(?:www\.)?youjizz\.com$",
    "porn": r"^(?:(?:www|de|es|fr|it|jp|ru|nl|pt|pl|se)\.)?porn\.com$",
}

PROFILE_SEGMENTS = {
    "beeg": set(),  # Single tag at the root of the site.
    "pornhub": {"pornstar", "model", "users", "user", "channels", "channel"},
    "eporner": {"pornstar", "pornostar", "channel", "channels", "profile"},
    "xnxx": {"profile", "user", "users", "pornstar", "porn-maker"},
    "xvideos": {"pornstar", "pornstars", "model", "models", "profiles", "channels", "channel", "amateur-channels"},
    "xhamster": {"pornstars", "pornstar", "creators", "creator", "users", "channels", "channel"},
    "spankbang": {"pornstar", "profile", "creator", "channel"},
    "youporn": {"pornstar", "channel"},
    "porntrex": {"model", "models", "channel", "channels", "members"},
    "redtube": {"pornstar", "channel", "channels", "amateur", "users", "user"},
    "thumbzilla": {"pornstar", "channel", "amateur"},
    "tube8": {"pornstar", "channel", "amateur", "user", "users"},
    "empflix": {"profile", "pornstar", "pornstars", "channel"},
    "tnaflix": {"profile", "pornstar", "pornstars", "channel", "channels"},
    "porndoe": {"pornstars-profile", "channel-profile"},
    "pornhat": {"models", "sites"},
    "redgifs": {"users"},
    "bellesa": {"channels", "performers"},
    "youjizz": {"profile", "search"},
    "porn": set(),  # /<slug> identities are resolved from the actual page type.
}

COLLECTION_SEGMENTS = {
    "pornhub": {"playlist"}, "xvideos": {"playlist", "favorite"},
    "youporn": {"collections", "collection"}, "redtube": {"playlist"},
    "thumbzilla": {"playlist"},
    "tnaflix": set(),  # Categories use /<slug>-porn, without a section prefix.
    "porntrex": {"playlists"},
    "redgifs": {"niches", "collections"},
    "porn": set(),
    "youjizz": set(YOUJIZZ_COLLECTIONS),
}


def _youjizz_route(parsed: Any, url: str, expected: ContentKind | None) -> Route:
    if parsed.fragment:
        raise ValueError("Invalid YouJizz URL")
    if re.fullmatch(r"/videos/(?:embed/[0-9]+|[^/]*-[0-9]+\.html)/?", parsed.path):
        return Route("youjizz", ContentKind.VIDEO, url)
    query = parse_qs(parsed.query, keep_blank_values=True)
    mode = None
    if re.fullmatch(r"/profile/user/[0-9]+(?:/videos)?/?", parsed.path):
        if (set(query) - {"order", "page"} or any(len(v) != 1 for v in query.values())
                or query.get("order", ["recent"])[0] not in {"recent", "views", "rating", "length"}
                or not re.fullmatch(r"[1-9][0-9]*", query.get("page", ["1"])[0])):
            raise ValueError("Unsupported YouJizz user tab or filter")
        kind = ContentKind.PROFILE
    elif re.fullmatch(r"/search/[^/]+-[1-9][0-9]*\.html", parsed.path) and not query:
        kind, mode = ContentKind.PROFILE, "pornstar"
    elif (re.fullmatch(r"/[a-z-]+/[1-9][0-9]*\.html", parsed.path)
          and parsed.path.split('/')[1] in COLLECTION_SEGMENTS["youjizz"] and not query):
        kind = ContentKind.COLLECTION
    else:
        raise ValueError("Enter a YouJizz video, collection, pornstar directory link or public user URL")
    if expected is not None and kind != expected:
        raise ValueError("Use the matching profile or playlist/collection input for this YouJizz URL")
    return Route("youjizz", kind, url, profile_mode=mode)


def _porn_route(parsed: Any, url: str, container_kind: ContentKind | None) -> Route:
    if re.fullmatch(r"/scene/[0-9]+(?:/[^/]+)?/?", parsed.path):
        return Route("porn", ContentKind.VIDEO, url)
    parts = parsed.path.strip("/").split("/")
    if len(parts) == 2 and parts[0] in {"gay", "trans"}:
        parts = parts[1:]
    blocked = {"", "gay", "trans", "scene", "search", "pornstars", "sites", "categories",
               "out", "pics", "legal", "report-link", "wp-admin", "wp-json", "login",
               "signup", "account", "playlist", "playlists"}
    if (len(parts) == 1 and parts[0].casefold() not in blocked
            and re.fullmatch(r"[A-Za-z0-9]+(?:[-_+][A-Za-z0-9]+)*", parts[0])):
        if container_kind not in {None, ContentKind.PROFILE, ContentKind.COLLECTION}:
            raise ValueError("Unsupported Porn.com container type")
        return Route("porn", container_kind or ContentKind.PROFILE, url,
                     profile_mode="auto" if container_kind is None else None)
    raise ValueError("Enter an individual Porn.com scene, collection, channel or pornstar URL")


def _bellesa_route(parsed: Any, url: str) -> Route:
    """Accept only Bellesa's individual Video, Channel and Performer routes."""
    if re.fullmatch(r"/videos/[1-9][0-9]*(?:/[^/]+)?/?", parsed.path):
        return Route("bellesa", ContentKind.VIDEO, url)
    if (re.fullmatch(r"/channels/[a-z0-9]+(?:-[a-z0-9]+)*/?", parsed.path)
            or re.fullmatch(r"/performers/[a-z0-9]+(?:[-+][a-z0-9]+)*/?", parsed.path)):
        return Route("bellesa", ContentKind.PROFILE, url)
    raise ValueError("Enter an individual Bellesa video, channel or performer URL")


def _redgifs_route(parsed: Any, url: str) -> Route:
    """Keep nested collections out of the User/profile flow."""
    path = parsed.path.strip("/")
    if parsed.hostname.casefold() == "media.redgifs.com":
        if re.fullmatch(r"[a-z0-9_-]+\.mp4", path, re.I):
            return Route("redgifs", ContentKind.VIDEO, url)
    elif re.fullmatch(r"(?:watch|ifr)/[a-z0-9_-]+", path, re.I):
        return Route("redgifs", ContentKind.VIDEO, url)
    elif re.fullmatch(r"niches/[a-z0-9_-]+", path, re.I):
        return Route("redgifs", ContentKind.COLLECTION, url)
    elif re.fullmatch(r"users/[a-z0-9_-]+/collections/[a-z0-9_-]+(?:/[^/]+)?", path, re.I):
        return Route("redgifs", ContentKind.COLLECTION, url)
    elif re.fullmatch(r"users/[a-z0-9_-]+(?:/videos)?", path, re.I):
        return Route("redgifs", ContentKind.PROFILE, url)
    raise ValueError("Enter a RedGIFs video, user, niche or individual public collection URL")


def _content_section(provider: str, parts: list[str]) -> str:
    section = parts[0] if parts else ""
    # SpankBang puts an ID or locale before the profile type.
    if provider == "spankbang" and section not in PROFILE_SEGMENTS[provider]:
        if len(parts) >= 3 and parts[1] in PROFILE_SEGMENTS[provider]:
            return parts[1]
    return section


def provider_for_host(host: str) -> str | None:
    """Recognize a provider domain without requiring a routable media path."""
    return next((name for name, pattern in HOST_PATTERNS.items() if re.search(pattern, host, re.I)), None)


def route_url(url: str, *, container_kind: ContentKind | None = None) -> Route:
    parsed = page_url_parts(url.strip())
    host = (parsed.hostname or "").casefold()
    provider = provider_for_host(host)
    if provider is None:
        raise ValueError(f"unsupported provider host: {host}")
    if provider == "youjizz":
        return _youjizz_route(parsed, url.strip(), container_kind)
    if provider == "porn":
        return _porn_route(parsed, url.strip(), container_kind)
    if provider == "bellesa":
        return _bellesa_route(parsed, url.strip())
    if (provider == "tnaflix" and host in {"tnaflix.com", "www.tnaflix.com"}
            and re.fullmatch(r"/[a-z0-9]+(?:-[a-z0-9]+)*-porn(?:/featured/[1-9][0-9]*)?/?", parsed.path)):
        return Route(provider, ContentKind.COLLECTION, url.strip())
    if provider == "porntrex" and porntrex_image_fragment(parsed):
        return Route(provider, ContentKind.VIDEO, url.strip())
    if provider == "redgifs":
        return _redgifs_route(parsed, url.strip())
    parts = [segment for segment in parsed.path.casefold().split("/") if segment]
    section = _content_section(provider, parts)
    query = parse_qs(parsed.query)
    mode = None
    if provider == "xvideos" and parsed.fragment.startswith("quickies/"):
        raise ValueError("XVideos Quickies links are not supported")
    if provider in {"xfreehd", "pornhub"} and section == "album" and len(parts) >= 2:
        kind = ContentKind.GALLERY
    elif section in COLLECTION_SEGMENTS.get(provider, set()):
        has_id = len(parts) >= 2 or bool(query.get("playlist_id") or query.get("id"))
        if provider == "youporn":
            has_id = len(parts) >= 3 and parts[1] == "videos" and parts[2].isdigit()
        if provider == "porntrex":
            has_id = len(parts) == 3 and parts[1].isdigit()
        if not has_id:
            raise ValueError("An individual playlist or collection URL is required")
        kind = ContentKind.COLLECTION
    elif section in PROFILE_SEGMENTS.get(provider, set()):
        offset = 1 if provider == "spankbang" and parts[0] != section else 0
        if len(parts) < offset + 2:
            raise ValueError("An individual profile or channel URL is required")
        name = parts[offset + 1]
        if provider == "porntrex" and section == "members" and (not name.isdigit() or parts[2:] not in ([], ["videos"])):
            raise ValueError("A PornTrex member or member uploads URL is required")
        if provider == "pornhat" and (
            len(parts) != 2
            or (section == "models" and (name.isdigit() or name in {"abc", "videos", "updated", "favorites"}))
        ):
            raise ValueError("An individual Pornhat model or channel URL is required")
        if ((provider == "xhamster" and name in {"all", "contest", "videos"})
                or (provider == "pornhub" and section in {"user", "users"} and name in {"search", "discover"})):
            raise ValueError("Profile directories are not supported")
        suffix = parts[offset + 2:]
        if (provider == "eporner" and section == "profile" and suffix
                and not re.fullmatch(r"uploaded-videos(?:/[1-9][0-9]*)?", "/".join(suffix))):
            raise ValueError("Use the EPorner creator profile or uploaded videos tab.")
        if any(part in {"shorts", "moments", "albums", "photos", "gifs", "favorites"} for part in suffix):
            raise ValueError("This profile tab is not supported for video fetching")
        if provider == "pornhub" and suffix[:1] == ["videos"]:
            mode = "uploads" if suffix[1:2] == ["upload"] else "videos"
        kind = ContentKind.PROFILE
    elif provider == "xvideos" and parts and not section.startswith("video") and section not in {
        "account", "history", "search", "new", "best", "tags", "lang", "c", "pornstars",
        "channels", "models", "profiles", "amateur-channels", "watch-later", "videos-i-like",
    } and (len(parts) == 1 or parts[1:3] == ["videos", "best"]):
        kind = ContentKind.PROFILE
    elif _is_video_url(provider, parsed.path, query):
        kind = ContentKind.VIDEO
    elif provider == "beeg":
        from beeg_api import creator_slug

        creator_slug(url.strip())
        kind = ContentKind.PROFILE
    else:
        raise ValueError(f"Unsupported {provider} URL type; enter an individual supported media URL")
    return Route(provider, kind, url.strip(), profile_mode=mode)


def _is_video_url(provider: str, path: str, query: dict[str, list[str]]) -> bool:
    patterns = {
        "porndoe": r"^/watch/[a-z0-9]+/?$",
        "pornhat": r"^/video/[^/]+/?$",
        "eporner": r"^/(?:video-[a-z0-9]+|(?:hd-porn|embed|porno-video)/[a-z0-9]+)(?:/|$)",
        "xnxx": r"^/video-?[a-z0-9]+(?:/|$)",
        "xvideos": r"^/(?:video\.?[a-z0-9]+|embedframe/[a-z0-9]+)(?:/|$)",
        "xhamster": r"^/(?:videos|movies|moments|shorts)/[^/]+",
        "spankbang": r"^/[a-z0-9]+/(?:video|play|embed)(?:/|$)|^/[a-z0-9]+-[a-z0-9]+/playlist/[^/]+",
        "youporn": r"^/(?:watch|embed)/[0-9]+(?:/|$)",
        "beeg": r"^/(?:video/)?-?[0-9]+/?$",
        "porntrex": r"^/video/[0-9]+(?:/|$)",
        "xfreehd": r"^/video/[0-9]+(?:/|$)",
        "redtube": r"^/[0-9]+/?$",
        "thumbzilla": r"^/watch/[0-9]+(?:/|$)",
        "tube8": r"^/(?:porn-video|video)/[0-9]+(?:/|$)",
        "empflix": r"^/(?:(?:[^/]+/)+video[0-9]+|video[0-9]+|videos?/[0-9]+|videos?/[^/]+-[0-9]+\.html)(?:/|$)",
        "tnaflix": r"^/(?:(?:[^/]+/)+video[0-9]+|video[0-9]+|videos?/[0-9]+|videos?/[^/]+-[0-9]+\.html)(?:/|$)",
    }
    if provider == "pornhub":
        return (path in {"/view_video.php", "/video/show"} and bool(query.get("viewkey"))) or bool(
            re.match(r"^/(?:embed|short|shorties)/[a-z0-9]+(?:/|$)", path, re.I)
        )
    return bool(re.match(patterns[provider], path, re.I))


async def _await_if_needed(value: Any) -> Any:
    return await value if inspect.isawaitable(value) else value


def eporner_video_id(url: str) -> str | None:
    """Retain the case-sensitive ID in canonical and localized video paths."""
    match = re.match(r"^/(?:video-|(?:hd-porn|embed|porno-video)/)([a-z0-9]+)(?:/|$)",
                     urlparse(url).path, re.I)
    return match.group(1) if match else None


async def resolve_video(client: Any, route: Route, *, strict_language: bool | None = None,
                        defer_playback: bool = False) -> Any:
    check_public_host(route.url)
    require_public_media(client)
    video = await _resolve_video(client, route, strict_language=strict_language, defer_playback=defer_playback)
    require_public_media(video)
    return video


async def _resolve_video(client: Any, route: Route, *, strict_language: bool | None, defer_playback: bool) -> Any:
    path = urlparse(route.url).path.casefold()
    configuration = getattr(getattr(client, "core", None), "configuration", None)
    load_api = not (getattr(configuration, "strict_language", False) if strict_language is None else strict_language)
    if route.provider == "pornhub" and re.match(r"^/(?:short|shorties)/", path):
        return await _await_if_needed(client.get_short(route.url, load_html=True))
    if route.provider == "xhamster" and re.match(r"^/(?:moments|shorts)/", path):
        return await _await_if_needed(client.get_short(route.url, load_html=True))
    if route.provider == "eporner":
        url = route.url
        if path.startswith("/porno-video/") and (video_id := eporner_video_id(url)):
            url = urlparse(url)._replace(path=f"/video-{video_id}/").geturl()
        return await _await_if_needed(client.get_video(
            url, load_html=True,
            load_api=load_api,
        ))
    if route.provider == "pornhub":
        return await _await_if_needed(client.get_video(
            route.url, load_html=True,
            load_api=load_api,
        ))
    if route.provider == "porntrex" and porntrex_image_fragment(urlparse(route.url)):
        return await client.get_image(route.url)
    if route.provider == "beeg":
        if defer_playback:
            return await _await_if_needed(client.get_video(route.url, load_api=True, load_playback=False))
        return await _await_if_needed(client.get_video(route.url, load_api=True))
    if route.provider == "bellesa":
        return await _await_if_needed(client.get_video(route.url, load_api=True, load_html=False))
    if route.provider == "redgifs":
        return await _await_if_needed(client.get_media(route.url, load_html=True))
    if defer_playback and route.provider in {"redtube", "thumbzilla", "tube8", "youporn"}:
        return await _await_if_needed(client.get_video(route.url, load_html=True, load_playback=False))
    return await _await_if_needed(client.get_video(route.url, load_html=True))


async def resolve_gallery(client: Any, route: Route) -> Any:
    check_public_host(route.url)
    require_public_media(client)
    album = await _await_if_needed(client.get_album(route.url, load_html=True))
    require_public_media(album)
    return album


def classify_container(route: Route, target: Any) -> Route:
    """Porn.com slugs need the resolved page to distinguish profiles from collections."""
    if route.provider != "porn":
        return route
    from porn_api import Channel, Pornstar
    kind = ContentKind.PROFILE if isinstance(target, (Channel, Pornstar)) else ContentKind.COLLECTION
    return replace(route, kind=kind, profile_mode=None)


def listing_config(config=None, *, yield_errors: bool = False):
    """List in source order without per-item lookups or silent error skipping."""
    from base_api import ErrorMode, ResultOrder, make_iterator_config

    config = config or make_iterator_config(load_specific_sources=())
    mode = ErrorMode.YIELD if yield_errors else ErrorMode.RAISE
    return replace(config, order=ResultOrder.ORIGINAL, load_specific_sources=(), load_specific_fields=(),
                   page_error_mode=mode, item_error_mode=mode, page_error_handler=None, item_error_handler=None)


def _profile_link(base: str, link: str, provider: str, sections: set[str]) -> str | None:
    """Only follow profile aliases on the originating provider."""
    try:
        linked = urljoin(base, link)
        route = route_url(linked)
    except ValueError:
        return None
    section = urlparse(linked).path.strip("/").split("/")[0].casefold()
    if route.provider == provider and route.kind == ContentKind.PROFILE and section in sections:
        return linked
    return None


async def resolve_container(client: Any, route: Route, *, pages: int | str = 5, iterator_config: Any = None,
                            listing_only: bool = False) -> Any:
    check_public_host(route.url)
    require_public_media(client)
    if route.provider == "beeg":
        if route.kind != ContentKind.PROFILE:
            raise ValueError("A Beeg creator URL is required")
        if listing_only:
            return client.creator_videos(route.url, pages=pages, iterator_config=iterator_config)
        return await client.get_creator(route.url)
    if route.provider == "youjizz":
        from src.shared.youjizz import resolve_container as resolve_youjizz_container
        return await resolve_youjizz_container(client, route)
    if route.provider == "porn":
        from src.shared.porn import resolve_container as resolve_porn_container
        expected = None if route.profile_mode == "auto" else str(route.kind)
        return await resolve_porn_container(client, route.url, expected=expected)
    if route.provider == "bellesa":
        if route.kind != ContentKind.PROFILE:
            raise ValueError("A Bellesa channel or performer URL is required")
        method = "get_channel" if urlparse(route.url).path.startswith("/channels/") else "get_performer"
        return await _await_if_needed(getattr(client, method)(route.url, load_api=not listing_only))
    if route.provider == "redgifs":
        parsed = urlparse(route.url)
        parts = [part for part in parsed.path.split("/") if part]
        if route.kind == ContentKind.COLLECTION:
            if parts[0].casefold() == "niches":
                return await client.get_niche(route.url, load_api=True)
            return await client.get_collection(parts[1], parts[3], load_api=True)
        if route.kind == ContentKind.PROFILE:
            user_url = parsed._replace(path="/" + "/".join(parts[:2]), fragment="").geturl()
            return await client.get_user(user_url, load_api=not listing_only)
        raise ValueError("A RedGIFs user, niche or collection URL is required")
    if route.kind == ContentKind.COLLECTION:
        if route.provider == "tnaflix":
            return await client.get_category(route.url)
        if route.provider not in COLLECTION_SEGMENTS:
            raise ValueError(f"public playlists are not supported for {route.provider}")
        if route.provider == "xvideos":
            return client.get_playlist(route.url, pages=pages, **({"iterator_config": iterator_config} if iterator_config is not None else {}))
        name = {
            "youporn": "get_collection",
        }.get(route.provider, "get_playlist")
        summary = not (listing_only and route.provider in {"youporn", "porntrex", "redtube"})
        return await _await_if_needed(getattr(client, name)(route.url, load_html=summary))

    if route.kind != ContentKind.PROFILE or route.provider not in PROFILE_SEGMENTS:
        raise ValueError(f"profiles are not supported for {route.provider}")
    parsed = urlparse(route.url)
    original_parts = [segment for segment in parsed.path.split("/") if segment]
    parts = [segment.casefold() for segment in original_parts]
    section = _content_section(route.provider, parts)
    segments = {section}
    if route.provider == "pornhub":
        method = "get_channel" if segments & {"channel", "channels"} else (
            "get_model" if "model" in segments else (
                "get_user" if segments & {"user", "users"} else "get_pornstar"
            )
        )
    elif route.provider in {"redtube", "thumbzilla", "tube8"}:
        method = "get_amateur" if "amateur" in segments else (
            "get_channel" if segments & {"channel", "channels"} else (
                "get_user" if segments & {"user", "users"} else "get_pornstar"
            )
        )
    elif route.provider in {"xhamster", "spankbang"}:
        method = "get_creator" if segments & {"creator", "creators", "users", "profile"} else (
            "get_channel" if "channel" in segments or "channels" in segments else "get_pornstar"
        )
    elif route.provider == "porntrex":
        method = "get_user" if section == "members" else (
            "get_channel" if section in {"channel", "channels"} else "get_model"
        )
    elif route.provider == "porndoe":
        method = "get_channel" if section == "channel-profile" else "get_pornstar"
    elif route.provider == "pornhat":
        method = "get_model" if section == "models" else "get_channel"
    elif route.provider in {"xvideos", "youporn"}:
        method = "get_pornstar" if segments & {"pornstar", "pornstars", "model", "models", "profiles"} else "get_channel"
    elif route.provider == "xnxx":
        method = "get_user"
    elif route.provider == "eporner":
        method = {"profile": "get_user", "pornstar": "get_pornstar", "pornostar": "get_pornstar"}.get(
            section, "get_channel"
        )
    elif route.provider in {"empflix", "tnaflix"}:
        method = "get_channel" if segments & {"channel", "channels"} else (
            "get_pornstar" if segments & {"pornstar", "pornstars"} else "get_profile"
        )
    else:
        method = "get_pornstar"
    # AJAX/video tabs can return JSON or omit the profile header. Load identity
    # from the base profile before creating its listing stream. Keep spelling,
    # filters and the requested upload mode (already recorded on Route).
    target_url = route.url
    if route.provider in {"pornhub", "xnxx", "xvideos"}:
        depth = 1 if route.provider == "xvideos" and section not in PROFILE_SEGMENTS["xvideos"] else 2
        if parts[depth:depth + 1] == ["videos"]:
            target_url = parsed._replace(path="/" + "/".join(original_parts[:depth]), fragment="").geturl()
    # These listings build page one from the URL. Their own pagination
    # handles redirects. Keep the identity lookup for aliases and user tabs.
    independent = route.provider in {
        "xnxx", "eporner", "youporn", "porntrex", "empflix", "tnaflix", "porndoe",
    } or (
        route.provider == "xvideos" and section in {"channels", "pornstars"}
        or route.provider == "xhamster" and section != "users"
        or route.provider in {"redtube", "thumbzilla", "tube8"} and method != "get_user"
        or route.provider == "pornhub" and method == "get_model"
    )
    summary = not (listing_only and independent)
    target = await _await_if_needed(getattr(client, method)(target_url, load_html=summary))
    if route.provider == "xhamster" and section == "users" and hasattr(client, "core"):
        # User pages can link their public Creator identity in the personal-info
        # block. Their own root is not the Creator's video listing.
        from selectolax.lexbor import LexborHTMLParser

        html = await client.core.fetch_text(target_url)
        parser = LexborHTMLParser(html)
        for anchor in parser.css(".personal-info-block .user-details a[href]"):
            linked = _profile_link(target_url, anchor.attributes["href"], route.provider, {"creators"})
            if linked:
                target = await _await_if_needed(client.get_creator(linked, load_html=True))
                break
    resolved = getattr(target, "resolved_url", None)
    if route.provider == "xvideos" and section == "profiles" and isinstance(resolved, str):
        linked = _profile_link(target_url, resolved, route.provider, {"channel", "channels", "amateur-channels"})
        if linked:
            target = await _await_if_needed(client.get_channel(linked, load_html=True))
    return target


def container_stream(
    container: Any, *, pages: int | str, provider: str, profile_mode: str = "videos",
    iterator_config: Any = None,
) -> AsyncIterator[Any]:
    if hasattr(container, "__aiter__"):
        return container
    if provider == "youjizz":
        from src.shared.youjizz import container_stream as youjizz_stream
        return youjizz_stream(container, pages=pages, iterator_config=iterator_config)
    if provider == "porn":
        from src.shared.porn import playable_videos
        return playable_videos(_call_stream(container, "videos", pages, iterator_config))
    if provider == "redgifs":
        return _redgifs_videos(_call_stream(container, redgifs_listing(container), pages, iterator_config))
    if provider == "pornhub" and profile_mode in {"uploads", "both"} and hasattr(container, "get_uploads"):
        options = {"iterator_config": iterator_config} if iterator_config is not None else {}
        return _chain_streams(pornhub_streams(container, profile_mode, pages=pages, **options))
    for name in ("get_videos", "videos"):
        if getattr(container, name, None):
            return _call_stream(container, name, pages, iterator_config)
    raise ValueError(f"{provider} source does not expose a video stream")


def redgifs_listing(container: Any) -> str:
    # Users and niches can request videos only. Collections are mixed.
    return "videos" if callable(getattr(container, "videos", None)) else "items"


def redgifs_image(item: Any) -> bool:
    from redgifs_api import Image

    return isinstance(item, Image)


async def _redgifs_videos(stream: AsyncIterator[Any]) -> AsyncIterator[Any]:
    """Collections can contain still images; only video/GIF entries belong here."""
    async with closing_stream(stream):
        async for result in stream:
            if not getattr(result, "succeeded", True) or not redgifs_image(unwrap_scrape_result(result)):
                yield result


def _call_stream(container: Any, name: str, pages: int | str, iterator_config: Any = None) -> AsyncIterator[Any]:
    method = getattr(container, name)
    options: dict[str, Any] = {"pages": pages}
    if iterator_config is not None:
        options["iterator_config"] = iterator_config
    return method(**options)


def pornhub_streams(container, mode, **options):
    """Open each stream only when traversal reaches it."""
    if mode == "both":
        yield container.get_videos(**options)
    yield container.get_uploads(**options)


async def _chain_streams(streams) -> AsyncIterator[Any]:
    for stream in streams:
        async with closing_stream(stream):
            async for item in stream:
                yield item


def unwrap_scrape_result(result: Any) -> Any:
    """Accept plain media objects and Base API ScrapeResult values."""
    if not hasattr(result, "succeeded"):
        return result
    if not result.succeeded:
        error = getattr(result, "error", None)
        if error is not None:
            raise error
        raise RuntimeError("provider returned an unsuccessful scrape result")
    unwrap = getattr(result, "unwrap", None)
    item = unwrap() if unwrap else getattr(result, "item", None)
    if item is None:
        raise RuntimeError("successful scrape result contains no media")
    return item
