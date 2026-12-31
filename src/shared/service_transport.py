"""App services use the chosen network connection or their dedicated Tor onion route."""
from __future__ import annotations

import asyncio
import re
import tempfile
import time
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path
from urllib.parse import urlsplit

from base_api import BaseCore
from base_api.modules.config import RuntimeConfig
from curl_cffi import CurlError, requests
from curl_cffi.const import CurlECode
from tuf.ngclient.fetcher import FetcherInterface

from .errors import SNILeak
from .network_policy import Connection, remote_dns, request_sender, require_network_choice
from .post_quantum import PostQuantumError, mode_for
from .route_guard import guard_for
from .tor_runtime import (
    ONION_CONNECT_TIMEOUT,
    TOR_BINARY_MISSING_MESSAGE,
    TOR_LAUNCH_MESSAGE,
    TorBinaryMissing,
    TorLaunchError,
    TorUnavailable,
    checked_proxy,
    runtime,
)
from .translation_markers import QT_TRANSLATE_NOOP
from .update_io import run_worker

ONION_ORIGIN = "http://pornfetchc5ct7s7uiervf4ziymmus5gy33gyqc6vkdtqyr5pbxrxmid.onion"
SERVICE_ORIGINS = {"https://api.pornfetch.to": "", "https://pornfetch.to": "", "https://licenses.pornfetch.to": "/licensing"}
# An empty message clears a notice from the same service. Runtime notices
# have no service token and are cleared when Tor itself becomes ready.
failure_listener: Callable[[str, object | None], None] | None = None
NETWORK_ERRORS = (ConnectionError, TimeoutError, requests.exceptions.RequestException)


def _write_chunk(destination, data):
    remaining = memoryview(data)
    while remaining:
        written = destination.write(remaining)
        if not written:
            raise OSError("Could not write the update file")
        remaining = remaining[written:]


def _verify_download(path, target):
    with path.open("rb") as source:
        target.verify_length_and_hashes(source)


def _check_download_route(original: Connection | None, current: Connection) -> None:
    # The Tor toggle alone cannot detect a proxy removal, a new interface,
    # a changed DNS policy or a revoked route generation during backoff.
    if original is not None and current != original:
        raise SNILeak("The update connection changed. Restart the download.")


class TorServiceFailure(TorUnavailable):
    """A failure on the app-owned service route, never a media-provider error."""


def service_failure_message(kind, *, detail=""):
    if kind == "missing":
        return TOR_BINARY_MISSING_MESSAGE
    if kind == "launch":
        return TOR_LAUNCH_MESSAGE
    message = {
        "bootstrap": QT_TRANSLATE_NOOP("TorStatus", "Tor could not start or connect for Porn Fetch updates and licensing."),
        "connection": QT_TRANSLATE_NOOP("TorStatus", "Porn Fetch's update or licensing server could not be reached through Tor. The onion service or Tor connection may be unavailable."),
        "server": QT_TRANSLATE_NOOP("TorStatus", "Porn Fetch's update or licensing server returned a temporary error over Tor. Tor itself may still be connected."),
        "metadata": QT_TRANSLATE_NOOP("TorStatus", "Porn Fetch's update server did not return readable signed update metadata over Tor. The onion gateway or update repository may be misconfigured. No update was installed."),
    }[kind]
    if detail:
        message += "\n\n" + detail
    return "\n\n".join((
        message,
        QT_TRANSLATE_NOOP("TorStatus", "No direct connection was attempted. Retry, or turn off Tor by selecting Off under "
                          "Tor routing in Privacy settings and retry using a direct connection."),
        QT_TRANSLATE_NOOP("TorStatus", "If All app traffic is selected, video downloads and third-party websites also require Tor."),
    ))


def service_mode(settings=None):
    value = getattr(settings, "service_transport", None)
    if value == "tor_all":
        return "tor"
    if value in {"direct", "tor"}:
        return value
    return "direct"


class ServicePolicy:
    def __init__(self, settings=None, *, manager=None):
        self.settings = settings
        self.manager = manager or runtime
        self.last_failure = ""
        self._notice_source = object()
        self._failure_kind = ""
        self._qt_mode = None
        changed = getattr(settings, "serviceTransportChanged", None)
        if changed is not None and hasattr(changed, "connect"):
            self._qt_mode = service_mode(settings)
            changed.connect(self._set_mode)

    def _set_mode(self, value):
        self._qt_mode = "tor" if value == "tor_all" else value
        self.last_failure = ""
        self._failure_kind = ""

    def _notify(self, message):
        listener = failure_listener
        if listener is not None:
            source = None if self._failure_kind in {"missing", "launch", "bootstrap"} else self._notice_source
            try:
                listener(message, source)
            except RuntimeError:
                # A queued GUI adapter may already have been destroyed on exit.
                pass

    def failed(self, kind, *, detail=""):
        message = service_failure_message(kind, detail=detail)
        self.last_failure = message
        self._failure_kind = kind
        self._notify(message)
        return TorServiceFailure(message)

    def _recovered(self):
        self.last_failure = ""
        self._failure_kind = ""
        self._notify("")

    def metadata_verified(self):
        # A successful HTTP response alone doesn't establish that its contents
        # are readable signed metadata.
        if self._failure_kind == "metadata":
            self._recovered()

    def ready(self):
        require_network_choice(self.settings)
        if mode_for(self.settings) == "strict":
            raise PostQuantumError("Strict mode blocks the Tor onion service, which does not use hybrid TLS.")
        try:
            return checked_proxy(self.manager.ensure_ready())
        except TorBinaryMissing as error:
            raise self.failed("missing") from error
        except TorLaunchError as error:
            raise self.failed("launch") from error
        except (TorUnavailable, OSError) as error:
            raise self.failed("bootstrap") from error

    def response_received(self, status, *, via_tor):
        if via_tor and status >= 500:
            self.failed("server")
        elif via_tor and 200 <= status < 300 and self.last_failure and self._failure_kind != "metadata":
            self._recovered()

    @property
    def tor_enabled(self):
        return (self._qt_mode if self._qt_mode is not None else service_mode(self.settings)) == "tor"

    def check_route(self, expected, proxy):
        if self.tor_enabled != expected or bool(proxy) != expected:
            raise TorUnavailable("Service routing changed. Retry the request.")

    def connection(self, via_tor, tor_proxy):
        self.check_route(via_tor, tor_proxy)
        if via_tor:
            return Connection(proxy=tor_proxy, guard=guard_for(self.settings), pq_mode=mode_for(self.settings))
        return Connection.from_settings(self.settings)

    def backup_connection(self, connection, fallback, error):
        # Only a local DNS failure before transmission permits replaying a POST.
        if (not isinstance(error, CurlError) or error.code != CurlECode.COULDNT_RESOLVE_HOST
                or not connection.resolver or not fallback or fallback == connection.resolver
                or remote_dns(connection.proxy)):
            return None
        if (self.connection(False, None) != connection
                or getattr(self.settings, "fallback_dns", None) != fallback):
            raise SNILeak("The connection changed. Retry with a fresh session.") from error
        return replace(connection, resolver=fallback)

    def route(self, url):
        require_network_choice(self.settings)
        parsed = urlsplit(url)
        origin = f"{parsed.scheme}://{parsed.netloc}"
        if (not parsed.hostname or parsed.username is not None or parsed.port == 0 or parsed.fragment
                or not url.isprintable() or "\\" in parsed.netloc or any(c.isspace() for c in parsed.netloc)):
            raise ValueError("Invalid service URL")
        if not self.tor_enabled:
            if parsed.scheme != "https":
                raise ValueError("Direct service requests require HTTPS")
            return url, None
        if origin == ONION_ORIGIN:
            rewritten = url
        elif origin in SERVICE_ORIGINS:
            rewritten = ONION_ORIGIN + SERVICE_ORIGINS[origin] + parsed.path
            if parsed.query:
                rewritten += "?" + parsed.query
        else:
            raise TorUnavailable("This service has no configured onion route")
        proxy = self.ready()
        if not self.tor_enabled:
            self.manager.stop()
            raise TorUnavailable("Tor routing changed while connecting")
        return rewritten, proxy


class ServiceCore(BaseCore):
    def __init__(self, settings=None, *, policy=None):
        self.policy = policy or ServicePolicy(settings)
        self._connection = None
        config = RuntimeConfig()
        config.verify_ssl = True
        config.trust_env = False
        config.cookies = None
        config.request_attempts = 1
        config.http_version = "v2"
        config.dns_over_https = None
        super().__init__(configuration=config)

    async def _prepare_connection(self, via_tor, proxy):
        connection = self.policy.connection(via_tor, proxy)
        if self._connection is not None and self._connection != connection:
            # Drop DNS caches, reusable sockets and proxy authentication from
            # the previous route before sending anything with new preferences.
            await self.close()
            # A second settings change may have happened while closing.
            connection = self.policy.connection(via_tor, proxy)
        self._connection = connection
        self.initialize_session()
        return connection

    def initialize_session(self):
        # BaseCore enters the context before we select a route. curl_cffi
        # reads environment CA bundles at construction, so wait for the route.
        if self._connection is None:
            return
        self.configuration.trust_env = self._connection.trust_env
        super().initialize_session()
        if self.session is not None:
            options = self._connection.session_options()
            self.session.curl_options.update(options["curl_options"])
            self.session.interface = self._connection.interface
            self.session.proxy_auth = self._connection.auth

    @property
    def tor_enabled(self):
        return self.policy.tor_enabled

    async def prepare(self):
        if self.tor_enabled:
            await asyncio.to_thread(self.policy.ready)

    async def _send(self, connection, session, url, **options):
        with connection.resolve(url, session) as resolver:
            return await request_sender(session.request)(url=url, **options, **resolver)

    def _backup_session(self, connection):
        # Keep negative DNS caches and native DoH bootstrap addresses isolated.
        return requests.AsyncSession(**connection.session_options(), headers=self.default_headers,
                                     impersonate=self.configuration.impersonation)

    async def _send_with_fallback(self, connection, session, url, **options):
        fallback = getattr(self.policy.settings, "fallback_dns", None)
        try:
            return await self._send(connection, session, url, **options)
        except CurlError as error:
            if options["allow_redirects"]:
                raise
            backup = self.policy.backup_connection(connection, fallback, error)
            if backup is None:
                raise
        async with self._backup_session(backup) as other:
            return await self._send(backup, other, url, **options)

    async def request(self, url, *, method="GET", headers=None, json_data=None,
                      timeout=None, allow_redirects=False, retry_non_idempotent=False):
        via_tor = self.tor_enabled
        if timeout is None:
            timeout = (ONION_CONNECT_TIMEOUT if via_tor else 30, 120)
        routed, proxy = await asyncio.to_thread(self.policy.route, url)
        connection = await self._prepare_connection(via_tor, proxy)
        assert self.session is not None
        # HTTP onion requests must not send h2c upgrades to an HTTPS gateway.
        try:
            response = await self._send_with_fallback(
                connection, self.session, routed, method=method, headers=headers, json=json_data, timeout=timeout,
                allow_redirects=False, verify=True, proxy=connection.request_proxy,
                http_version="v1" if proxy else "v2",
            )
        except NETWORK_ERRORS as error:
            if proxy:
                raise self.policy.failed("connection") from error
            raise
        self.policy.response_received(response.status_code, via_tor=bool(proxy))
        return response

    async def fetch_bytes(self, url, **kwargs):
        response = await self.request(url, **kwargs)
        response.raise_for_status()
        return response.content

    async def download_verified(self, url, target, path, *, on_progress=None):
        via_tor = self.tor_enabled
        original = None
        fallback = getattr(self.policy.settings, "fallback_dns", None)
        backup = None
        for attempt in range(3):
            routed, proxy = await asyncio.to_thread(self.policy.route, url)
            connection = await self._prepare_connection(via_tor, proxy)
            _check_download_route(original, connection)
            original = connection
            if backup and getattr(self.policy.settings, "fallback_dns", None) != fallback:
                raise SNILeak("The update connection changed. Restart the download.")
            try:
                context = self._backup_session(backup) if backup else nullcontext(self.session)
                async with context as session:
                    return await self._download_verified(routed, target, path, session=session, on_progress=on_progress,
                                                         connection=backup or connection, via_tor=via_tor,
                                                         notify_failure=attempt == 2)
            except NETWORK_ERRORS as error:
                if attempt == 2 or isinstance(error, requests.exceptions.SSLError):
                    raise
                if backup is None:
                    backup = self.policy.backup_connection(connection, fallback, error)
                    if backup:
                        continue
                await asyncio.sleep(attempt + 1)

    async def _download_verified(self, routed, target, path, *, session, on_progress, connection, via_tor, notify_failure):
        assert session is not None
        total = 0
        temporary = None
        try:
            with connection.resolve(routed, session) as resolver:
                async with session.stream(
                    "GET", routed, proxy=connection.request_proxy, allow_redirects=False, verify=True,
                    timeout=(ONION_CONNECT_TIMEOUT if via_tor else 15, 30), http_version="v1",
                    headers={"Accept-Encoding": "identity"}, **resolver,
                ) as response:
                    self.policy.response_received(response.status_code, via_tor=via_tor)
                    if response.status_code != 200:
                        raise ValueError(f"Update download failed (HTTP {response.status_code})")
                    # Batch small network chunks to avoid a thread dispatch for
                    # every packet. Unbuffered close cannot flush on the UI thread.
                    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".update-", buffering=0,
                                                     delete=False) as destination:
                        temporary = Path(destination.name)
                        pending = bytearray()
                        async for chunk in response.aiter_content(chunk_size=65536):
                            if connection.guard:
                                connection.guard.check()
                            total += len(chunk)
                            if total > target.length:
                                raise ValueError("Update download exceeds signed length")
                            pending.extend(chunk)
                            if len(pending) >= 1024 * 1024:
                                await run_worker(_write_chunk, destination, pending)
                                pending.clear()
                            if on_progress:
                                on_progress(total)
                        if pending:
                            await run_worker(_write_chunk, destination, pending)
            await run_worker(_verify_download, temporary, target)
            if connection.guard:
                connection.guard.check()
            temporary.replace(path)
            temporary = None
        except NETWORK_ERRORS as error:
            if via_tor and notify_failure:
                raise self.policy.failed("connection") from error
            raise
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)


class ServiceFetcher(FetcherInterface):
    """Synchronous streaming TUF adapter; TUF owns size/hash verification."""
    def __init__(self, settings=None, *, policy=None):
        self.policy = policy or ServicePolicy(settings)
        self.on_chunk = None

    def _fetch(self, url):
        from tuf.api.exceptions import DownloadHTTPError

        received = 0
        expected_size = None
        via_tor = self.policy.tor_enabled
        original = None
        fallback = getattr(self.policy.settings, "fallback_dns", None)
        backup = None
        for attempt in range(3):
            routed, proxy = self.policy.route(url)
            connection = self.policy.connection(via_tor, proxy)
            _check_download_route(original, connection)
            original = connection
            if backup and getattr(self.policy.settings, "fallback_dns", None) != fallback:
                raise SNILeak("The update connection changed. Restart the download.")
            connection = backup or connection
            headers = {"Accept-Encoding": "identity"}
            if received:
                headers["Range"] = f"bytes={received}-"
            try:
                # HTTP/1.1 avoids HTTP/2 stream resets seen on release downloads.
                # Each retry retains the selected route and TUF verifies the final bytes.
                with (requests.Session(verify=True, **connection.session_options()) as session,
                      connection.resolve(routed, session) as resolver):
                    with session.stream("GET", routed, proxy=connection.request_proxy, allow_redirects=False,
                                        timeout=(ONION_CONNECT_TIMEOUT if via_tor else 15, 30),
                                        http_version="v1", headers=headers, **resolver) as response:
                        self.policy.response_received(response.status_code, via_tor=bool(proxy))
                        if response.status_code != (206 if received else 200):
                            raise DownloadHTTPError("Update download failed", response.status_code)
                        if received:
                            match = re.fullmatch(r"bytes ([0-9]{1,20})-([0-9]{1,20})/([0-9]{1,20})", response.headers.get("Content-Range", ""))
                            if (not match or int(match[1]) != received or not received <= int(match[2]) == int(match[3]) - 1
                                    or expected_size not in (None, int(match[3]))):
                                raise DownloadHTTPError("Invalid resumed update response", response.status_code)
                            expected_size = int(match[3])
                        for chunk in response.iter_content(chunk_size=65536):
                            if connection.guard:
                                connection.guard.check()
                            received += len(chunk)
                            if expected_size is not None and received > expected_size:
                                raise DownloadHTTPError("Overlong resumed update", response.status_code)
                            if self.on_chunk:
                                self.on_chunk(len(chunk))
                            yield chunk
                        if expected_size is not None and received < expected_size:
                            raise ConnectionError("Incomplete resumed update")
                return
            except NETWORK_ERRORS as error:
                if attempt < 2 and not isinstance(error, requests.exceptions.SSLError):
                    if backup is None:
                        backup = self.policy.backup_connection(connection, fallback, error)
                        if backup:
                            continue
                    time.sleep(attempt + 1)
                    continue
                if proxy:
                    raise self.policy.failed("connection") from error
                raise
