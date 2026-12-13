"""Single-hop connectivity check shared by the GUI and CLI."""
from __future__ import annotations

import re
from urllib.parse import urlsplit

from curl_cffi.const import CurlInfo, CurlOpt
from curl_cffi.requests import AsyncSession

from .curl_ca import curl_ca_path
from .network_policy import Connection, trusted_ca_options
from .tor_transport import all_traffic_enabled

PROXY_TEST_URL = "https://speed.cloudflare.com/__down?bytes=262144"
SUPPORTED_PROXY_SCHEMES = frozenset({"http", "https", "socks4", "socks4a", "socks5", "socks5h"})


def validate_proxy_url(proxy_url: str) -> str:
    """Return a normalized proxy URL or raise ValueError with a UI-safe reason."""
    proxy_url = proxy_url.strip()
    if not proxy_url:
        raise ValueError("Enter a proxy address.")
    if re.search(r"\s", proxy_url):
        raise ValueError("The proxy URL cannot contain whitespace.")

    try:
        parsed = urlsplit(proxy_url)
        port = parsed.port
    except ValueError as error:
        raise ValueError("The proxy host or port is malformed.") from error

    if parsed.scheme.lower() not in SUPPORTED_PROXY_SCHEMES:
        raise ValueError("Choose HTTP, HTTPS, SOCKS4, SOCKS4A, SOCKS5, or SOCKS5H.")
    if not parsed.hostname:
        raise ValueError("Enter a proxy host.")
    if port is None:
        raise ValueError("Enter a proxy port.")
    if not 1 <= port <= 65535:
        raise ValueError("The proxy port must be between 1 and 65535.")
    if parsed.path not in ("", "/") or parsed.query or parsed.fragment:
        raise ValueError("A proxy URL cannot contain a path, query, or fragment.")
    return proxy_url


async def probe_proxy(settings, proxy_url, timeout, *, verify_ssl, ca_file=None, use_saved_auth=False, url=None):
    if all_traffic_enabled(settings):
        raise ValueError("Turn off All app traffic Tor routing before testing a custom proxy.")
    proxy_url = validate_proxy_url(proxy_url)
    url = url or PROXY_TEST_URL
    connection = Connection.from_settings(settings, proxy=proxy_url)
    options = connection.session_options()
    if not use_saved_auth or proxy_url != settings.proxy.strip():
        options["proxy_auth"] = None
    if ca_file is not None:
        options["curl_options"][CurlOpt.PROXY_CAINFO] = (
            curl_ca_path(ca_file) if ca_file else trusted_ca_options()[CurlOpt.PROXY_CAINFO]
        )
    if not verify_ssl and proxy_url.lower().startswith("https://"):
        options["curl_options"][CurlOpt.PROXY_SSL_VERIFYPEER] = 0
        options["curl_options"][CurlOpt.PROXY_SSL_VERIFYHOST] = 0
    info = [CurlInfo.CONNECT_TIME, CurlInfo.STARTTRANSFER_TIME, CurlInfo.SSL_VERIFYRESULT,
            CurlInfo.PROXY_SSL_VERIFYRESULT, CurlInfo.USED_PROXY]
    async with AsyncSession(**options, timeout=timeout, verify=verify_ssl, http_version="v2", curl_infos=info) as session:
        with connection.resolve(url, session) as resolver:
            response = await session.get(url, allow_redirects=False, **resolver)
        response.raise_for_status()
        if response.status_code != 200 or not response.infos.get(CurlInfo.USED_PROXY) or not response.content:
            raise ValueError("The proxy test did not return the expected response.")
        return response
