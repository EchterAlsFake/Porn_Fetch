"""Tor routing for provider requests, including BaseCore's streaming downloads."""
from __future__ import annotations

import asyncio
import secrets
from contextvars import ContextVar
from copy import copy
from functools import partial, wraps
from pathlib import Path

from base_api import BaseCore
from base_api.modules.errors import DownloadCancelled, DownloadFailed
from curl_cffi import CurlError
from curl_cffi.const import CurlOpt

from .curl_ca import curl_ca_path
from .errors import SNILeak
from .media_limits import HostCooldowns, report_rate_limit
from .media_redirects import discard_stream, download_origin, install_media_redirects
from .media_routing import FAIL_CLOSED_PROXY as FAIL_CLOSED_PROXY
from .media_routing import configure_session, enforce_media_route, media_preferences, remote_dns, require_network_choice
from .network_policy import Connection, request_sender, require_https, trusted_ca_options
from .post_quantum import PostQuantumError, mode_for, require_backend
from .public_media import RestrictedMediaError, check_public_host
from .remux import RemuxProgress, replace_existing_remux
from .route_guard import guard_for, interrupted
from .tor_runtime import TorUnavailable, checked_proxy, runtime
from .transfer_activity import measured_request

ALL_TRAFFIC_NOTICE = (
    "Tor routes provider requests, downloads, updates and licensing through Tor relays. "
    "Your network may still recognize or block Tor. An exit relay can see destinations. "
    "Other apps and browser links keep their usual connections.\n\n"
    "Large downloads use shared bandwidth and can slow the network for others. "
    "Use this option only when you need it. If Tor is unavailable, requests stop."
)

_settings = None
_segment_target = ContextVar("media_segment_target", default=None)
_segment_progress = ContextVar("media_segment_progress", default=None)


class _SegmentProgress:
    """BaseCore counts attempts, including failed segments, in its callback."""

    def __init__(self, callback):
        self.callback = callback
        self.failed = 0
        self.reported = 0

    def __call__(self, position, total):
        # A resume starts with the count of previously saved segments. Workers
        # can finish together, so only advance once we know a segment succeeded.
        completed = position - self.failed
        if completed > self.reported:
            self.reported = completed
            self.callback(completed, total)


def configure(settings):
    """Set the active frontend's settings for auxiliary app network requests."""
    global _settings
    _settings = settings


def active_settings():
    return _settings


def all_traffic_enabled(settings=None):
    active = settings if settings is not None else _settings
    require_network_choice(active)
    return getattr(active, "service_transport", "direct") == "tor_all"


def auxiliary_connection():
    """Snapshot the app route for non-provider requests, including installations."""
    settings = active_settings()
    if all_traffic_enabled(settings):
        mode = mode_for(settings)
        if mode == "strict":
            require_backend()
        connection = Connection(proxy=checked_proxy(runtime.ensure_ready()), guard=guard_for(settings), pq_mode=mode)
        if settings is not active_settings() or not all_traffic_enabled(settings) or mode != mode_for(settings):
            raise TorUnavailable("Tor routing changed while connecting. Retry the request.")
        return connection
    return Connection.from_settings(settings)


def tor_options(proxy):
    """Force remote DNS and TCP, ignoring environment bypasses and custom proxies."""
    return dict(proxy=checked_proxy(proxy), trust_env=False, interface=None, http_version="v2",
                curl_options={**trusted_ca_options(), CurlOpt.NOPROXY: b"", CurlOpt.DOH_URL: b"", CurlOpt.RESOLVE: [],
                              CurlOpt.ECH: b"false", CurlOpt.IPRESOLVE: 0})


class MediaCore(BaseCore):
    def __init__(self, configuration, *, settings=None, manager=None, account_only=False):
        super().__init__(configuration=configuration)
        self.account_only = account_only
        self.routing_settings = settings if settings is not None else configuration
        self.tor_manager = manager or runtime
        # Tor isolates circuits by SOCKS credentials. Never send account or
        # upstream proxy credentials to Tor. Keep one identity across range calls.
        self._isolation = (secrets.token_hex(16), "media")
        self._source_preferences = None
        self._session_preferences = None
        self._dns_fallback_core = None
        self._dns_fallback_session = None
        self._dns_fallback_lock = asyncio.Lock()
        self._paused_files: dict[str, str] = {}
        self._cooldowns = HostCooldowns()

    def reset_identity(self):
        """Clear per-identity state held outside curl, retaining host rate limits."""
        self.latest_key = None
        self.latest_key_time = 0.0
        self._challenge_generation += 1
        self._challenge_ready_at = 0.0
        self._raw_heads.clear()
        self._inflight_text_requests.clear()
        self.cache.clear()
        self._paused_files.clear()
        self._isolation = (secrets.token_hex(16), "media")
        self.default_headers.clear()
        self._source_preferences = None

    def clone_for_retry(self, configuration):
        """Retain the same routing and account boundary when a provider renews a session."""
        clone = MediaCore(configuration, settings=self.routing_settings, manager=self.tor_manager,
                          account_only=self.account_only)
        clone._isolation = self._isolation
        clone._cooldowns = self._cooldowns
        clone._source_preferences = self._source_preferences or self._session_preferences
        return clone

    def _convert_ts_to_mp4(self, input_path, output_path, callback=None, *, metadata=None, thumbnail=None):
        # BaseCore otherwise reports only the final byte count after FFmpeg exits.
        if not isinstance(callback, RemuxProgress):
            return super()._convert_ts_to_mp4(
                input_path, output_path, callback, metadata=metadata, thumbnail=thumbnail,
            )
        binary = getattr(self.configuration, "ffmpeg_path", None)
        if metadata is not None or thumbnail is not None:
            try:
                return callback.convert(input_path, output_path, binary, metadata, thumbnail)
            except (ImportError, OSError, RuntimeError, ValueError):
                self.logger.warning("Remux with metadata failed, retrying without tags")
        return callback.convert(input_path, output_path, binary, None, None)

    def validate_playback(self, url, *, is_premium=None):
        if not self.account_only:
            check_public_host(url)
            if is_premium is True:
                raise RestrictedMediaError()

    async def request(self, *args, **kwargs):
        if self.session is None and (guard := guard_for(self.configuration)):
            guard.check()
        with report_rate_limit():
            return await super().request(*args, **kwargs)

    async def legacy_download(self, url, configuration):
        # A fresh page can issue a different signed URL on every lookup. Keep
        # the URL that actually owns the partial bytes only in this public core.
        # The native downloader still checks URL hash, size, ETag and ranges.
        key = None if self.account_only else getattr(configuration, "checkpoint_key", None)
        if not key:
            return await self._download_file(url, configuration)
        from .download_recovery import has_range_validator

        identity = self._isolation
        previous = self._paused_files.pop(key, None)
        state = Path(configuration.resume_state_path or f"{configuration.path}.raw-state.json")
        selected = url
        if (previous and previous != url and await asyncio.to_thread(has_range_validator, state)
                and identity == self._isolation):
            selected = previous
        stop = configuration.stop_event
        try:
            try:
                return await self._download_file(selected, configuration)
            except DownloadFailed as error:
                response = getattr(error.__cause__, "response", None)
                if (selected == url or getattr(response, "status_code", None) not in {404, 410}
                        or identity != self._isolation or (stop is not None and stop.is_set())):
                    raise
                # The paused link expired. A different URL forces the native
                # downloader to start at byte zero, never splice two files.
                selected = url
                return await self._download_file(selected, configuration)
        except DownloadCancelled:
            if (identity == self._isolation and stop is not None and stop.is_set()
                    and not getattr(stop, "route_change", False) and state.is_file()):
                # Bound even abandoned pauses. Never persist signed URLs.
                if len(self._paused_files) >= 32:
                    self._paused_files.pop(next(iter(self._paused_files)))
                self._paused_files[key] = selected
            raise

    async def _download_file(self, url, configuration):
        with download_origin(self, url), report_rate_limit():
            return await super().legacy_download(url, configuration)

    async def get_segments(self, m3u8_url_master, quality):
        from .media_fallback import check_hls_source

        with check_hls_source(self):
            return await super().get_segments(m3u8_url_master, quality)

    async def download_segment(self, url, timeout, stop_event=None):
        # BaseCore owns the segment retry budget, stall detection and cancellation.
        with _segment_target.set((self, url)):
            progress = _segment_progress.get()
            try:
                result = await super().download_segment(url, timeout, stop_event)
            except Exception:
                if progress is not None:
                    progress.failed += 1
                raise
            if progress is not None and not (result[1] and result[2]):
                progress.failed += 1
            return result

    async def fetch_bytes(self, url, **kwargs):
        from .media_fallback import check_hls_source

        # Catch a missing segment before BaseCore turns the HTTP error into a
        # failed result. A missing thumbnail must never trigger MP4 recovery.
        if _segment_target.get() != (self, url):
            return await super().fetch_bytes(url, **kwargs)
        with check_hls_source(self):
            return await super().fetch_bytes(url, **kwargs)

    async def threaded_download(self, timeout, max_workers, pre_resolved_m3u8, configuration):
        callback = configuration.callback
        progress = _SegmentProgress(callback) if callback else None
        with download_origin(self, pre_resolved_m3u8), report_rate_limit(), _segment_progress.set(progress):
            configuration.callback = progress
            try:
                transfer = partial(super().threaded_download, timeout, max_workers, pre_resolved_m3u8)
                if getattr(configuration, "remux", False) and Path(configuration.path).exists():
                    return await replace_existing_remux(configuration, transfer)
                return await transfer(configuration)
            finally:
                configuration.callback = callback

    def detach_dns_fallback(self):
        """Transfer ownership of the old session's resolver to the cleanup task."""
        fallback = self._dns_fallback_core
        self._dns_fallback_core = None
        self._dns_fallback_session = None
        return fallback

    async def close(self):
        self._paused_files.clear()
        fallback = self.detach_dns_fallback()
        try:
            if fallback is not None:
                await fallback.close()
        finally:
            await super().close()

    async def _fallback_dns_request(self, session, args, kwargs):
        async with self._dns_fallback_lock:
            if self._dns_fallback_core is None or self._dns_fallback_session is not session:
                if self._dns_fallback_core is not None:
                    await self._dns_fallback_core.close()
                configuration = copy(self.configuration)
                configuration.dns_over_https = configuration.fallback_dns
                configuration.fallback_dns = None
                fallback = self.clone_for_retry(configuration)
                fallback.default_headers.update(self.default_headers)
                fallback.initialize_session()
                assert fallback.session is not None
                fallback.session.headers.update(session.headers)
                fallback.session.cookies.update(session.cookies)
                fallback.session.curl_options.update(session.curl_options)
                self._dns_fallback_core, self._dns_fallback_session = fallback, session
            fallback_session = self._dns_fallback_core.session
            assert fallback_session is not None
            fallback_session.headers.clear()
            fallback_session.headers.update(session.headers)
            fallback_session.cookies.clear()
            fallback_session.cookies.update(session.cookies)
        return await fallback_session.request(*args, **kwargs)

    def initialize_session(self):
        super().initialize_session()
        session = self.session
        if session is None or getattr(session, "_tor_routed", False):
            return
        configure_session(self.configuration, session)
        if self.account_only or not self.configuration.proxy:
            session.verify = session.verify or True
        elif not session.verify and self.configuration.proxy.lower().startswith("https://"):
            session.curl_options[CurlOpt.PROXY_SSL_VERIFYPEER] = 0
            session.curl_options[CurlOpt.PROXY_SSL_VERIFYHOST] = 0
        request = session.request
        self._session_preferences = media_preferences(self.routing_settings)
        preferences = self._source_preferences or self._session_preferences
        selected = copy(self.configuration)
        selected_proxy = selected.proxy
        guard = guard_for(selected)
        tor_session = getattr(self.routing_settings, "service_transport", None) == "tor_all"
        pq_mode = mode_for(selected)
        required = getattr(self.configuration, "require_ech", False)

        @wraps(request)
        async def routed_request(*args, **kwargs):
            url = kwargs.get("url") or (args[1] if len(args) > 1 else "")
            if not self.account_only:
                check_public_host(str(url))
                self._cooldowns.check(str(url))
            require_https(str(url), local=getattr(selected, "local_http", False))
            via_tor = all_traffic_enabled(self.routing_settings)
            if guard:
                guard.check()
            if pq_mode != mode_for(self.routing_settings):
                raise PostQuantumError("The post-quantum setting changed. Start a fresh session.")
            if via_tor != tor_session:
                raise TorUnavailable("Tor routing changed. Start a fresh session.")
            if kwargs.get("verify") is False and session.verify:
                kwargs["verify"] = session.verify
            # A request-specific resolver or interface would bypass the saved route.
            for option in ("dns", "doh_url", "interface"):
                kwargs.pop(option, None)
            route = Connection(guard=guard, pq_mode=pq_mode)
            if pq_mode == "strict":
                require_backend()
                for key in ("ja3", "extra_fp", "impersonate"):
                    kwargs.pop(key, None)
            if via_tor:
                # Guard the session, rather than only BaseCore.request: raw MP4
                # range downloads and streams also call the session directly.
                proxy = await asyncio.to_thread(self.tor_manager.ensure_ready)
                if not all_traffic_enabled(self.routing_settings) or pq_mode != mode_for(self.routing_settings):
                    raise TorUnavailable("Tor routing changed while connecting. Retry the request.")
                session.curl_options.update(tor_options(proxy)["curl_options"])
                session.trust_env = False
                session.interface = None
                session.proxy_auth = None
                kwargs.pop("proxies", None)
                kwargs.update(proxy=proxy, proxy_auth=self._isolation, interface=None, http_version="v2", verify=True)
                session._used_tor = True
            else:
                if getattr(session, "_used_tor", False):
                    raise TorUnavailable("Tor routing changed. Retry with a fresh connection.")
                if preferences != media_preferences(self.routing_settings):
                    raise SNILeak("Connection settings changed. Retry with a fresh session.")
                route = enforce_media_route(
                    selected, self.routing_settings, kwargs, proxy=selected_proxy, required=required,
                )
                if route.proxy_ca_file and selected_proxy and selected_proxy.lower().startswith("https://"):
                    session.curl_options[CurlOpt.PROXY_CAINFO] = curl_ca_path(route.proxy_ca_file)
                if route.interface:
                    kwargs["interface"] = route.interface
            try:
                with route.resolve(url, session) as resolver:
                    response = await measured_request(request_sender(request), *args, **kwargs, **resolver)
            except CurlError as error:
                if guard:
                    guard.check()
                # With hard ECH, Android curl can return a generic TLS error
                # before it sends a ClientHello. It cannot identify which
                # requirement failed when both protections are mandatory.
                if required and not via_tor and pq_mode == "strict" and error.code in (1, 4, 35):
                    raise SNILeak("Could not establish a connection with both ECH and post-quantum TLS.") from error
                if pq_mode == "strict" and error.code in (1, 4, 35, 59):
                    raise PostQuantumError("Could not establish verified TLS 1.3 with post-quantum key exchange.") from error
                if via_tor:
                    raise
                if required and error.code in (1, 4, 35, 101):
                    raise SNILeak("Required ECH could not establish a verified HTTPS connection.") from error
                fallback = getattr(self.configuration, "fallback_dns", None)
                if (error.code != 6 or remote_dns(selected_proxy) or not self.configuration.dns_over_https or not fallback
                        or fallback == self.configuration.dns_over_https or all_traffic_enabled(self.routing_settings)):
                    if pq_mode == "strict" and error.code == 6:
                        raise PostQuantumError(
                            "DNS resolution failed in Strict mode. Retry or check that the resolver is reachable "
                            "and supports hybrid TLS."
                        ) from error
                    raise
                self.logger.info("Primary DNS over HTTPS failed; trying the configured fallback")
                response = await self._fallback_dns_request(session, args, kwargs)
            try:
                if guard:
                    guard.check()
                if not self.account_only:
                    self._cooldowns.observe(str(url), response, selected.request_retry_max_delay, self.logger)
                    check_public_host(str(getattr(response, "url", "")))
            except Exception:
                # Until the response reaches the caller, we own its streaming task.
                if kwargs.get("stream"):
                    try:
                        await discard_stream(response)
                    except Exception:
                        self.logger.debug("Could not close a rejected media stream")
                raise
            return response

        @wraps(routed_request)
        async def monitored(*args, **kwargs):
            try:
                response = await routed_request(*args, **kwargs)
            except (CurlError, TorUnavailable) as error:
                interrupted(error)
                raise
            if kwargs.get("stream") and hasattr(response, "aiter_content"):
                chunks = response.aiter_content

                async def monitored_chunks(*params, **options):
                    try:
                        async for chunk in chunks(*params, **options):
                            if guard:
                                guard.check()
                            yield chunk
                    except CurlError as error:
                        interrupted(error)
                        raise

                response.aiter_content = monitored_chunks
            return response

        install_media_redirects(self, session, monitored)
        session._tor_routed = True
