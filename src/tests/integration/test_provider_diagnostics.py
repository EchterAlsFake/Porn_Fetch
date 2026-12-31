"""Offline regression checks for the live GUI provider runner."""
from __future__ import annotations

import asyncio
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

os.environ.setdefault("PORN_FETCH_TEST_ENV", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from base_api import BaseCore

from src.backend import clients, preparation
from src.backend import provider_diagnostics as diagnostics
from src.backend.diagnostic_rows import check_qualities
from src.backend.profile_diagnostics import ProfileFeedUnavailable
from src.cli.selftest.cases import SINGLE_VIDEO_TESTS
from src.shared.errors import AppNotFoundError
from src.shared.media import VideoObject
from src.shared.provider_routing import route_url
from src.shared.provider_test_cases import GUI_VIDEO_OVERRIDES
from src.tests.support.backend import make_test_backend


class ProviderDiagnosticsTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.backend = make_test_backend()
        self.model = self.backend.downloads
        self.report = Path(self.enterContext(tempfile.TemporaryDirectory())) / "result.json"
        self.output = self.enterContext(redirect_stdout(StringIO()))
        self.case, = diagnostics.select_cases(provider="xvideos", videos_only=True)
        self.source = SimpleNamespace(url=self.case.url, title="Example", author_name="Creator", length="4 min")
        self.video = VideoObject(self.case.url, "Private title", "Creator", 4, [], "", "1", None, [480, 720], "pending")
        self.lookup = self.enterContext(patch.object(clients, "get_video", return_value=self.source))
        self.enterContext(patch.object(clients, "load_video_attributes", return_value=self.video))

    async def check_video(self, timeout=None):
        return await diagnostics._run_case(self.backend, self.model, self.case, timeout)

    def test_shared_fixtures_keep_desktop_overrides_and_profile_modes(self):
        videos = diagnostics.select_cases(videos_only=True)
        cli = {route_url(url).provider: url for _, url in SINGLE_VIDEO_TESTS}
        self.assertEqual(len(videos), len(cli))
        self.assertEqual({case.provider for case in videos}, set(cli))
        self.assertEqual({case.provider for case in videos if cli[case.provider] != case.url}, set(GUI_VIDEO_OVERRIDES))
        for case in videos:
            self.assertEqual(route_url(case.url).provider, case.provider)
        self.assertEqual(len(diagnostics.select_cases(provider="Porn.com", videos_only=True)), 1)
        profiles = diagnostics.select_cases(profiles_only=True)
        variants = diagnostics.select_cases(profiles_only=True, include_profile_variants=True)
        self.assertGreater(len(variants), len(profiles))
        self.assertTrue(all(case.profile for case in profiles))
        self.assertEqual(len(diagnostics.select_cases()), len(videos) + len(profiles))

    async def test_video_only_report_and_cleanup_preserve_prior_rows_and_settings(self):
        existing = VideoObject(self.case.url, "Existing", "Creator", 4, [], "", "2", None, [720], "pending",
                               identifier="existing")
        self.backend.download_manager.add_video(existing)
        settings = preparation.app_settings
        attempts = clients.config.request_attempts
        directories = []

        async def lookup(*args, **kwargs):
            directories.append(Path(preparation.app_settings.output_path))
            self.assertFalse(clients.app_settings.enable_logging)
            self.assertEqual(clients.config.request_attempts, 1)
            self.assertEqual(clients.app_settings.service_transport, settings.service_transport)
            return self.source

        self.lookup.side_effect = lookup
        with patch.object(diagnostics, "load_profile_cases", side_effect=AssertionError):
            code = await diagnostics.run_smoke_tests(self.backend, self.model, videos_only=True,
                                                     provider="XVideos", report=self.report)
        self.assertEqual(code, 0, self.output.getvalue())
        self.assertIs(preparation.app_settings, settings)
        self.assertEqual(clients.config.request_attempts, attempts)
        self.assertFalse(directories[0].exists())
        self.assertEqual(self.model.job_ids(), ["existing"])
        self.assertIs(self.backend.download_manager.get_video("existing"), existing)
        data = json.loads(self.report.read_text())
        self.assertEqual(data["passed"], 1)
        self.assertGreaterEqual(data["results"][0]["elapsed_seconds"], 0)
        for private in (self.video.title, self.video.author, self.case.url):
            self.assertNotIn(private, self.report.read_text() + self.output.getvalue())

    async def test_empty_and_placeholder_titles_cannot_pass_via_numbered_title_role(self):
        for title in ("", " ", "Unknown", "Untitled"):
            self.video.title = title
            result = await self.check_video()
            self.assertEqual(result.status, "FAIL")
            self.assertIn("title", result.detail)
            self.assertEqual(self.model.rowCount(), 0)

    async def test_bad_job_or_displayed_metadata_fails(self):
        original = self.model.data
        for role, value in ((self.model.JobIdRole, None), (self.model.TitleRole, "1) Wrong"),
                            (self.model.AuthorRole, "Wrong"), (self.model.SelectedQualityRole, ""),
                            (self.model.AvailableQualitiesRole, ["480"])):
            with patch.object(self.model, "data", side_effect=lambda i, r: value if r == role else original(i, r)):
                result = await self.check_video()
            self.assertEqual(result.status, "FAIL", role)
            self.assertEqual(self.model.rowCount(), 0)

    async def test_free_limit_and_new_resolutions(self):
        self.video.qualities = [1080]
        result = await self.check_video()
        self.assertEqual(result.status, "PASS")
        self.assertIn("free limit", result.detail)
        self.backend = make_test_backend(premium=True)
        self.model = self.backend.downloads
        self.assertIn("selected 1080", (await self.check_video()).detail)
        self.video.qualities = [432, 864]
        self.assertEqual((await self.check_video()).status, "PASS")

    async def test_invalid_qualities_and_direct_mp4_exception(self):
        for qualities in ([], [0], [True], ["best"], ["720p60"], [480, 480], [720, 480]):
            self.video.qualities = qualities
            self.assertEqual((await self.check_video()).status, "FAIL", qualities)
        self.video.qualities = []
        source = Mock(spec=clients.yp_Video)
        source.is_hls = False
        self.video.source_video = source
        self.assertIn("MP4", check_qualities(self.video, [], "", False))
        source.is_hls = True
        with self.assertRaises(AssertionError):
            check_qualities(self.video, [], "", False)

    async def test_coalesced_quiet_errors_are_reported_without_urls(self):
        def fail(**kwargs):
            self.backend.notifications.publish("Lookup blocked https://example.com/private", severity="error",
                                               key="lookup-failed", quiet=True)

        self.backend._process_single_url = AsyncMock(side_effect=fail)
        for _ in range(2):
            result = await self.check_video()
            self.assertEqual(result.status, "FAIL")
            self.assertIn("Lookup blocked", result.detail)
            self.assertNotIn("example.com", result.detail)
        self.backend._process_single_url = AsyncMock()
        self.assertNotIn("Lookup blocked", (await self.check_video()).detail)

    async def test_real_preparation_failure_reports_reason_and_disables_submission(self):
        self.lookup.side_effect = AppNotFoundError()
        with patch("src.backend.video_processor.report_exception", return_value="example") as report:
            result = await self.check_video()
        self.assertIn("could not be found", result.detail)
        self.assertFalse(report.await_args_list[0].kwargs["enabled"])
        self.assertFalse(self.model.job_ids())

    async def test_blocked_media_attempt_fails_even_if_provider_catches_it(self):
        async def download(**kwargs):
            with self.assertRaises(AssertionError):
                await BaseCore.__new__(BaseCore).fetch_bytes("https://example.com/media")

        self.backend._process_single_url = download
        before = BaseCore.fetch_bytes
        result = await self.check_video()
        self.assertIn("Blocked media download attempts", result.detail)
        self.assertIs(BaseCore.fetch_bytes, before)

    async def test_timeout_and_cancellation_clean_up_the_placeholder(self):
        started = asyncio.Event()

        async def hang(*args, **kwargs):
            started.set()
            await asyncio.Event().wait()

        self.lookup.side_effect = hang
        result = await self.check_video(timeout=.05)
        self.assertIn("Timed out", result.detail)
        self.assertEqual(self.model.rowCount(), 0)
        started.clear()
        task = asyncio.create_task(self.check_video())
        await asyncio.wait_for(started.wait(), 2)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertFalse(self.backend._preparation.tasks)
        self.assertEqual(self.model.rowCount(), 0)

    async def test_failures_and_restricted_feeds_are_counted_separately(self):
        profile = diagnostics.select_cases(profiles_only=True)[0]
        with (patch.object(diagnostics, "select_cases", return_value=[profile, profile]),
              patch.object(diagnostics, "test_profile_url",
                           side_effect=[ProfileFeedUnavailable("Restricted", {}), ValueError("Invalid metadata")]) as check):
            code = await diagnostics.run_smoke_tests(self.backend, self.model, report=self.report, timeout=7)
        data = json.loads(self.report.read_text())
        self.assertEqual(code, 1)
        self.assertEqual((data["total"], data["failed"], data["skipped"]), (2, 1, 1))
        self.assertEqual(check.await_args_list[0].kwargs["timeout"], 7)
        self.lookup.assert_not_awaited()

    async def test_unknown_provider_never_runs_everything(self):
        code = await diagnostics.run_smoke_tests(self.backend, self.model, provider="unlisted")
        self.assertEqual(code, 2)
        self.lookup.assert_not_awaited()

    async def test_interruption_preserves_last_completed_result(self):
        first = diagnostics.Result("fixture", "example", "PASS", .5, "ok")
        with (patch.object(diagnostics, "select_cases", return_value=[self.case, self.case]),
              patch.object(diagnostics, "_run_case", side_effect=[first, asyncio.CancelledError()]),
              self.assertRaises(asyncio.CancelledError)):
            await diagnostics.run_smoke_tests(self.backend, self.model, report=self.report)
        data = json.loads(self.report.read_text())
        self.assertEqual((data["total"], data["planned"], data["passed"]), (1, 2, 1))
        self.assertFalse(data["complete"])
        self.assertEqual(data["results"][0]["name"], first.name)

    async def test_failed_report_replace_preserves_previous_file(self):
        self.report.write_text('{"previous": true}')
        with patch("src.shared.file_io.os.replace", side_effect=OSError("cannot replace")):
            code = await diagnostics.run_smoke_tests(self.backend, self.model, videos_only=True,
                                                     provider="xvideos", report=self.report)
        self.assertEqual(code, 1)
        self.assertIn("Could not write JSON report", self.output.getvalue())
        self.assertEqual(json.loads(self.report.read_text()), {"previous": True})
        self.assertEqual(list(self.report.parent.iterdir()), [self.report])
