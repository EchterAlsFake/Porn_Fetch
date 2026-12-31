"""Stable creator and listing identities for both frontends."""
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .media_identity import SHORT_ROUTES, legacy_identities, public_video_id, short_path
from .provider_routing import HOST_PATTERNS, ContentKind, route_url
from .public_media import porntrex_image_fragment, public_url_parts

_TRANSIENT_QUERY = {
    "page", "p", "pg", "from", "token", "access_token", "auth", "session", "sessionid",
    "sid", "signature", "sig", "expires", "fbclid", "gclid",
}


def source_url(value: str) -> str:
    value = value.strip()
    p = public_url_parts(value)
    route = route_url(value)
    if route.kind not in {ContentKind.PROFILE, ContentKind.COLLECTION}:
        raise ValueError("Enter a creator, channel, playlist or collection URL.")
    path = p.path.rstrip("/")
    if route.provider in {"xhamster", "eporner"} and len(path.strip("/").split("/")) > 2:
        path = re.sub(r"(?<=/)[0-9]+$", "", path).rstrip("/")
    if route.provider == "youjizz":
        path = re.sub(r"(?<=[/-])[1-9][0-9]*(?=\.html$)", "1", path)
    if route.provider == "tnaflix" and route.kind == ContentKind.COLLECTION:
        path = re.sub(r"/featured/[1-9][0-9]*$", "", path)
    # Preserve provider filters and playlist IDs across scans.
    query = [(k, v) for k, v in parse_qsl(p.query)
             if k.casefold() not in _TRANSIENT_QUERY and not k.casefold().startswith("utm_")]
    return urlunsplit(("https", p.hostname, path, urlencode(sorted(query)), ""))


def identity(provider: str, url: str, video_id=None) -> str:
    p = public_url_parts(url)
    if provider not in HOST_PATTERNS or not re.search(HOST_PATTERNS[provider], p.hostname or "", re.I):
        raise ValueError("The media URL does not match the provider.")
    path = p.path.rstrip("/")
    if provider == "porntrex" and (fragment := porntrex_image_fragment(p)):
        return f"{provider}:image:{fragment.removeprefix('image-')}"
    if short := short_path(provider, path):
        return f"{provider}:video:{short}"
    key = public_video_id(provider, url)
    # Keep established tracking namespaces independent of export-specific
    # media kinds and native IDs. Shorts must never collide with full videos.
    if provider == "pornhat":
        key = path
    elif provider == "xhamster" and path.startswith("/videos/"):
        match = re.search(r"/videos/[^/]*-([^- /]+)$", path)
        key = match[1] if match else None
    elif key and provider == "porndoe":
        key = key.lower()
    key = key or video_id or path
    return f"{provider}:video:{key}"


def native_short_identity(provider: str, url: str) -> str | None:
    """A lookup candidate only. A matching saved URL must confirm this is a short."""
    if provider in SHORT_ROUTES and short_path(provider, urlsplit(url).path):
        if native := public_video_id(provider, url):
            return f"{provider}:video:{native}"
    return None


def stored_identity(provider: str, url: str, saved: str) -> str:
    """Recognize pre-upgrade IDs using the saved public page as evidence."""
    try:
        if saved == native_short_identity(provider, url):
            return identity(provider, url)
        if not saved.startswith(f"{provider}:video:/"):
            return saved
        current = identity(provider, url)
        return current if saved in legacy_identities(current, url) else saved
    except ValueError:
        return saved
