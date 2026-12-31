"""Public page IDs shared by listings, file ownership and library exports."""
from __future__ import annotations

import re
from urllib.parse import parse_qs, parse_qsl, urlencode, urlsplit

# Only the ID in the provider's own route identifies the video. A slug may
# change, and the SDK's internal record ID may differ between listing and detail.
_PATH_IDS = {
    "bellesa": r"/videos/(\d+)",
    "porn": r"/scene/(\d+)",
    "porndoe": r"/watch/([^/]+)",
    "pornhat": r"/video/([^/]+)",
    "pornhub": r"/(?:shorties|short|embed)/([^/]+)",
    "porntrex": r"/video/(\d+)",
    "redgifs": r"/(?:watch|ifr)/([^/]+)",
    "redtube": r"/(\d+)",
    "spankbang": r"/([^/]+)/(?:video|embed|play)",
    "thumbzilla": r"/(?:watch|video)/(\d+)",
    "tube8": r"/(?:porn-video|video)/(\d+)",
    "xfreehd": r"/(?:video|embed)/(\d+)",
    "xnxx": r"/video-?([a-z0-9]+)",
    "xvideos": r"/(?:video\.?|embedframe/)([a-z0-9]+)",
    "youporn": r"/(?:watch|embed)/(\d+)",
}

SHORT_ROUTES = {"pornhub": ("shorties", "short"), "xhamster": ("moments", "shorts")}


def short_path(provider: str, path: str) -> str | None:
    """Keep short clips separate even when a native ID matches a full video."""
    routes = SHORT_ROUTES.get(provider)
    if routes:
        parts = path.split("/")
        if len(parts) >= 3 and parts[1].casefold() in routes and parts[2]:
            return f"/{routes[0]}/{parts[2]}"
    return None


def public_video_id(provider: str, url: str) -> str | None:
    parts = urlsplit(url)
    path = parts.path.rstrip("/")
    if provider == "eporner":
        from .provider_routing import eporner_video_id

        return eporner_video_id(url)
    if provider == "beeg":
        from beeg_api import extract_key

        try:
            return extract_key(url)
        except ValueError:
            return None
    if provider == "pornhub" and path in {"/view_video.php", "/video/show"}:
        return parse_qs(parts.query).get("viewkey", [None])[0]
    if provider in {"empflix", "tnaflix"}:
        match = re.match(r"/videos?/(?:(\d+)|[^/]+-(\d+)\.html)(?:/|$)", path, re.I)
        if match:
            return match[1] or match[2]
        match = re.search(r"/video(\d+)(?:/|$)", path, re.I)
        return match[1] if match else None
    if provider == "xhamster":
        token = path.rsplit("/", 1)[-1]
        match = re.search(r"(?:^|-)(xh[A-Za-z0-9]+|\d+)$", token)
        if match:
            return match[1]
        return token if path.startswith(("/videos/", "/moments/", "/shorts/")) else None
    if provider == "youjizz":
        match = re.fullmatch(r"/videos/(?:embed/(\d+)|[^/]*-(\d+)\.html)", path)
        return (match[1] or match[2]) if match else None
    pattern = _PATH_IDS.get(provider)
    match = re.match(pattern + r"(?:/|$)", path, re.I) if pattern else None
    if not match:
        return None
    return match[1].lower() if provider == "redgifs" else match[1]


# Earlier tracking and owner records sometimes used the path for an alias.
# Only accept variants that unambiguously identify the same provider and ID.
_OLD_PATHS = {
    "empflix": ("/video/{}", "/videos/{}"),
    "tnaflix": ("/video/{}", "/videos/{}"),
    "youporn": ("/embed/{}",),
    "youjizz": ("/videos/embed/{}",),
    "spankbang": ("/{}/embed", "/{}/play"),
    "redgifs": ("/ifr/{}",),
}


def legacy_identities(key: str, url: str) -> tuple[str, ...]:
    provider, separator, identifier = key.partition(":video:")
    if routes := SHORT_ROUTES.get(provider):
        if not identifier.startswith(f"/{routes[0]}/"):
            return ()
        parts = urlsplit(url)
        if short_path(provider, parts.path) != identifier:
            return ()
        path = parts.path.rstrip("/")
        query = urlencode(sorted(parse_qsl(parts.query)))
        old = path + ("?" + query if query else "")
        alias = f"/{routes[1]}/{identifier.rsplit('/', 1)[1]}"
        return tuple(provider + separator + variant for variant in dict.fromkeys((alias, old)) if variant != identifier)
    patterns = _OLD_PATHS.get(provider)
    if not separator or not patterns or not re.fullmatch(r"[a-zA-Z0-9_-]+", identifier):
        return ()
    prefix = provider + separator
    paths = [pattern.format(identifier) for pattern in patterns]
    parts = urlsplit(url)
    path = parts.path.rstrip("/")
    if (any(path.casefold() == old.casefold() or path.startswith(old + "/") for old in paths)
            or provider in {"empflix", "tnaflix"} and public_video_id(provider, url) == identifier):
        query = urlencode(sorted(parse_qsl(parts.query)))
        original = path + ("?" + query if query else "")
        if original not in paths:
            paths.append(original)
    return tuple(prefix + path for path in paths)
