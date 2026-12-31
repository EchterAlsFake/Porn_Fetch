"""Shared connection settings for services and auxiliary HTTP clients, without Qt."""
from __future__ import annotations

import ipaddress
from collections.abc import Callable
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import TypedDict
from urllib.parse import urlsplit

import certifi
from curl_cffi.const import CurlOpt

from .curl_ca import curl_ca_path
from .encrypted_dns import encrypted_dns, resolver_endpoint, threaded_doh, uses_cares
from .errors import SNILeak
from .post_quantum import PostQuantumError, check_route, mode_for, require_backend, tls_options
from .route_guard import RouteGuard, guard_for

# Never use this sentinel as a live proxy, even if a service happens to listen there.
FAIL_CLOSED_PROXY = "socks5h://127.0.0.1:9"

# Resolve at send time so a reused session never captures another task's wrapper.
request_wrapper: ContextVar[Callable[[Callable], Callable] | None] = ContextVar("request_wrapper", default=None)


def request_sender(send):
    wrapper = request_wrapper.get()
    return wrapper(send) if wrapper is not None else send


def remote_dns(proxy: str | None) -> bool:
    return bool(proxy and proxy.partition(":")[0].lower() in {"http", "https", "socks4a", "socks5h"})


def require_network_choice(settings):
    if getattr(settings, "network_choice_pending", False) is True:
        raise SNILeak("Choose a connection in Porn Fetch before making network requests.")


def require_protected_route(settings, proxy=None):
    """Check policy before any DNS or connection. Environment proxies are bypassable."""
    if getattr(settings, "require_protected_connection", False) is not True:
        return
    if getattr(settings, "service_transport", "") == "tor_all":
        return
    interface = getattr(settings, "interface", None)
    if not proxy and not (interface and interface.strip()):
        raise SNILeak("Connection paused. Select Tor for all traffic, an app proxy or a network interface.")
    if not resolver_for(settings, proxy):
        if proxy and remote_dns(proxy):
            try:
                ipaddress.ip_address(urlsplit(proxy).hostname)
                return
            except ValueError:
                pass
        raise SNILeak("Connection paused. Enable encrypted DNS or use a remote DNS proxy by IP.")


def is_loopback(host):
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return host == "localhost"


def require_https(url, *, local=False):
    """Reject ambiguous authorities and embedded credentials before handing a URL to curl."""
    try:
        parsed = urlsplit(url)
        if (not parsed.hostname or parsed.username is not None or parsed.port == 0
                or "\\" in parsed.netloc or any(ord(c) < 32 for c in url)):
            raise ValueError
        if parsed.scheme == "https" or (local and parsed.scheme == "http" and is_loopback(parsed.hostname)):
            return
    except (ValueError, TypeError):
        pass
    raise SNILeak("This connection requires a valid HTTPS address without embedded credentials.")


def bound_interface(value):
    """Never let libcurl retry an unknown interface name as a DNS hostname."""
    if not value:
        return None
    address = value.strip()
    if address.startswith("if!"):
        address = address[3:]
    elif address.startswith("host!"):
        address = address[5:]
    if not address or "!" in address or "\0" in address:
        raise SNILeak("Use a network interface name or local IP address.")
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return "if!" + address
    # A wildcard would let Windows select a different adapter after a route change.
    source = ip.ipv4_mapped if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None else ip
    if source.is_unspecified:
        raise SNILeak("Select a specific local IP address or network interface instead of a wildcard.")
    return "host!" + str(ip)


def trusted_ca_options():
    # curl_cffi reads CA environment variables even with trust_env disabled.
    ca = curl_ca_path(certifi.where())
    return {CurlOpt.CAINFO: ca, CurlOpt.PROXY_CAINFO: ca}


def resolver_for(settings, proxy):
    value = getattr(settings, "dns_over_https", None)
    if isinstance(value, bool):
        if not value and not getattr(settings, "require_ech", False) and mode_for(settings) != "strict":
            return None
        value = getattr(settings, "dns_server", None) or getattr(settings, "doh_endpoint", None)
        if not value:
            raise SNILeak("DNS over HTTPS requires a resolver address.")
    if remote_dns(proxy):
        # The target name goes to the proxy. Its own hostname, if any, still
        # needs an address before a tunnel can be opened.
        try:
            ipaddress.ip_address(urlsplit(proxy).hostname)
            return None
        except ValueError:
            if value is None:
                value = getattr(settings, "proxy_resolver", None)
    if value is not None and not value.strip():
        raise SNILeak("DNS over HTTPS requires a resolver address.")
    return value


class SessionOptions(TypedDict):
    trust_env: bool
    interface: str | None
    proxy: str | None
    proxy_auth: tuple[str, str] | None
    curl_options: dict[CurlOpt, str | bytes | int]


@dataclass(frozen=True, repr=False)
class Connection:
    proxy: str | None = None
    auth: tuple[str, str] | None = None
    interface: str | None = None
    resolver: str | None = None
    trust_env: bool = False
    guard: RouteGuard | None = None
    proxy_ca_file: str = ""
    pq_mode: str = "prefer"

    @classmethod
    def from_settings(cls, settings, *, proxy=None):
        require_network_choice(settings)
        proxy = (proxy or getattr(settings, "proxy", "") or "").strip() or None
        if proxy == FAIL_CLOSED_PROXY:
            raise SNILeak("The selected proxy is unavailable.")
        require_protected_route(settings, proxy)
        mode = mode_for(settings)
        trust_env = (not proxy and not getattr(settings, "require_protected_connection", False)
                     and bool(getattr(settings, "trust_environment", getattr(settings, "trust_env", False))))
        check_route(mode, proxy, trust_env)
        resolver = resolver_for(settings, proxy)
        if mode == "strict" and not resolver:
            raise PostQuantumError("Strict mode requires a DNS over HTTPS resolver.")
        auth = getattr(settings, "proxy_auth", "") or ""
        return cls(proxy, tuple(auth.split(":", 1)) if proxy and ":" in auth else None,
                   bound_interface(getattr(settings, "interface", None)), resolver,
                   trust_env and mode != "strict", guard_for(settings),
                   getattr(settings, "proxy_ca_file", "") if proxy and proxy == getattr(settings, "proxy", "") else "", mode)

    @property
    def request_proxy(self):
        return None if self.trust_env else self.proxy or ""

    def session_options(self) -> SessionOptions:
        options = {} if self.trust_env else {CurlOpt.NOPROXY: b"", **trusted_ca_options()}
        options.update(tls_options(self.pq_mode))
        if self.pq_mode == "strict" and not self.proxy:
            options[CurlOpt.PROXY] = b""
        if self.proxy_ca_file and self.proxy and self.proxy.lower().startswith("https://"):
            options[CurlOpt.PROXY_CAINFO] = curl_ca_path(self.proxy_ca_file)
        return SessionOptions(trust_env=self.trust_env, interface=self.interface, proxy=self.proxy, proxy_auth=self.auth,
                              curl_options=options)

    @contextmanager
    def resolve(self, url, session):
        if self.guard:
            self.guard.watch(session)
        if self.pq_mode == "strict":
            require_backend()
            require_https(str(url))
        if not self.resolver:
            yield {}
            return
        if not uses_cares():
            yield threaded_doh(session, resolver_endpoint(self.resolver), self.interface, self.proxy, self.trust_env, self.pq_mode)
            return
        remote = remote_dns(self.proxy)
        host = urlsplit(self.proxy if remote else str(url)).hostname
        if not host:
            raise SNILeak("Missing connection hostname.")
        with encrypted_dns(self.resolver, self.interface, host, remote, self.guard, self.pq_mode) as address:
            yield {"dns": address}
