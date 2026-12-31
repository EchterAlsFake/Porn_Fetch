"""Network policy shared by CLI, desktop and Android provider sessions."""
from __future__ import annotations

import socket
from urllib.parse import urlsplit

from curl_cffi.const import CurlOpt

from .errors import SNILeak
from .network_policy import FAIL_CLOSED_PROXY, Connection, remote_dns, trusted_ca_options
from .network_policy import require_network_choice as require_network_choice
from .post_quantum import mode_for, tls_options


def has_ip_route(family: socket.AddressFamily) -> bool:
    """Ask the kernel for a route without sending a datagram or resolving a name."""
    if family == socket.AF_INET6 and not socket.has_ipv6:
        return False
    address = "2001:db8::1" if family == socket.AF_INET6 else "192.0.2.1"
    try:
        with socket.socket(family, socket.SOCK_DGRAM) as probe:
            probe.connect((address, 443))
        return True
    except OSError:
        return False


def media_preferences(settings):
    # GUI sessions can outlive a settings edit while active work drains.
    # Only compare preferences from the same source, before route overrides.
    keys = ("pq_mode", "proxy_ca_file", "require_protected_connection", "proxy", "proxy_auth", "proxy_ssl_verification", "verify_ssl", "interface",
            "dns_over_https", "dns_server", "doh_endpoint", "fallback_dns",
            "trust_environment", "trust_env", "require_ech", "encrypted_ch", "encrypted_client_hello")
    return (getattr(settings, "service_transport", None) == "tor_all",
            *(getattr(settings, key, None) for key in keys))


def session_identity(settings):
    """Trust and routing boundaries across which cookies must not be copied."""
    if getattr(settings, "service_transport", None) == "tor_all":
        route = ("tor_all",)
    else:
        route = (getattr(settings, "proxy", ""), getattr(settings, "proxy_auth", ""), getattr(settings, "proxy_ca_file", ""),
                 getattr(settings, "proxy_ssl_verification", getattr(settings, "verify_ssl", True)),
                 getattr(settings, "interface", ""),
                 getattr(settings, "trust_environment", False) and not getattr(settings, "require_protected_connection", False),
                 getattr(settings, "require_ech", False))
    # Do not replay a Strict account session on a connection that may downgrade.
    return route + ("strict",) if mode_for(settings) == "strict" else route


def checkpoint_scope(settings):
    # A resumed HLS manifest or range state can contain a signed URL.
    import hashlib
    scope = session_identity(settings)
    return hashlib.sha256(repr(scope).encode()).hexdigest()


def configure_media_route(config):
    """Apply constraints to a freshly populated runtime config, never to saved preferences."""
    tor = config.service_transport == "tor_all"
    if tor:
        config.require_ech = False
        config.proxy = FAIL_CLOSED_PROXY
        config.interface = config.proxy_auth = None
        config.ip_resolve = None
        config.verify_ssl = True
    elif getattr(config, "network_choice_pending", False):
        config.proxy = FAIL_CLOSED_PROXY
    config.proxy_resolver = None
    if remote_dns(config.proxy):
        if not tor:
            config.proxy_resolver = config.dns_over_https
        config.dns_over_https = config.fallback_dns = None
    if mode_for(config) == "strict":
        config.verify_ssl = True
        config.custom_ja3 = None
        if config.http_version != "v1":
            config.http_version = "v2"
    if config.proxy or config.require_ech or getattr(config, "require_protected_connection", False):
        config.trust_env = False
        if tor or config.http_version != "v1":
            config.http_version = "v2"
    if config.require_ech:
        config.verify_ssl = True


def configure_session(config, session):
    """Install transport options on every new session, including clones and retries."""
    options = session.curl_options
    proxy = config.proxy
    required = getattr(config, "require_ech", False) and getattr(config, "service_transport", None) != "tor_all"
    mode = mode_for(config)
    options.update(tls_options(mode))
    if mode == "strict":
        session.verify = True
        if not proxy and getattr(config, "service_transport", None) != "tor_all":
            options[CurlOpt.PROXY] = b""
    if proxy or required or mode == "strict":
        session.trust_env = False
        options[CurlOpt.NOPROXY] = b""
    # Nested curl DoH handles would escape our proxy and interface policy.
    options.pop(CurlOpt.DOH_URL, None)
    if not getattr(config, "trust_env", False) or proxy or required or mode == "strict":
        options.update(trusted_ca_options())
    # Validate the binding at request time so an invalid saved value cannot
    # prevent the GUI from starting and letting the user correct it.
    session.interface = None
    if proxy and proxy.lower().startswith("socks5://") and not getattr(config, "ip_resolve", None):
        # curl can hand a single address to the SOCKS server. Avoid choosing
        # an unreachable address family on single-stack networks.
        if not has_ip_route(socket.AF_INET6):
            options[CurlOpt.IPRESOLVE] = 1
        elif not has_ip_route(socket.AF_INET):
            options[CurlOpt.IPRESOLVE] = 2
    options[CurlOpt.PROTOCOLS_STR] = b"http,https" if getattr(config, "local_http", False) else b"https"
    options[CurlOpt.REDIR_PROTOCOLS_STR] = b"https"
    options[CurlOpt.FOLLOWLOCATION] = 0
    if required:
        options[CurlOpt.ECH] = b"hard"
    elif hasattr(CurlOpt, "ECH"):
        enabled = getattr(config, "encrypted_client_hello", False) and not remote_dns(proxy)
        options[CurlOpt.ECH] = b"true" if enabled else b"false"


def media_connection(config) -> Connection:
    """Validate the applied non-Tor media settings without opening a connection."""
    if getattr(config, "require_ech", False):
        if config.proxy:
            raise SNILeak("Required ECH cannot use a custom proxy. Choose Tor for all app traffic or remove the proxy.")
        resolver = getattr(config, "dns_over_https", None)
        if not resolver or urlsplit(str(resolver)).scheme != "https":
            raise SNILeak("Required ECH needs an HTTPS DNS resolver.")
    return Connection.from_settings(config)


def enforce_media_route(config, settings, kwargs, *, proxy, required) -> Connection:
    """Reject stale or unavailable routes before curl can issue any requests."""
    if proxy == FAIL_CLOSED_PROXY:
        raise SNILeak("The selected privacy route is unavailable. Check your network settings and retry.")
    if (getattr(settings, "proxy", None) or None) != proxy:
        raise SNILeak("The media proxy changed. Retry with a fresh connection.")
    if getattr(settings, "require_ech", False) and not required:
        raise SNILeak("ECH requirements changed. Retry with a fresh connection.")
    strict = mode_for(config) == "strict"
    if strict:
        kwargs["verify"] = True
    if proxy or required or strict or getattr(config, "require_protected_connection", False):
        kwargs.pop("proxies", None)
        kwargs["proxy"] = proxy or ""
        kwargs["http_version"] = "v1" if config.http_version == "v1" else "v2"
    if required:
        kwargs["verify"] = True
    return media_connection(config)
