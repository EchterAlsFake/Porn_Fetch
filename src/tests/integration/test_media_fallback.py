"""Loopback HTTPS tests for public playback recovery and signed-link resume."""
import asyncio
import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import certifi
from base_api import DownloadConfigHLS
from base_api.modules.errors import DownloadCancelled, DownloadFailed, HTTPStatusError, RateLimitError
from tube8_api import Video

from src.cli.downloads import DownloadController, download_video, has_resume_state
from src.cli.settings import CliSettings
from src.shared.download_recovery import prepare_public_checkpoint
from src.shared.media_fallback import PublicFileConfig, download, recovering_core
from src.shared.public_media import RestrictedMediaError
from src.shared.tor_transport import MediaCore
from src.tests.integration.test_network_routes import local_tls


class MediaRecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        tls, ca = local_tls(self.root)
        self.enterContext(patch.object(certifi, "where", return_value=ca))
        self.server = await asyncio.start_server(self.handle, "127.0.0.1", 0, ssl=tls)
        self.addAsyncCleanup(self.server.wait_closed)
        self.addCleanup(self.server.close)
        self.origin = f"https://127.0.0.1:{self.server.sockets[0].getsockname()[1]}"
        settings = CliSettings(timeout=3, request_attempts=1, download_workers=1, response_cache_mb=0, segment_cache_mb=0)
        self.core = MediaCore(settings.to_runtime_config())
        self.addAsyncCleanup(self.core.close)
        self.requests = []
        self.statuses = {}
        self.segment = b"sample segment"
        self.retry_after = "56015"
        self.body = bytes(range(256)) * 1024
        self.etag = '"first"'
        self.modified = None
        self.if_ranges = []
        self.file = self.root / "sample.mp4"
        self.state = self.root / "state"
        self.segments = self.root / "segments"
        self.item = SimpleNamespace(
            url=self.origin + "/page", title="Fixture", core=self.core,
            load_fields=AsyncMock(), m3u8_base_url=self.origin + "/master.m3u8",
            media_definitions=[{"format": "mp4", "remote": True, "videoUrl": "/list"}],
        )
        self.item.download = Video.download.__get__(self.item)

    async def handle(self, reader, writer):
        try:
            request = await reader.readuntil(b"\r\n\r\n")
            method, path, _ = request.decode("ascii").split(" ", 2)
            match = re.search(rb"(?i)range: bytes=(\d+)-(\d*)", request)
            start = int(match[1]) if match else 0
            if validator := re.search(rb"(?i)if-range: ([^\r]+)", request):
                self.if_ranges.append(validator[1].decode("ascii"))
            self.requests.append((method, path, start))
            status = self.statuses.get((method, path), self.statuses.get(path, 200))
            if isinstance(status, list):
                status = status.pop(0)
            headers = {}
            if status == 429:
                headers["Retry-After"] = self.retry_after
            if path == "/master.m3u8":
                body = b"#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=400000,RESOLUTION=426x240\nvideo.m3u8\n"
            elif path == "/video.m3u8":
                body = b"#EXTM3U\n#EXT-X-TARGETDURATION:5\n#EXTINF:5,\npart.ts\n#EXT-X-ENDLIST\n"
            elif path == "/part.ts":
                body = self.segment.pop(0) if isinstance(self.segment, list) else self.segment
            elif path == "/list":
                body = json.dumps([
                    {"format": "mp4", "quality": 1080, "videoUrl": self.origin + "/wrong-quality"},
                    {"format": "mp4", "quality": "240", "videoUrl": self.origin + "/file?old"},
                ]).encode()
            elif path.startswith("/file?"):
                body = self.body
                headers.update({"Accept-Ranges": "bytes", "Content-Type": "video/mp4"})
                if self.etag:
                    headers["ETag"] = self.etag
                if self.modified:
                    headers["Last-Modified"] = self.modified
                if match and status == 200:
                    end = int(match[2]) if match[2] else len(body) - 1
                    status = 206
                    headers["Content-Range"] = f"bytes {start}-{end}/{len(body)}"
                    body = body[start:end + 1]
            else:
                status, body = 404, b""
            headers.update({"Connection": "close", "Content-Length": len(body)})
            writer.write(f"HTTP/1.1 {status} Fixture\r\n".encode())
            for key, value in headers.items():
                writer.write(f"{key}: {value}\r\n".encode())
            writer.write(b"\r\n")
            if method == "GET":
                writer.write(body)
            await writer.drain()
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            writer.close()

    def configs(self, *, scope="guest", callback=None):
        key = prepare_public_checkpoint(self.file, self.state, self.segments, self.item.url, "240", scope)
        args = dict(quality=240, path=self.file, stop_event=asyncio.Event(), no_title=True,
                    callback=callback or (lambda *args: None))
        hls = DownloadConfigHLS(**args, return_report=True, segment_dir=str(self.segments),
                                segment_state_path=str(self.state), keep_segment_dir=True, remux=False)
        raw = PublicFileConfig(**args, checkpoint_key=key, max_workers=1, max_retries=0)
        return hls, raw

    async def test_metadata_probe_is_scoped_to_one_request(self):
        from src.shared.redgifs import _range

        url = self.origin + "/file?probe"
        data, total = await _range(self.core, url, 10, 79)
        self.assertEqual(total, len(self.body))
        self.assertEqual(data, self.body[10:80])
        self.assertEqual((await self.core.request(url)).content, self.body)
        self.assertEqual(self.requests, [("GET", "/file?probe", 10), ("GET", "/file?probe", 0)])

    async def test_cli_raw_pause_resume_and_purge_over_https(self):
        class Clip:
            __module__ = "xfreehd_api.api"

            @staticmethod
            async def download(config):
                return await self.core.legacy_download(self.origin + "/file?old", config)

        clip = Clip()
        clip.url = self.item.url
        settings = CliSettings(download_workers=1, timeout=3, write_metadata=False)

        for purge in (True, False):
            controller = DownloadController(url=clip.url, target=self.file, state_directory=self.root)

            def pause(position, total, unit):
                if unit == "bytes" and 0 < position < total and not controller.is_paused:
                    controller.pause()

            async def transfer(progress=None):
                return await download_video(clip, self.file, 240, settings, has_premium=False, controller=controller,
                                            available_qualities=[240], progress=progress)

            self.assertEqual((await transfer(pause)).status, "paused")
            checkpoint = Path(f"{self.file}.raw-state.json")
            retained = sum(json.loads(checkpoint.read_text())["progress"])
            self.assertGreater(retained, 0)
            if purge:
                self.assertTrue(controller.paused_store.purge(controller.paused_store.load()[0]))
                self.assertFalse(self.file.exists())
            else:
                self.requests.clear()
                controller.resume()
                self.assertEqual((await transfer()).status, "completed")
                self.assertIn(("GET", "/file?old", retained), self.requests)
                self.assertEqual(self.file.read_bytes(), self.body)
            self.assertFalse(has_resume_state(self.file, state_directory=self.root))
            self.assertEqual(controller.paused_store.load(), [])

    async def test_cli_hls_completion_over_https(self):
        controller = DownloadController(url=self.item.url, target=self.file, state_directory=self.root)
        with patch("src.shared.ffmpeg.has_ffmpeg", return_value=False):
            outcome = await download_video(self.item, self.file, 240, CliSettings(write_metadata=False),
                                           has_premium=False, controller=controller, available_qualities=[240])
        self.assertEqual(outcome.status, "completed")
        self.assertEqual(self.file.read_bytes(), self.segment)
        self.assertFalse(has_resume_state(self.file, state_directory=self.root))

    async def test_cli_hls_without_ffmpeg_returns_the_transport_stream_path(self):
        self.segment = (Path(__file__).parents[1] / "fixtures/ffmpeg/sample.ts").read_bytes()
        controller = DownloadController(url=self.item.url, target=self.file, state_directory=self.root)
        with (patch("src.shared.ffmpeg.has_ffmpeg", return_value=False),
              patch("src.shared.output_targets.shared_data_dir", return_value=self.root)):
            outcome = await download_video(self.item, self.file, 240, CliSettings(write_metadata=False),
                                           has_premium=False, controller=controller, available_qualities=[240])
            again = await download_video(self.item, self.file, 240, CliSettings(write_metadata=False),
                                         has_premium=False, controller=controller, available_qualities=[240])
            self.assertTrue(again.skipped)
            self.assertEqual(again.path, outcome.path)
        self.assertEqual(outcome.status, "completed")
        self.assertEqual(outcome.path, self.file.with_suffix(".ts"))
        self.assertEqual(controller.target, outcome.path)
        self.assertEqual(self.file.with_suffix(".ts").read_bytes(), self.segment)
        self.assertFalse(self.file.exists())
        self.assertFalse(has_resume_state(self.file, state_directory=self.root))

    @unittest.skipUnless(os.environ.get("PORN_FETCH_TEST_FFMPEG"), "Requires an FFmpeg executable")
    async def test_cli_remux_replaces_existing_file_only_after_success(self):
        self.core.configuration.ffmpeg_path = os.environ["PORN_FETCH_TEST_FFMPEG"]
        self.file.write_bytes(b"previous")
        settings = CliSettings(skip_existing=False, write_metadata=False)

        async def transfer():
            controller = DownloadController(url=self.item.url, target=self.file, state_directory=self.root)
            with patch("src.shared.ffmpeg.has_ffmpeg", return_value=True):
                return await download_video(self.item, self.file, 240, settings, has_premium=False,
                                            controller=controller, available_qualities=[240])

        # A nonempty segment can still be invalid MPEG-TS. The real provider
        # removes its output on FFmpeg errors, so it must only see a staged path.
        with self.assertRaises(DownloadFailed):
            await transfer()
        self.assertEqual(self.file.read_bytes(), b"previous")
        from src.cli.download_state import clear_resume_state
        clear_resume_state(self.file, state_directory=self.root, completed=True)
        self.segment = (Path(__file__).parents[1] / "fixtures/ffmpeg/sample.ts").read_bytes()
        self.assertEqual((await transfer()).status, "completed")
        self.assertIn(b"ftyp", self.file.read_bytes()[:32])
        self.assertFalse(has_resume_state(self.file, state_directory=self.root))

    async def test_real_missing_segment_and_expired_manifest_select_exact_mp4(self):
        for path, code in (("/part.ts", 404), ("/part.ts", 410), ("/video.m3u8", 412)):
            with self.subTest(path=path, code=code):
                self.statuses = {path: code}
                self.requests.clear()
                selected = Mock()
                result = await download(self.item, *self.configs(), on_raw=selected)
                self.assertIs(result, True)
                selected.assert_called_once_with()
                self.assertEqual(self.file.read_bytes(), self.body)
                self.assertEqual(self.requests.count(("GET", path, 0)), 1)
                self.assertNotIn(("GET", "/wrong-quality", 0), self.requests)
                self.assertIsNone(recovering_core.get())
                self.assertFalse(self.state.exists())
                self.assertFalse(self.segments.exists())

    async def test_incomplete_mp4_keeps_hls_recovery_files(self):
        from src.shared.media_fallback import SegmentUnavailable

        hls, raw = self.configs()
        self.item.download = AsyncMock(side_effect=SegmentUnavailable("expired"))
        self.item.media_definitions = [{"format": "mp4", "quality": 240, "videoUrl": self.origin + "/file?old"}]
        self.segments.mkdir()
        (self.segments / "part.ts").write_bytes(self.segment)
        self.state.write_text("{}")
        checkpoint = self.root / "custom-checkpoint"
        raw.resume_state_path = str(checkpoint)
        for case in ("unchanged", "empty", "unfinished"):
            self.file.write_bytes(b"old")

            async def incomplete(**kwargs):
                if case == "empty":
                    self.file.write_bytes(b"")
                elif case == "unfinished":
                    self.file.write_bytes(b"partial")
                    checkpoint.write_text("{}")
                return True

            with self.subTest(case=case), patch.object(self.core, "legacy_download", incomplete):
                with self.assertRaisesRegex(DownloadFailed, "finished file"):
                    await download(self.item, hls, raw)
                self.assertEqual(self.state.read_text(), "{}")
                self.assertEqual((self.segments / "part.ts").read_bytes(), self.segment)

    async def test_cancel_after_mp4_listing_does_not_parse_or_fetch_the_file(self):
        from src.shared.media_fallback import SegmentUnavailable

        hls, raw = self.configs()
        self.item.download = AsyncMock(side_effect=SegmentUnavailable("expired"))

        async def fetch(*args, **kwargs):
            raw.stop_event.set()
            return "invalid listing"

        with patch.object(self.core, "fetch_text", fetch), self.assertRaises(DownloadCancelled):
            await download(self.item, hls, raw)
        self.assertFalse(self.requests)

    async def test_healthy_hls_never_requests_mp4(self):
        result = await download(self.item, *self.configs())
        self.assertEqual(result.status, "completed")
        self.assertEqual(self.file.read_bytes(), b"sample segment")
        self.assertNotIn(("GET", "/list", 0), self.requests)

    async def test_empty_segment_retries_within_the_hls_request_budget(self):
        config = self.core.configuration
        config.request_attempts = 2
        config.request_retry_initial_delay = config.request_retry_jitter = 0
        self.segment = [b"", b"complete segment"]
        result = await download(self.item, *self.configs())
        self.assertEqual(result.status, "completed")
        self.assertEqual(self.file.read_bytes(), b"complete segment")
        self.assertEqual(self.requests.count(("GET", "/part.ts", 0)), 2)
        self.assertNotIn(("GET", "/list", 0), self.requests)

    async def test_long_retry_after_stops_requests_until_cooldown_expires(self):
        clock = self.enterContext(patch("src.shared.media_limits.time"))
        clock.monotonic.return_value = 10
        self.core.configuration.request_attempts = 2
        self.statuses["/list"] = 429
        with self.assertRaises(RateLimitError) as raised:
            await asyncio.wait_for(self.core.fetch_text(self.origin + "/list"), timeout=2)
        self.assertEqual(raised.exception.retry_after, 56015)
        with self.assertRaises(RateLimitError):
            await self.core.fetch_text(self.origin + "/other")
        clone = self.core.clone_for_retry(self.core.configuration)
        self.addAsyncCleanup(clone.close)
        with self.assertRaises(RateLimitError):
            await clone.fetch_text(self.origin + "/list")
        self.assertEqual(self.requests, [("GET", "/list", 0)])
        clock.monotonic.return_value += 56015
        self.statuses.clear()
        await self.core.fetch_text(self.origin + "/list")
        self.assertEqual(len(self.requests), 2)

    async def test_short_retry_after_still_honors_normal_retry(self):
        self.core.configuration.request_attempts = 2
        self.statuses["/list"] = [429, 200]
        self.retry_after = "0.01"
        await self.core.fetch_text(self.origin + "/list")
        self.assertEqual(self.requests, [("GET", "/list", 0)] * 2)

    async def test_rate_limited_segment_stops_whole_job_without_mp4(self):
        self.statuses["/part.ts"] = 429
        self.core.configuration.request_attempts = 2
        with self.assertRaises(RateLimitError):
            await asyncio.wait_for(download(self.item, *self.configs()), timeout=2)
        self.assertEqual(self.requests.count(("GET", "/part.ts", 0)), 1)
        self.assertNotIn(("GET", "/list", 0), self.requests)

    async def test_rate_limited_file_does_not_retry_stream(self):
        self.statuses["/file?old"] = 429
        with self.assertRaises(RateLimitError):
            await asyncio.wait_for(self.core.legacy_download(self.origin + "/file?old", self.configs()[1]), timeout=2)
        self.assertEqual(self.requests, [("HEAD", "/file?old", 0)])

    async def test_rate_limited_range_does_not_retry_or_mark_complete(self):
        self.statuses[("GET", "/file?old")] = 429
        raw = self.configs()[1]
        raw.max_retries = 3
        with self.assertRaises(RateLimitError):
            await asyncio.wait_for(self.core.legacy_download(self.origin + "/file?old", raw), timeout=2)
        self.assertEqual(self.requests, [("HEAD", "/file?old", 0), ("GET", "/file?old", 0)])
        state = json.loads(Path(f"{self.file}.raw-state.json").read_text())
        self.assertEqual(sum(state["progress"]), 0)

    async def test_cancellation_and_account_media_make_no_requests(self):
        hls, raw = self.configs()
        hls.stop_event.set()
        with self.assertRaises(DownloadCancelled):
            await download(self.item, hls, raw)
        self.item.is_private = True
        with self.assertRaises(RestrictedMediaError):
            await download(self.item, *self.configs())
        self.item.is_private = False
        self.core.account_only = True
        with self.assertRaises(RestrictedMediaError):
            await download(self.item, *self.configs())
        self.assertFalse(self.requests)

    async def test_cancel_during_source_lookup_stops_before_file_request(self):
        self.statuses["/part.ts"] = 410
        hls, raw = self.configs()
        def loaded(*fields):
            if "media_definitions" in fields:
                raw.stop_event.set()

        self.item.load_fields.side_effect = loaded
        with self.assertRaises(DownloadCancelled):
            await download(self.item, hls, raw)
        self.assertIn(("GET", "/part.ts", 0), self.requests)
        self.assertNotIn(("GET", "/list", 0), self.requests)
        self.assertFalse(self.file.exists())

    async def test_concurrent_download_on_same_core_keeps_native_segment_handling(self):
        self.statuses["/part.ts"] = 410
        started = asyncio.Event()
        release = asyncio.Event()

        async def hold(config):
            started.set()
            await release.wait()
            await self.core.download_segment(self.origin + "/part.ts", 1, config.stop_event)

        self.item.download = hold
        task = asyncio.create_task(download(self.item, *self.configs()))
        try:
            await asyncio.wait_for(started.wait(), 2)
            url = self.origin + "/part.ts"
            self.assertEqual(await self.core.download_segment(url, 1), (url, b"", False))
        finally:
            release.set()
            await task
        self.assertEqual(self.file.read_bytes(), self.body)

    async def test_unrelated_errors_do_not_select_an_alternate(self):
        self.retry_after = "0"
        for status in (401, 403, 429, 451, 500):
            with self.subTest(status=status):
                self.statuses["/part.ts"] = status
                self.requests.clear()
                result = await download(self.item, *self.configs())
                self.assertEqual(result.status, "failed")
                self.assertEqual(result.missing, [0])
                self.assertEqual(self.requests.count(("GET", "/part.ts", 0)), 1)
                self.assertNotIn(("GET", "/list", 0), self.requests)
                self.assertFalse(self.file.exists())
                self.assertIsNone(recovering_core.get())

    async def test_missing_image_during_download_does_not_select_an_alternate(self):
        async def fetch_cover(config):
            await self.core.fetch_bytes(self.origin + "/cover.jpg")

        self.item.download = fetch_cover
        with self.assertRaises(HTTPStatusError) as error:
            await download(self.item, *self.configs())
        self.assertEqual(error.exception.status_code, 404)
        self.assertEqual(self.requests, [("GET", "/cover.jpg", 0)])

    async def test_no_quality_upgrade_or_cross_origin_metadata(self):
        self.statuses["/part.ts"] = 410
        self.item.media_definitions = [
            {"format": "mp4", "remote": True, "videoUrl": "https://other.invalid/list"},
            {"format": "mp4", "quality": 1080, "videoUrl": self.origin + "/wrong-quality"},
        ]
        with self.assertRaises(DownloadFailed):
            await download(self.item, *self.configs())
        self.assertNotIn(("GET", "/wrong-quality", 0), self.requests)

    async def pause_raw(self):
        def pause(position, total):
            if 0 < position < total:
                config.stop_event.set()
        _, config = self.configs(callback=pause)
        with self.assertRaises(DownloadCancelled):
            await self.core.legacy_download(self.origin + "/file?old", config)
        state = Path(f"{self.file}.raw-state.json").read_text()
        self.assertNotIn("?old", state)
        offset = sum(json.loads(state)["progress"])
        self.assertGreater(offset, 0)
        self.requests.clear()
        self.if_ranges.clear()
        return offset

    async def test_same_download_resumes_after_signed_url_rotation(self):
        retained = await self.pause_raw()
        _, config = self.configs()
        await self.core.legacy_download(self.origin + "/file?new", config)
        self.assertEqual(self.requests[1], ("GET", "/file?old", retained))
        self.assertEqual(self.if_ranges[0], self.etag)
        self.assertEqual(self.file.read_bytes(), self.body)

    async def test_last_modified_without_etag_can_resume(self):
        self.etag = None
        self.modified = "Tue, 15 Dec 2026 08:00:00 GMT"
        retained = await self.pause_raw()
        await self.core.legacy_download(self.origin + "/file?new", self.configs()[1])
        self.assertEqual(self.requests[1], ("GET", "/file?old", retained))
        self.assertEqual(self.if_ranges[0], self.modified)
        self.assertEqual(self.file.read_bytes(), self.body)

    async def test_changed_validator_restarts_without_mixing_bytes(self):
        await self.pause_raw()
        self.etag = '"replacement"'
        self.body = self.body[::-1]
        await self.core.legacy_download(self.origin + "/file?new", self.configs()[1])
        self.assertEqual(self.requests[1][2], 0)
        self.assertEqual(self.file.read_bytes(), self.body)

    async def test_no_validator_means_a_rotated_link_must_restart(self):
        self.etag = None
        await self.pause_raw()
        self.body = self.body[::-1]
        await self.core.legacy_download(self.origin + "/file?new", self.configs()[1])
        self.assertEqual(self.requests[0], ("HEAD", "/file?new", 0))
        self.assertEqual(self.requests[1], ("GET", "/file?new", 0))
        self.assertEqual(self.file.read_bytes(), self.body)

    async def test_expired_paused_url_can_restart_with_fresh_source(self):
        await self.pause_raw()
        self.statuses["/file?old"] = 410
        self.body = self.body[::-1]
        await self.core.legacy_download(self.origin + "/file?new", self.configs()[1])
        self.assertEqual(self.requests[:3], [
            ("HEAD", "/file?old", 0), ("HEAD", "/file?new", 0), ("GET", "/file?new", 0),
        ])
        self.assertEqual(self.file.read_bytes(), self.body)

    async def test_access_denial_does_not_retry_new_url(self):
        await self.pause_raw()
        self.statuses["/file?old"] = 403
        with self.assertRaises(DownloadFailed):
            await self.core.legacy_download(self.origin + "/file?new", self.configs()[1])
        self.assertEqual(self.requests, [("HEAD", "/file?old", 0)])

    async def test_reset_identity_forgets_prior_urls(self):
        await self.pause_raw()
        self.core.reset_identity()
        await self.core.legacy_download(self.origin + "/file?new", self.configs()[1])
        self.assertEqual(self.requests[0], ("HEAD", "/file?new", 0))
        self.assertEqual(self.requests[1], ("GET", "/file?new", 0))

    async def test_changed_privacy_scope_does_not_replay_a_paused_url(self):
        await self.pause_raw()
        await self.core.legacy_download(self.origin + "/file?new", self.configs(scope="other")[1])
        self.assertEqual(self.requests[0], ("HEAD", "/file?new", 0))
        self.assertEqual(self.requests[1], ("GET", "/file?new", 0))
