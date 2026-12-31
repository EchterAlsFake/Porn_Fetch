"""Verified DNS over HTTPS for curl's c-ares and threaded resolver builds.

libcurl's nested DoH requests independently read environment proxies, perform
system HTTPS-record lookups for the resolver and may ignore interface binding.
Keep curl's native A/AAAA/HTTPS and ECH processing, but give its c-ares client
one loopback nameserver while a transfer is active. Never change OS settings.
"""
from __future__ import annotations

import errno
import ipaddress
import os
import re
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from functools import cache
from urllib.parse import urlsplit

import certifi
from curl_cffi import Curl, CurlOpt, ffi, lib, requests

from .curl_ca import curl_ca_path
from .errors import SNILeak
from .post_quantum import PostQuantumError, native_doh_guard, require_backend, tls_options

# Bootstrap the resolver without sending its own name to the system resolver.
_BOOTSTRAP = {
    "doh.applied-privacy.net": ("146.255.56.98", "2a02:1b8:10:234::2"),
    "dns.mullvad.net": ("194.242.2.2", "2a07:e340::2"),
    "dns.quad9.net": ("9.9.9.9", "2620:fe::fe", "149.112.112.112", "2620:fe::9"),
    "cloudflare-dns.com": ("1.1.1.1", "2606:4700:4700::1111", "1.0.0.1", "2606:4700:4700::1001"),
    "security.cloudflare-dns.com": ("1.1.1.2", "2606:4700:4700::1112", "1.0.0.2", "2606:4700:4700::1002"),
    "family.cloudflare-dns.com": ("1.1.1.3", "2606:4700:4700::1113", "1.0.0.3", "2606:4700:4700::1003"),
    "unfiltered.adguard-dns.com": ("94.140.14.140", "2a10:50c0::1:ff", "94.140.14.141", "2a10:50c0::2:ff"),
    "dns.google": ("8.8.8.8", "2001:4860:4860::8888", "8.8.4.4", "2001:4860:4860::8844"),
    "localhost": ("127.0.0.1", "::1"),
}
_TYPE = "application/dns-message"
_workers = ThreadPoolExecutor(max_workers=12, thread_name_prefix="pf-doh")
_slots = threading.BoundedSemaphore(48)
_lock = threading.Lock()
_active = {}


def resolver_endpoint(url):
    """An optional fragment pins a custom resolver's IP without changing TLS identity."""
    try:
        parts = urlsplit(url)
        host = parts.hostname
        if (parts.scheme != "https" or not host or parts.username is not None or parts.port == 0
                or not re.fullmatch(r"[a-z0-9.:-]+", host) or not url.isprintable() or any(c.isspace() for c in url)):
            raise ValueError
        if ":" in host:
            ipaddress.IPv6Address(host)
            if parts.fragment:
                raise ValueError
        port = parts.port or 443
        addresses = _BOOTSTRAP.get(host)
        if parts.fragment or not addresses:
            addresses = (str(ipaddress.ip_address(parts.fragment or host)),)
        return parts._replace(fragment="").geturl(), host, port, addresses
    except (ValueError, TypeError) as error:
        raise SNILeak("Use an HTTPS DNS resolver with a known address, an IP address or a #IP bootstrap address.") from error


@cache
def uses_cares():
    """The bundled Android curl uses its threaded resolver, without DNS_SERVERS."""
    curl = Curl()
    try:
        return b"c-ares/" in curl.version()
    finally:
        curl.close()


def threaded_doh(session, endpoint, interface, proxy, trust_env, pq_mode="prefer"):
    """Pin the bootstrap for curl's built-in DoH on builds without c-ares.

    The nested HTTPS transfer ignores binding and parent proxy settings.
    SOCKS4/5 local resolution can skip DoH. Reject unsafe combinations before
    sending the resolver or the destination any traffic.
    """
    # curl 8.23's nested DoH inherits SSL_EC_CURVES but not SSLVERSION.
    # An RSA-only TLS 1.2 resolver can still receive a query without any group.
    if pq_mode == "strict" and not native_doh_guard():
        raise PostQuantumError("This DNS client cannot require hybrid TLS. Use Tor for media or choose Prefer.")
    if interface:
        raise SNILeak("This curl build cannot bind encrypted DNS to an interface. Use a remote-DNS proxy by IP or Tor.")
    if proxy and proxy.partition(":")[0].lower() in {"socks4", "socks5"}:
        raise SNILeak("This curl build needs SOCKS4a or SOCKS5h when encrypted DNS is enabled.")
    for key in ("https_proxy", "HTTPS_PROXY", "all_proxy", "ALL_PROXY", "http_proxy"):
        value = os.getenv(key)
        if not value:
            continue
        # A trusted numeric remote-DNS gateway needs no system DNS itself.
        try:
            gateway = urlsplit(value)
            if not trust_env or gateway.scheme not in {"https", "http", "socks4a", "socks5h"}:
                raise ValueError
            ipaddress.ip_address(gateway.hostname)
        except ValueError:
            raise SNILeak("This curl build cannot isolate encrypted DNS from environment proxies. "
                          "Remove the environment proxy or configure an app proxy by IP with remote DNS.") from None
    url, host, port, addresses = endpoint
    if host not in addresses and ":" not in host:
        ips = ",".join(f"[{ip}]" if ":" in ip else ip for ip in addresses)
        session.curl_options[CurlOpt.RESOLVE] = [f"{host}:{port}:{ips}".encode("ascii")]
    return {"doh_url": url}


def _session(host, port, address, interface, pq_mode):
    # CONNECT_TO uses a numeric socket address while preserving the original
    # HTTP host and certificate name. RESOLVE alone still triggers type 65.
    options = {CurlOpt.PROXY: b"", CurlOpt.NOPROXY: b"", CurlOpt.ECH: b"false"}
    # A filename in verify would be re-encoded by curl_cffi on Windows.
    options[CurlOpt.CAINFO] = curl_ca_path(certifi.where())
    options.update(tls_options(pq_mode))
    if host != address:
        target = f"[{address}]" if ":" in address else address
        mapping = f"{host}:{port}:{target}:{port}".encode("ascii")
        entries = lib.curl_slist_append(ffi.NULL, mapping)
        if entries == ffi.NULL:
            raise MemoryError
        options[CurlOpt.CONNECT_TO] = ffi.gc(entries, lib.curl_slist_free_all)
    return requests.Session(trust_env=False, verify=True, interface=interface,
                            curl_options=options, http_version="v2", discard_cookies=True,
                            use_thread_local_curl=False)


def _exchange(query, endpoint, interface, guard=None, pq_mode="prefer", *, sessions=None):
    url, host, port, addresses = endpoint
    if pq_mode == "strict":
        require_backend()
    for address in addresses:
        # A previous bootstrap IP may have timed out while the GUI changed
        # routes. Do not start another resolver connection on the old path.
        if guard:
            guard.check()
        try:
            if sessions is None:
                connection = _session(host, port, address, interface, pq_mode)
            else:
                if address not in sessions:
                    sessions[address] = _session(host, port, address, interface, pq_mode)
                connection = nullcontext(sessions[address])
            with connection as client:
                response = client.post(url, content=query, timeout=(2, 4), allow_redirects=False,
                                       headers={"Accept": _TYPE, "Content-Type": _TYPE})
                if guard:
                    guard.check()
                question = _question(query)
                answer = response.content
                if (response.status_code == 200 and response.headers.get("content-type", "").split(";")[0].strip().lower() == _TYPE
                        and 12 <= len(answer) <= 65507 and answer[:2] == query[:2] and answer[2] & 128
                        and question is not None and _question(answer) == question):
                    return answer
        except requests.exceptions.RequestException:
            continue
    raise OSError("Encrypted DNS unavailable")


def _question(message):
    """The loopback stub accepts a single uncompressed question."""
    if message[4:6] != b"\0\1":
        return None
    offset = 12
    while offset < len(message) and offset < 12 + 255:
        size = message[offset]
        if size > 63:
            return None
        if not size:
            if offset == 12 or offset + 5 > len(message):
                return None
            return message[12:offset].lower(), message[offset + 1:offset + 5]
        offset += size + 1
    return None


def _wire_name(host):
    labels = host.rstrip(".").encode("idna").lower().split(b".")
    return b"".join(bytes([len(label)]) + label for label in labels)


class _Resolver:
    def __init__(self, endpoint, interface, host, proxy_only, guard, pq_mode):
        self.pq_mode = pq_mode
        self.guard = guard
        self.endpoint = endpoint
        self.interface = interface
        self.key = endpoint, interface, host, proxy_only, guard, pq_mode
        self.host = _wire_name(host)
        self.proxy_only = proxy_only
        self.queried = {self.host}
        self.users = 0
        # c-ares asks for A, AAAA and HTTPS together. Share the verified
        # connection only inside this resolver's route, host and TLS policy.
        self._upstream_lock = threading.Lock()
        self._sessions = {}
        self._retry_after = 0.0
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            self.sock.bind(("127.0.0.1", 0))
            self.sock.settimeout(0.25)
            self.address = "127.0.0.1:%d" % self.sock.getsockname()[1]
        except OSError:
            self.sock.close()
            raise

    def accepts(self, query):
        # c-ares can append the local DNS search domain to a name when
        # only one address family exists. Keep that suffix on the device.
        question = _question(query)
        if question is None:
            return False
        name, _ = question
        if name == self.host:
            return True
        if b"\x06_https" in name:
            name = name.split(b"\x06_https", 1)[1]
            if name == self.host:
                return True
        if name in self.queried:
            return True
        if self.proxy_only or any(name.startswith(previous) for previous in self.queried):
            return False
        # Native redirects can request another host during the same transfer.
        if len(self.queried) >= 64:
            return False
        self.queried.add(name)
        return True

    def serve(self):
        try:
            while True:
                try:
                    # The extra byte also detects truncation on Unix.
                    query, peer = self.sock.recvfrom(4097)
                except OSError as error:
                    # Winsock reports a reply to a closed c-ares UDP port on
                    # the next receive. Other lookups still share this socket.
                    if not isinstance(error, (TimeoutError, ConnectionResetError)) and error.errno != errno.EMSGSIZE:
                        raise
                    with _lock:
                        if not self.users:
                            _active.pop(self.key, None)
                            return
                    continue
                if (not self.users or peer[0] != "127.0.0.1" or not 17 <= len(query) <= 4096
                        or query[2] & 0xf8 or query[4:6] != b"\0\1"):
                    continue
                if not self.accepts(query):
                    self.sock.sendto(query[:2] + b"\x81\x83" + query[4:], peer)
                elif _slots.acquire(blocking=False):
                    try:
                        _workers.submit(self.reply, query, peer)
                    except RuntimeError:  # Python is shutting down.
                        _slots.release()
                        return
        finally:
            with _lock:
                if _active.get(self.key) is self:
                    del _active[self.key]
            self.sock.close()
            with self._upstream_lock:
                for client in self._sessions.values():
                    client.close()
                self._sessions.clear()

    def reply(self, query, peer):
        try:
            # A curl handle can move between workers but must have only one
            # owner at a time. Never hold the global listener lock over I/O.
            with self._upstream_lock:
                if not self.users or self.sock.fileno() < 0:
                    return
                # Stop immediate SERVFAIL retries multiplying a failed TLS
                # handshake. The configured fallback has its own resolver.
                answer = query[:2] + b"\x81\x82" + query[4:]
                if time.monotonic() >= self._retry_after:
                    try:
                        answer = _exchange(query, self.endpoint, self.interface, self.guard,
                                           self.pq_mode, sessions=self._sessions)
                    except Exception:
                        self._retry_after = time.monotonic() + 0.25
            self.sock.sendto(answer, peer)
        except OSError:
            pass  # The transfer ended or was cancelled.
        finally:
            _slots.release()


@contextmanager
def encrypted_dns(url, interface, host, proxy_only=False, guard=None, pq_mode="prefer"):
    key = resolver_endpoint(url), interface, host, proxy_only, guard, pq_mode
    with _lock:
        if key not in _active:
            resolver = _Resolver(*key)
            try:
                threading.Thread(target=resolver.serve, name="pf-resolver", daemon=True).start()
            except (OSError, RuntimeError):
                # The worker takes ownership of the socket only once started.
                resolver.sock.close()
                raise
            _active[key] = resolver
        resolver = _active[key]
        resolver.users += 1
    try:
        yield resolver.address
    finally:
        with _lock:
            resolver.users -= 1
