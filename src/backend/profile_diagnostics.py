"""Opt-in live profile diagnostics through the real GUI preparation pipeline."""
from __future__ import annotations

import asyncio
import json
import re
import tempfile
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Never
from unittest import SkipTest
from unittest.mock import patch
from urllib.parse import urlsplit

from base_api import BaseCore, ErrorMode, make_iterator_config
from curl_cffi import CurlECode, CurlError, CurlOpt
from curl_cffi.requests import AsyncSession, Headers
from PySide6.QtTest import QSignalSpy

from src.backend.diagnostic_rows import check_insertions, check_video_row
from src.backend.notifications import public_message
from src.shared.media import VideoFilters
from src.shared.provider_metadata import value
from src.shared.provider_routing import ContentKind, resolve_container, route_url


def fixture_path() -> Path:
    bundled = Path(__file__).with_name("profile_fixtures.json")
    return bundled if bundled.exists() else Path(__file__).resolve().parents[2] / "docs/url-routing-audit/profile-fixtures.json"


class ProfileFeedUnavailable(SkipTest):
    """A public identity exists, but its video feed is not publicly exposed."""

    def __init__(self, message: str, metadata: dict):
        super().__init__(message)
        self.metadata = metadata


def load_profile_cases(*, include_variants: bool = False, pattern: str = "") -> list[dict]:
    cases = json.loads(fixture_path().read_text(encoding="utf-8"))["cases"]
    selected, seen = [], set()
    for case in cases:
        if not case["positive_smoke_candidate"]:
            continue
        if not include_variants and case["tier"] != "primary":
            continue
        if pattern and pattern.casefold() not in f"{case['id']} {case['url']}".casefold():
            continue
        if case["url"] in seen:
            continue
        seen.add(case["url"])
        selected.append(case)
    if not selected:
        raise ValueError("No positive profile fixtures match this selection")
    return selected


class MetadataOnlyRequests:
    """Block transfers/segment GETs; allow bounded MP4 resolution metadata reads."""

    def __init__(self):
        self.blocked: list[str] = []
        self.requests = 0
        self._stack = ExitStack()

    def reject(self, operation: str) -> Never:
        self.blocked.append(operation)
        raise AssertionError(f"Media download attempted during metadata-only diagnostics: {operation}")

    def _range(self, url, method, headers) -> tuple[int, int] | None:
        if method.upper() == "HEAD":
            return None
        path = urlsplit(url).path.lower()
        requested = Headers(headers).get("Range") if headers else None
        if not path.endswith(".m3u8") and not (requested and path.endswith(".mp4")) and re.search(
            r"\.(?:mp4|m4s|ts|m2ts|webm|mkv|mov|flv|aac|mp3)(?:/|$)", path,
        ):
            self.reject("media/segment GET")
        # Image dimensions and extensionless metadata URLs can also use ranges.
        if requested is None:
            return None
        match = re.fullmatch(r"bytes=([0-9]+)-([0-9]+)", requested, re.IGNORECASE)
        if not match:
            self.reject("unbounded metadata range")
        start, end = int(match[1]), int(match[2])
        if not 0 <= end - start < 2 * 1024 * 1024:
            self.reject("invalid metadata range")
        return start, end

    def __enter__(self):
        original = BaseCore.request
        acquire = AsyncSession.pop_curl
        limit = ContextVar[int | None]("metadata_limit", default=None)

        async def limited_handle(session):
            # A session can serve multiple tasks. Only touch this transfer's
            # checked-out handle, which curl_cffi resets on return to the pool.
            curl = await acquire(session)
            if (size := limit.get()) is not None:
                try:
                    curl.setopt(CurlOpt.MAXFILESIZE_LARGE, size)
                except BaseException:
                    session.release_curl(curl)
                    raise
            return curl

        async def request(core, url, *args, **kwargs):
            bounds = self._range(url, kwargs.get("method", "GET"), kwargs.get("headers"))
            self.requests += 1
            if bounds is None:
                return await original(core, url, *args, **kwargs)
            start, end = bounds
            with limit.set(end - start + 1):
                try:
                    response = await original(core, url, *args, **kwargs)
                except Exception as error:
                    # BaseCore wraps the transport failure in a retry exception.
                    cause = error
                    while cause is not None:
                        if isinstance(cause, CurlError) and cause.code == CurlECode.FILESIZE_EXCEEDED:
                            self.reject("oversized metadata response")
                        cause = cause.__cause__
                    raise
            match = re.fullmatch(r"bytes (\d+)-(\d+)/(?:\d+|\*)", response.headers.get("Content-Range", ""))
            if (response.status_code != 206 or not match or int(match[1]) != start
                    or not start <= int(match[2]) <= end or len(response.content) != int(match[2]) - start + 1):
                self.reject("invalid metadata range response")
            return response

        with ExitStack() as stack:
            stack.enter_context(patch.object(BaseCore, "request", request))
            stack.enter_context(patch.object(AsyncSession, "pop_curl", limited_handle))
            for name in (
                "download", "download_segment", "threaded_download", "_threaded_download",
                "legacy_download", "_legacy_download", "fetch_bytes",
            ):
                async def forbidden(*args, operation=name, **kwargs):
                    self.reject(operation)
                stack.enter_context(patch.object(BaseCore, name, forbidden))
            self._stack = stack.pop_all()
        return self

    def __exit__(self, *error):
        return self._stack.__exit__(*error)


@contextmanager
def diagnostic_settings(*, items: int = 2):
    """Bound work without writing test settings into the user's QSettings."""
    from src.backend import application, clients, download_manager, preparation, video_processor

    class Overlay:
        def __init__(self, source, overrides):
            self.source, self.overrides = source, overrides

        def __getattr__(self, name):
            return self.overrides[name] if name in self.overrides else getattr(self.source, name)

    with tempfile.TemporaryDirectory(prefix="porn-fetch-provider-test-") as directory, ExitStack() as stack:
        # Existing public clients use this shared configuration, independent of QSettings.
        stack.enter_context(patch.object(clients.config, "request_attempts", 1))
        for module in (application, clients, download_manager, preparation, video_processor):
            stack.enter_context(patch.object(module, "app_settings", Overlay(module.app_settings, {
                "result_limit": items, "output_path": directory, "retries": 1,
                "model_videos": 2, "enable_logging": False, "processing_delay": 0,
            })))
        yield Path(directory).resolve()


@contextmanager
def metadata_only_check(*, items: int):
    """Fail even when provider code catches a blocked transfer and returns a row."""
    with MetadataOnlyRequests() as guard, diagnostic_settings(items=items) as directory:
        try:
            yield guard, directory
        except Exception as error:
            if guard.blocked:
                raise AssertionError(f"Blocked media download attempts: {guard.blocked}") from error
            raise
        if guard.blocked:
            raise AssertionError(f"Blocked media download attempts: {guard.blocked}")


class PreparationErrors:
    """Include quiet and coalesced lookup errors, ignoring earlier cases."""

    def __init__(self, backend):
        self.notifications = backend.notifications
        self.previous = {entry["id"]: entry["count"] for entry in self.notifications.entries}
        self.messages = QSignalSpy(backend.showMessage)

    def latest(self) -> str:
        for entry in self.notifications.entries:
            if entry["severity"] == "error" and entry["count"] > self.previous.get(entry["id"], 0):
                return public_message(entry["message"])
        if self.messages.count():
            return public_message(self.messages.at(0)[0])
        return ""


def _http_url(value) -> bool:
    return isinstance(value, str) and urlsplit(value).scheme in {"http", "https"} and bool(urlsplit(value).hostname)


async def verify_stream(source, quality: str | int) -> dict:
    """Resolve stream URLs; any MP4 metadata ranges remain bounded by the guard."""
    from src.backend import clients

    master = value(source, "m3u8_base_url")
    if isinstance(source, clients.yj_Video):
        from src.shared.youjizz import quality_label
        label = await quality_label(source, quality)
        master = source.hls_urls[label]
    if isinstance(source, clients.pd_Video):
        url = await clients.get_direct_url_legacy(source, quality)
    elif isinstance(source, clients.yp_Video) and source.is_hls is False:
        url = master  # This provider stores its MP4 fallback in the same field.
    elif master:
        segments = await source.core.get_segments(master, quality)
        if not segments or not all(_http_url(url) for url in segments):
            raise AssertionError("HLS playlist did not resolve to a nonempty list of absolute segment URLs")
        return {"kind": "hls", "segments": len(segments)}
    else:
        url = await clients.get_direct_url_legacy(source, quality)
    if not _http_url(url):
        raise AssertionError("Direct-file metadata did not contain a usable HTTP(S) stream URL")
    return {"kind": "direct", "url_resolved": True}


async def test_profile_url(backend, model, case: dict, *, timeout: float = 90, items: int = 2) -> dict:
    from src.backend import clients

    async def check():
        route = route_url(case["url"])
        if route.provider != case["provider"] or route.kind != ContentKind.PROFILE:
            raise AssertionError(f"Wrong provider/content route: {route}")
        options = make_iterator_config(
            load_specific_sources=(), max_page_concurrency=1, max_item_concurrency=1,
            page_error_mode=ErrorMode.RAISE, item_error_mode=ErrorMode.RAISE,
        )
        target = await resolve_container(clients.client_for(route.provider), route, pages=1, iterator_config=options)
        name = getattr(target, "name", None)
        profile_metadata = {}
        if route.provider == "youjizz" and getattr(target, "user_id", None) and name is None:
            # YouJizz independently permits uploads while hiding the profile
            # name. Preserve that privacy rather than inventing an identity.
            if not target.public_videos or target.banned:
                raise AssertionError("This YouJizz user has no public upload feed")
            profile_metadata = {"public_videos": True, "profile_public": target.is_public}
            name = backend._iterator_display_name(target, case["url"], "model / channel")
        elif route.provider == "xnxx" and name is None:
            # XNXX's public User schema exposes counts, but no name field.
            for field in ("total_videos_count", "total_pages_count"):
                value = getattr(target, field)
                if not isinstance(value, int) or value <= 0:
                    raise AssertionError(f"Profile has no positive {field}")
                profile_metadata[field] = value
            name = backend._iterator_display_name(target, case["url"], "model / channel")
        elif not isinstance(name, str) or name.strip().casefold() in {"", "unknown", "n/a"}:
            raise AssertionError("The profile did not load a meaningful name")
        expected = case.get("expected_factory")
        if expected and type(target).__name__.casefold() != expected.removeprefix("get_").casefold():
            raise AssertionError(f"Expected {expected}, got {type(target).__name__}")
        before = model.rowCount()
        inserted = QSignalSpy(model.rowsInserted)
        errors = PreparationErrors(backend)
        try:
            await backend._process_model_url(
                case["url"], "$index-$title", VideoFilters(), pages=1, iterator_config=options,
                resolved_profile=target,
            )
        except Exception as error:
            # Require the recorded feed error after verifying the public
            # identity. Other failures in the same fixture still fail the test.
            expected_error = case.get("public_feed_error")
            if (case.get("public_video_feed_unavailable") and expected_error
                    and expected_error in str(error) and model.rowCount() == before):
                raise ProfileFeedUnavailable(
                    "Public profile metadata verified; the public User page exposes no video listing",
                    {"profile": type(target).__name__, "profile_name": name, "rows": 0,
                     "feed_attempted": True, "feed_error": str(error)},
                ) from error
            raise
        count = model.rowCount() - before
        if error_message := errors.latest():
            raise AssertionError(f"GUI preparation failed: {error_message}")
        if count == 0 and case.get("public_video_feed_unavailable"):
            raise ProfileFeedUnavailable(
                "Public profile metadata verified; this User's video feed is login-only or not publicly exposed",
                {"profile": type(target).__name__, "profile_name": name, "rows": 0,
                 "feed_attempted": True, "gui_errors": []},
            )
        check_insertions(inserted, before, count, items)
        streams = []
        for row in range(before, model.rowCount()):
            video, _ = check_video_row(backend, model, row, directory)
            if not isinstance(video.length, int) or video.length <= 0:
                raise AssertionError("List row has no positive video duration")
            if not _http_url(video.url) or not _http_url(video.thumbnail_url) or not video.video_id:
                raise AssertionError("List row has missing video/thumbnail URLs or media identity")
            if not isinstance(video.tags, list):
                raise AssertionError("List row has invalid tag metadata")
            if video.origin_iterator_url != case["url"] or video.origin_iterator_name != name:
                raise AssertionError("List row lost its originating profile identity")
            quality = video.selected_quality or (min(video.qualities) if video.qualities else "best")
            streams.append(await verify_stream(video.source_video, quality))
        return {"profile": type(target).__name__, "profile_name": name, "profile_metadata": profile_metadata,
                "rows": count, "streams": streams}

    with metadata_only_check(items=items) as (guard, directory):
        result = await asyncio.wait_for(check(), timeout)
        result["metadata_requests"] = guard.requests
    return result
