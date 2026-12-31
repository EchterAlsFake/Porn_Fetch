"""Single-hop connectivity check shared by the GUI and CLI."""
from __future__ import annotations

import re
from urllib.parse import urlsplit

from curl_cffi import CurlError
from curl_cffi.const import CurlECode, CurlInfo, CurlOpt
from curl_cffi.requests import AsyncSession
from curl_cffi.requests.exceptions import CertificateVerifyError, SSLError, Timeout

from .curl_ca import curl_ca_path
from .errors import SNILeak
from .network_policy import Connection, trusted_ca_options
from .translation_markers import QT_TRANSLATE_NOOP

PROXY_TEST_BYTES = 256 * 1024
PROXY_TEST_URL = f"https://speed.cloudflare.com/__down?bytes={PROXY_TEST_BYTES}"
SUPPORTED_PROXY_SCHEMES = frozenset({"http", "https", "socks4", "socks4a", "socks5", "socks5h"})


class ProxyProbeError(ValueError):
    """Fixed, translatable messages safe to display even with proxy credentials."""


def proxy_error_message(error: Exception) -> str:
    """Expose only fixed messages. Raw curl errors may include proxy credentials."""
    if isinstance(error, ProxyProbeError):
        return str(error)
    if isinstance(error, SNILeak):
        return QT_TRANSLATE_NOOP("ProxyProbe", "Your connection settings blocked this test. Check the network route and DNS settings.")
    if isinstance(error, (Timeout, TimeoutError)):
        return QT_TRANSLATE_NOOP("ProxyProbe", "The proxy test timed out. Check the address and port and try again.")
    if isinstance(error, CertificateVerifyError):
        return QT_TRANSLATE_NOOP("ProxyProbe", "Certificate verification failed. Check the proxy address and trusted certificate.")
    if isinstance(error, SSLError):
        if error.code == CurlECode.SSL_CACERT_BADFILE:
            return QT_TRANSLATE_NOOP("ProxyProbe", "Could not read the trusted certificate file. Check the PEM file and try again.")
        if error.code == CurlECode.SSL_CONNECT_ERROR:
            return QT_TRANSLATE_NOOP("ProxyProbe", "TLS handshake failed. Check the proxy protocol and port.")
        return QT_TRANSLATE_NOOP("ProxyProbe", "The TLS configuration is unsupported or incomplete. Check your proxy settings.")
    return QT_TRANSLATE_NOOP("ProxyProbe", "Could not connect through this proxy. Check the address and credentials.")


def validate_proxy_url(proxy_url: str) -> str:
    """Check the raw authority before handing the same URL to curl."""
    proxy_url = proxy_url.strip(" ")
    if not proxy_url:
        raise ProxyProbeError(QT_TRANSLATE_NOOP("ProxyProbe", "Enter a proxy address."))
    if re.search(r"[\s\x00-\x1f\x7f\\]|%(?:0[0-9a-f]|1[0-9a-f]|7f)", proxy_url, re.I):
        raise ProxyProbeError(QT_TRANSLATE_NOOP(
            "ProxyProbe", "Remove whitespace, control characters and backslashes from the proxy address."))
    try:
        parsed = urlsplit(proxy_url)
        port = parsed.port
    except ValueError:
        raise ProxyProbeError(QT_TRANSLATE_NOOP("ProxyProbe", "The proxy host or port is malformed.")) from None

    if parsed.scheme not in SUPPORTED_PROXY_SCHEMES:
        raise ProxyProbeError(QT_TRANSLATE_NOOP("ProxyProbe", "Choose HTTP, HTTPS, SOCKS4, SOCKS4A, SOCKS5, or SOCKS5H."))
    if parsed.path not in ("", "/") or "?" in proxy_url or "#" in proxy_url:
        raise ProxyProbeError(QT_TRANSLATE_NOOP("ProxyProbe", "A proxy URL cannot contain a path, query, or fragment."))
    if not parsed.hostname:
        raise ProxyProbeError(QT_TRANSLATE_NOOP("ProxyProbe", "Enter a proxy host."))
    credentials, separator, address = parsed.netloc.rpartition("@")
    if separator and (not parsed.username or "@" in credentials or re.search(r"%(?![0-9a-fA-F]{2})", credentials)):
        raise ProxyProbeError(QT_TRANSLATE_NOOP(
            "ProxyProbe", "Enter a proxy username and URL-encode special characters in the credentials."))
    if port is None:
        raise ProxyProbeError(QT_TRANSLATE_NOOP("ProxyProbe", "Enter a proxy port."))
    if not 1 <= port <= 65535:
        raise ProxyProbeError(QT_TRANSLATE_NOOP("ProxyProbe", "The proxy port must be between 1 and 65535."))
    host = address.rsplit(":", 1)[0]
    if ("[" in host or "]" in host) and not (host.startswith("[") and host.endswith("]")):
        raise ProxyProbeError(QT_TRANSLATE_NOOP("ProxyProbe", "The proxy host or port is malformed."))
    return proxy_url


def validate_proxy_route(settings, proxy_url: str) -> str:
    """Reject settings that would block media even after a successful tunnel test."""
    proxy_url = validate_proxy_url(proxy_url)
    if getattr(settings, "service_transport", None) == "tor_all":
        raise ProxyProbeError(QT_TRANSLATE_NOOP(
            "ProxyProbe", "Tor handles all app traffic. Choose another Tor mode before testing a proxy."))
    if getattr(settings, "require_ech", False):
        raise ProxyProbeError(QT_TRANSLATE_NOOP(
            "ProxyProbe", "Required ECH cannot be used with a custom proxy. Keep ECH or choose a proxy."))
    if getattr(settings, "pq_mode", None) == "strict":
        raise ProxyProbeError(QT_TRANSLATE_NOOP(
            "ProxyProbe", "Strict post-quantum mode blocks custom proxies. Review your connection settings."))
    return proxy_url


async def probe_proxy(settings, proxy_url, timeout, *, verify_ssl, ca_file=None, use_saved_auth=False):
    proxy_url = validate_proxy_route(settings, proxy_url)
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
    # Enforce the limit in curl, including for responses without Content-Length.
    options["curl_options"][CurlOpt.MAXFILESIZE_LARGE] = PROXY_TEST_BYTES
    info = [CurlInfo.CONNECT_TIME, CurlInfo.STARTTRANSFER_TIME, CurlInfo.SSL_VERIFYRESULT,
            CurlInfo.PROXY_SSL_VERIFYRESULT, CurlInfo.USED_PROXY]
    async with AsyncSession(**options, timeout=timeout, verify=verify_ssl, http_version="v2", curl_infos=info) as session:
        with connection.resolve(PROXY_TEST_URL, session) as resolver:
            try:
                response = await session.get(PROXY_TEST_URL, allow_redirects=False, accept_encoding="identity", **resolver)
            except CurlError as error:
                if error.code not in (CurlECode.FILESIZE_EXCEEDED, CurlECode.PARTIAL_FILE):
                    raise
                raise ProxyProbeError(QT_TRANSLATE_NOOP(
                    "ProxyProbe", "The proxy returned an incomplete or oversized test response.")) from None
        mime = response.headers.get("content-type", "").partition(";")[0].strip().lower()
        if (response.status_code != 200 or not response.infos.get(CurlInfo.USED_PROXY)
                or len(response.content) != PROXY_TEST_BYTES or mime in {"text/html", "application/xhtml+xml"}
                or response.content[:128].lstrip().lower().startswith((b"<!doctype html", b"<html"))):
            raise ProxyProbeError(QT_TRANSLATE_NOOP(
                "ProxyProbe", "Unexpected proxy response. Check for a sign-in page or network filter and try again."))
        return response
