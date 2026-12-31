"""Reapply privacy policy on redirects and isolate requests to a media CDN."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from copy import copy
from functools import wraps
from urllib.parse import urlsplit

from curl_cffi.requests import Headers

from .errors import SNILeak
from .network_policy import require_https

_download = ContextVar("media_download", default=None)
_probe: ContextVar[tuple[object, str, int] | None] = ContextVar("metadata_probe", default=None)


async def metadata_range(core, url, start, end):
    """Keep provider retries while limiting the actual body at the curl session."""
    token = _probe.set((core, url, end - start + 1))
    try:
        return await core.request(url, headers={"Range": f"bytes={start}-{end}"})
    finally:
        _probe.reset(token)


def _origin(url):
    parsed = urlsplit(url)
    return parsed.scheme, parsed.netloc


@contextmanager
def download_origin(core, url):
    # Range workers reuse the probe's final URL. HLS workers can also receive
    # absolute URLs for another host. Concurrent downloads need separate origins.
    token = _download.set((core, _origin(url)))
    try:
        yield
    finally:
        _download.reset(token)


def _cdn_options(options):
    headers = Headers(options.get("headers"))
    allowed = ("accept", "accept-encoding", "range", "if-range")
    return dict(
        headers={key: headers[key] for key in allowed if key in headers},
        allow_redirects=False,
        **{key: options[key] for key in ("timeout", "stream", "max_recv_speed") if key in options},
    )


async def discard_stream(response):
    """Stop curl before waiting for a body that the caller will never consume."""
    if stop := getattr(response, "quit_now", None):
        stop.set()
    await response.aclose()


async def _read_probe(response, limit):
    data = bytearray()
    try:
        # A server ignoring Range may be sending the whole movie.
        if response.status_code == 206:
            async for chunk in response.aiter_content():
                if len(data) + len(chunk) > limit:
                    data.clear()
                    break
                data.extend(chunk)
        response.content = bytes(data)
        return response
    finally:
        await discard_stream(response)


def install_media_redirects(core, session, send):
    """curl's internal redirect can send clear SNI even with hard ECH."""
    config = copy(core.configuration)
    config.cookies = None
    anonymous = None

    def cdn_request():
        nonlocal anonymous
        if anonymous is None:
            anonymous = core.clone_for_retry(config)
            anonymous.initialize_session()
            anonymous.session.headers.clear()
            anonymous.session.discard_cookies = True
            close = session.close
            close_cdn = anonymous.close

            async def close_sessions():
                try:
                    await close_cdn()
                finally:
                    await close()

            session.close = close_sessions
        return anonymous.session.request

    async def follow_hops(origin, method, url, **kwargs):
        follow = kwargs.get("allow_redirects")
        if follow is None:
            follow = session.allow_redirects
        limit = kwargs.get("max_redirects")
        if limit is None:
            limit = session.max_redirects
        limit = 30 if limit < 0 else min(limit, 30)
        kwargs["allow_redirects"] = False
        hop = send
        history = []
        while True:
            if origin is not None and _origin(url) != origin:
                # Never reattach credentials, including if the chain returns
                # to the original site after visiting a different authority.
                hop = cdn_request()
                kwargs = _cdn_options(kwargs)
            response = await hop(method, url, **kwargs)
            if not follow or getattr(response, "is_redirect", False) is not True:
                if history:
                    response.history = history
                    response.redirect_count = len(history)
                return response
            if kwargs.get("stream"):
                await discard_stream(response)
            if len(history) >= limit:
                raise SNILeak("Too many redirects on the selected media route.")
            if method.upper() not in ("GET", "HEAD") or any(
                kwargs.get(key) is not None for key in ("data", "content", "json", "files", "multipart")
            ):
                raise SNILeak("Cannot automatically resend a request body after a media redirect.")
            # REDIRECT_URL is the absolute URL resolved by curl, including for relative locations.
            require_https(response.redirect_url)
            origin = _origin(response.url)
            kwargs.pop("params", None)
            history.append(response)
            url = response.redirect_url

    @wraps(send)
    async def request(*args, **kwargs):
        scope = _download.get()
        origin = scope[1] if scope and scope[0] is core else None
        probe = _probe.get()
        if probe and probe[0] is core and not kwargs.get("stream"):
            _, target, limit = probe
            url = kwargs.get("url") or (args[1] if len(args) > 1 else "")
            if target == url:
                kwargs["stream"] = True
                response = await follow_hops(origin, *args, **kwargs)
                return await _read_probe(response, limit)
        if origin is None and kwargs.get("allow_redirects") is False:
            return await send(*args, **kwargs)
        return await follow_hops(origin, *args, **kwargs)

    session.request = request
