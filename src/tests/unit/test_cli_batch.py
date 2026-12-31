"""Offline batch regression tests using real paths and synthetic provider results."""
import asyncio
import io
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from base_api import ErrorMode

from src.cli import batch
from src.cli.downloads import DownloadOutcome, PausedStore
from src.cli.model_store import ModelStore
from src.cli.providers import ClientPool, route_url
from src.cli.settings import CliSettings
from src.shared.media import select_allowed_quality
from src.shared.version import __version__

PROFILE = "https://www.xvideos.com/pornstars/test"
VIDEO = "https://www.xvideos.com/video.abc/test"
GALLERY = "https://www.xfreehd.com/album/123/example"
PRIVATE = "private-marker"


def source(index):
    return SimpleNamespace(url=f"https://www.xvideos.com/video.abc{index}/test", title="Clip", author_name="Example",
                           video_qualities=[360, 720, 1080], tags=[], loader_methods={})


class ArgumentsTests(unittest.TestCase):
    def test_version_uses_shared_build_without_dispatch(self):
        for flag in ("--version", "-v"):
            output = io.StringIO()
            with self.subTest(flag=flag), patch.object(batch, "_dispatch") as dispatch, redirect_stdout(output):
                with self.assertRaises(SystemExit) as caught:
                    batch.main([flag])
                self.assertEqual(caught.exception.code, 0)
                self.assertEqual(output.getvalue().strip(), f"Porn Fetch {__version__}")
                dispatch.assert_not_called()

    def test_incompatible_actions_fail_before_dispatch(self):
        for args in (
            ["--dry-run", "--export-metadata-for", "file", "--retry-jellyfin", "file"],
            ["--export-metadata-for", "file", "--update-models"],
            ["--no-metadata-genres"], ["--test-downloads"], ["--filter", "offline"],
            ["--interactive", "--url", VIDEO], ["--info", "--stats"], ["--stats", "--url", VIDEO],
            ["--batch"], ["--quality", "720p"], ["--ignore-errors"], ["--check"],
            ["self-update", "--resume"], ["--test-mode", "--add-model-to-database", PROFILE],
            ["--source-url", VIDEO], ["--auto_process"],
        ):
            with self.subTest(args=args), patch.object(batch, "_dispatch") as dispatch, redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as caught:
                    batch.main(args)
                self.assertEqual(caught.exception.code, 2)
                dispatch.assert_not_called()

    def test_legacy_bulk_aliases_and_explicit_negative_modifiers(self):
        with patch.object(batch, "run_batch", AsyncMock(return_value=0)) as run:
            self.assertEqual(batch.main(["--batch", "--profile", PROFILE, "--auto_process", "--ignore_errors",
                                         "--no-metadata-genres"]), 0)
            args = run.await_args_list[0].args[0]
            self.assertTrue(args.ignore_errors)
            self.assertEqual(args.model, [PROFILE])
            self.assertFalse(args.metadata_genres)

    def test_numeric_quality_aliases_preserve_provider_format_and_limits(self):
        self.assertEqual(select_allowed_quality(" 360P ", [360, 480, 720], False), "360")
        self.assertEqual(select_allowed_quality("720p", [360, 720, 1080], True), "720")
        self.assertEqual(select_allowed_quality(360, ["360p", "720p"], True), "360p")
        self.assertEqual(select_allowed_quality("1080p", [360, 720, 1080], False), "720")
        self.assertEqual(select_allowed_quality("worst", [720, 360, 1080], True), "360")
        self.assertEqual(select_allowed_quality("half", [720, 360, 1080], True), "720")


class BatchTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch("src.cli.download_state.data_dir", return_value=self.root))
        self.output = self.enterContext(redirect_stdout(io.StringIO()))
        self.errors = self.enterContext(redirect_stderr(io.StringIO()))
        self.settings = CliSettings(output_path=str(self.root), path_template="$index", parallel_downloads=1,
                                    processing_delay=0, error_reporting_decided=True)
        self.store = Mock()
        self.store.load.return_value = self.settings
        self.store.edit.side_effect = lambda settings, **values: settings.overridden(**values)
        self.models = ModelStore(self.root / "models.json", legacy_paths=[self.root / "unused"])
        self.paused = PausedStore()
        self.pool = ClientPool(SimpleNamespace())
        self.resolve = self.enterContext(patch.object(self.pool, "resolve", new_callable=AsyncMock))
        self.resolve.return_value = (route_url(VIDEO), source(0))
        self.close_pool = self.enterContext(patch.object(self.pool, "close", new_callable=AsyncMock))
        self.status = SimpleNamespace(allowed=True, server_rejected=False)
        self.license = SimpleNamespace(check=AsyncMock(return_value=self.status), close=AsyncMock())
        self.enterContext(patch.object(batch, "SettingsStore", return_value=self.store))
        self.enterContext(patch.object(batch, "ModelStore", return_value=self.models))
        self.enterContext(patch.object(batch, "ClientPool", return_value=self.pool))
        self.licensing = self.enterContext(patch.object(batch, "create_license_service", return_value=self.license))
        self.tracker = self.enterContext(patch.object(batch, "close_cli_tracker", new_callable=AsyncMock))
        self.enterContext(patch.object(batch, "configure_tor_transport"))
        self.download = self.enterContext(patch("src.cli.batch_downloads.download_video", new_callable=AsyncMock))
        self.download.return_value = DownloadOutcome("completed", self.root / "clip.mp4")
        self.read = []
        self.closed = []

    async def invoke(self, *args):
        return await batch.run_batch(batch.build_parser().parse_args(args))

    def listing(self, entries):
        async def videos(*, pages, iterator_config):
            self.assertEqual(pages, 5)
            self.assertEqual(iterator_config.item_error_mode, ErrorMode.YIELD)
            self.assertEqual(iterator_config.page_error_mode, ErrorMode.YIELD)
            try:
                for i, item in enumerate(entries, 1):
                    self.read.append(i)
                    if isinstance(item, Exception):
                        raise item
                    yield item
            finally:
                self.closed.append(True)

        return route_url(PROFILE), SimpleNamespace(get_videos=videos)

    async def test_source_positions_and_guest_limit_include_failed_rows(self):
        self.status.allowed = False
        bad = SimpleNamespace(succeeded=False, error=ValueError(PRIVATE))
        self.resolve.return_value = self.listing([source(1), bad, source(3), source(4), source(5), source(6)])
        origin = PROFILE + "?token=" + PRIVATE
        self.assertEqual(await self.invoke("--model", origin, "--quality", "360p", "--ignore-errors"), 1)
        self.assertEqual(self.read, [1, 2, 3, 4, 5])
        self.assertEqual(self.closed, [True])
        self.assertEqual([call.args[1].name for call in self.download.await_args_list],
                         ["01.mp4", "03.mp4", "04.mp4", "05.mp4"])
        for call in self.download.await_args_list:
            self.assertEqual(call.args[2], "360")
            self.assertEqual(call.kwargs["metadata"].origin_iterator_url, origin)
        self.assertNotIn(PRIVATE, self.errors.getvalue() + self.output.getvalue())

    async def test_bad_preparation_keeps_later_items_and_respects_result_limit(self):
        self.settings.result_limit = 3
        broken = source(2)
        broken.video_qualities = Mock(side_effect=RuntimeError(PRIVATE))
        self.resolve.return_value = self.listing([source(1), broken, source(3), source(4)])
        self.assertEqual(await self.invoke("--model", PROFILE, "--ignore-errors"), 1)
        self.assertEqual(self.read, [1, 2, 3])
        self.assertEqual([call.args[1].name for call in self.download.await_args_list], ["01.mp4", "03.mp4"])
        self.assertNotIn(PRIVATE, self.errors.getvalue())

    async def test_failed_stream_and_provider_block_allow_next_collection(self):
        limited = RuntimeError(PRIVATE)
        setattr(limited, "status_code", 429)
        self.resolve.side_effect = [
            self.listing([source(1), RuntimeError(PRIVATE)]),
            self.listing([SimpleNamespace(succeeded=False, error=limited), source(2)]),
            self.listing([source(3)]),
        ]
        self.assertEqual(await self.invoke("--model", PROFILE, "--model", PROFILE, "--playlist", PROFILE,
                                           "--ignore-errors"), 1)
        self.assertEqual(self.read, [1, 2, 1, 1])
        self.assertEqual(self.closed, [True] * 3)
        self.assertEqual(self.download.await_count, 2)
        self.assertIn("limited", self.errors.getvalue())
        self.assertNotIn(PRIVATE, self.errors.getvalue())

    async def test_serial_failure_stops_direct_and_later_collections(self):
        self.download.side_effect = RuntimeError(PRIVATE)
        self.assertEqual(await self.invoke("--url", VIDEO + PRIVATE, "--url", VIDEO, "--model", PROFILE), 1)
        self.resolve.assert_awaited_once()
        self.assertNotIn(PRIVATE, self.errors.getvalue() + self.output.getvalue())

    async def test_bounded_parallel_dispatch_drains_started_transfers_on_failure(self):
        self.settings.parallel_downloads = 2
        self.resolve.return_value = self.listing([source(i) for i in range(10)])
        second = asyncio.Event()
        finished = []

        async def transfer(video, path, *args, **kwargs):
            if path.name == "01.mp4":
                await second.wait()
                return DownloadOutcome("failed", path)
            second.set()
            await asyncio.sleep(0.01)
            finished.append(path.name)
            return DownloadOutcome("completed", path)

        self.download.side_effect = transfer
        result = await asyncio.wait_for(self.invoke("--model", PROFILE, "--playlist", PROFILE), timeout=2)
        self.assertEqual(result, 1)
        self.assertEqual(self.read, [1, 2])
        self.assertEqual(self.closed, [True])
        self.assertEqual(finished, ["02.mp4"])

    async def test_direct_and_collection_targets_cannot_collide(self):
        self.settings.path_template = "$title"
        self.settings.parallel_downloads = 3
        (self.root / "Clip (2).mp4").touch()
        self.resolve.side_effect = [(route_url(VIDEO), source(0)), self.listing([source(1), source(2)])]
        self.assertEqual(await self.invoke("--url", VIDEO, "--model", PROFILE), 0)
        self.assertEqual({call.args[1].name for call in self.download.await_args_list},
                         {"Clip.mp4", "Clip (3).mp4", "Clip (4).mp4"})

    async def test_tracked_collection_pause_retains_public_origin_for_both_resume_paths(self):
        from rich.console import Console

        from src.cli.flows.resume import handle_resume_paused

        self.settings.track_videos = True
        self.resolve.return_value = self.listing([source(0)])
        self.download.side_effect = asyncio.CancelledError
        with self.assertRaises(asyncio.CancelledError):
            await self.invoke("--model", PROFILE + "?token=" + PRIVATE)
        job, = self.paused.load()
        self.assertEqual(job["origin_url"], PROFILE)
        self.assertNotIn(PRIVATE, self.paused.path.read_text())

        self.download.side_effect = None
        self.resolve.return_value = route_url(VIDEO), source(0)
        with patch("src.cli.batch_downloads.record_cli_download") as record:
            self.assertEqual(await self.invoke("--resume"), 0)
            self.assertEqual(record.await_args_list[0].kwargs["video"].origin_iterator_url, PROFILE)

        ctx = Mock(console=Console(file=io.StringIO()), settings=self.settings, pool=self.pool,
                   check_license=AsyncMock(return_value=self.status))
        with patch("src.cli.prompts.select") as prompt, patch("src.cli.flows.resume.download_video", self.download), \
                patch("src.cli.flows.resume.record_cli_download") as record:
            prompt.return_value.ask_async = AsyncMock(return_value="resume_all")
            await handle_resume_paused(ctx)
            self.assertEqual(record.await_args_list[0].kwargs["origin_url"], PROFILE)

    async def test_resume_preserves_saved_target_when_provider_canonicalizes_the_url(self):
        self.settings.metadata_export = "jellyfin"
        self.settings.metadata_layout = "scene-folder"
        target = self.root / "original.mp4"
        saved = "https://xvideos.com/video.abc0/old-title"
        self.paused.add(saved, target, "Original", "720")
        self.resolve.return_value = (route_url(saved), source(0))
        self.assertEqual(await self.invoke("--resume"), 0)
        call, = self.download.await_args_list
        self.assertEqual(call.args[1], target)
        self.assertTrue(call.kwargs["destination_ready"])

    async def test_gallery_resume_uses_exact_directory_even_when_title_changed(self):
        target = self.root / "Original"
        target.mkdir()
        (target / "0001.jpg").write_bytes(b"\xff\xd8\xffexisting")
        url = GALLERY + "?token=" + PRIVATE
        self.paused.add(url, target, "Original", "best", "gallery")
        fetch = AsyncMock(return_value=b"\xff\xd8\xffnew")
        album = SimpleNamespace(title="Renamed", url=url, core=SimpleNamespace(fetch_bytes=fetch),
                                get_all_images=AsyncMock(return_value=["https://example.test/a.jpg",
                                                                       "https://example.test/b.jpg"]))
        self.resolve.return_value = (route_url(url), album)
        self.assertEqual(await self.invoke("--resume"), 0)
        fetch.assert_awaited_once_with("https://example.test/b.jpg")
        self.assertEqual((target / "0001.jpg").read_bytes(), b"\xff\xd8\xffexisting")
        self.assertEqual((target / "0002.jpg").read_bytes(), b"\xff\xd8\xffnew")
        self.assertEqual(self.paused.load(), [])
        self.assertNotIn(PRIVATE, self.output.getvalue())

    async def test_invalid_entries_are_preserved_while_valid_jobs_resume(self):
        self.paused.path.write_text('[null, {"url":"missing-target"}, {"target":42}]')
        before = self.paused.load()
        target = self.root / "Original"
        self.paused.add(GALLERY, target, "Original", "best", "gallery")
        album = SimpleNamespace(title="Album", url=GALLERY, core=SimpleNamespace(fetch_bytes=AsyncMock(return_value=b"\xff\xd8\xffx")),
                                get_all_images=AsyncMock(return_value=["https://example.test/a.jpg"]))
        self.resolve.return_value = (route_url(GALLERY), album)
        self.assertEqual(await self.invoke("--resume", "--ignore-errors"), 1)
        self.assertEqual(self.paused.load(), before)
        self.resolve.assert_awaited_once()

    async def test_cancelling_resume_pauses_current_job_without_starting_another(self):
        started = asyncio.Event()

        async def wait(*args, **kwargs):
            started.set()
            await asyncio.Event().wait()

        self.download.side_effect = wait
        for index in range(2):
            self.paused.add(source(index).url, self.root / f"{index}.mp4", "Clip", "720p")
        task = asyncio.create_task(self.invoke("--resume", "--ignore-errors"))
        try:
            await asyncio.wait_for(started.wait(), timeout=2)
        finally:
            task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await asyncio.wait_for(task, timeout=2)
        self.resolve.assert_awaited_once()
        self.assertTrue(self.download.await_args_list[0].kwargs["controller"].is_paused)
        self.assertEqual(self.download.await_args_list[0].args[2], "720")
        self.assertEqual(len(self.paused.load()), 2)
        self.close_pool.assert_awaited_once()
        self.tracker.assert_awaited_once()

    async def test_pending_keeps_failures_and_unstarted_urls(self):
        urls = [source(i).url for i in range(3)]
        self.models.add(PROFILE)
        self.models.update_pending(PROFILE, urls)
        self.resolve.side_effect = [(route_url(VIDEO), source(i)) for i in range(3)]
        self.download.side_effect = [DownloadOutcome("completed", self.root / "01.mp4"), RuntimeError(PRIVATE)]
        self.assertEqual(await self.invoke("--update-models", "--url", VIDEO), 1)
        self.assertEqual(self.models.models()[0][1], {"downloaded": urls[:1], "pending": urls[1:]})
        self.assertEqual(self.resolve.await_count, 2)

    async def test_scans_use_listing_fields_and_stop_before_unrequested_items(self):
        self.settings.result_limit = 2
        self.models.add(PROFILE)
        self.resolve.return_value = self.listing([SimpleNamespace(url=VIDEO), source(2), source(3)])
        self.assertEqual(await self.invoke("--update-pending-urls"), 0)
        self.assertEqual(self.models.models()[0][1]["pending"], [VIDEO, source(2).url])
        self.assertEqual(self.read, [1, 2])
        self.download.assert_not_awaited()

    async def test_independent_cleanup_on_teardown_or_setup_failure(self):
        self.license.close.side_effect = RuntimeError(PRIVATE)
        self.assertEqual(await self.invoke("--url", VIDEO), 1)
        self.licensing.side_effect = RuntimeError(PRIVATE)
        self.assertEqual(await self.invoke("--url", VIDEO), 1)
        self.assertEqual(self.close_pool.await_count, 2)
        self.assertEqual(self.tracker.await_count, 2)
        self.assertNotIn(PRIVATE, self.errors.getvalue())

    async def test_local_actions_and_installer_statistics_do_not_check_entitlement(self):
        self.assertEqual(await self.invoke("--add-model-to-database", PROFILE, "--no-error-reporting"), 0)
        self.assertEqual(self.models.models()[0][0], PROFILE)
        with (patch("src.database.installer.install_pocketbase", return_value=("installed", "test")) as install,
              patch("src.database.installer.verify_pocketbase_binary", return_value="verified"),
              patch.object(batch, "run_stats", AsyncMock(return_value=0)) as stats):
            self.assertEqual(await self.invoke("--stats", "--install-pocketbase", "--pocketbase-data", "custom"), 0)
            install.assert_called_once()
            self.assertEqual(stats.await_args_list[0].args[0].pocketbase_binary, "installed")
            self.assertEqual(stats.await_args_list[0].args[0].pocketbase_data_path, "custom")
        self.licensing.assert_not_called()

    async def test_yielded_page_error_preserves_prior_scan_and_stops_that_source(self):
        self.models.add(PROFILE)
        page = SimpleNamespace(succeeded=False, stage="page", error=ConnectionError(PRIVATE))
        self.resolve.side_effect = [self.listing([source(1), page, source(3)]), self.listing([source(4)])]
        result = await self.invoke("--update-pending-urls", "--model", PROFILE, "--ignore-errors")
        self.assertEqual(result, 1)
        self.assertEqual(self.read, [1, 2, 1])
        self.assertEqual(self.models.models()[0][1]["pending"], [source(1).url])
        self.assertEqual(self.download.await_count, 1)
        self.assertNotIn(PRIVATE, self.errors.getvalue())

    async def test_cancellation_of_tracked_queue_preserves_success_even_if_pause_and_close_fail(self):
        urls = [source(i).url for i in range(3)]
        self.models.add(PROFILE)
        self.models.update_pending(PROFILE, urls)
        self.resolve.side_effect = [(route_url(VIDEO), source(i)) for i in range(3)]
        self.license.close.side_effect = RuntimeError(PRIVATE)
        started = asyncio.Event()

        async def transfer(video, path, *args, **kwargs):
            if path.name == "01.mp4":
                return DownloadOutcome("completed", path)
            started.set()
            await asyncio.Event().wait()

        self.download.side_effect = transfer
        with patch.object(PausedStore, "add", side_effect=OSError(PRIVATE)):
            task = asyncio.create_task(self.invoke("--update-models", "--ignore-errors"))
            try:
                await asyncio.wait_for(started.wait(), timeout=2)
            finally:
                task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(task, timeout=2)
        self.assertEqual(self.resolve.await_count, 2)
        self.assertEqual(self.models.models()[0][1], {"downloaded": urls[:1], "pending": urls[1:]})
        self.assertNotIn(PRIVATE, self.errors.getvalue())
        self.tracker.assert_awaited_once()

    async def test_direct_urls_have_one_based_indices_before_naming(self):
        self.resolve.side_effect = [(route_url(VIDEO), source(i)) for i in range(3)]
        self.assertEqual(await self.invoke("--url", VIDEO, "--url", VIDEO + "1", "--url", VIDEO + "2"), 0)
        self.assertEqual([call.args[1].name for call in self.download.await_args_list],
                         ["01.mp4", "02.mp4", "03.mp4"])

    async def test_wizard_resumes_the_saved_gallery_directory(self):
        from rich.console import Console

        from src.cli.flows.resume import handle_resume_paused

        target = self.root / "Old title"
        self.paused.add(GALLERY, target, "Old title", "best", "gallery")
        album = SimpleNamespace(title="Changed title", url=GALLERY,
                                core=SimpleNamespace(fetch_bytes=AsyncMock(return_value=b"\xff\xd8\xffdata")),
                                get_all_images=AsyncMock(return_value=["https://example.test/a.jpg"]))
        self.resolve.return_value = (route_url(GALLERY), album)
        ctx = Mock(console=Console(file=io.StringIO()), settings=self.settings, pool=self.pool,
                   check_license=AsyncMock(return_value=self.status))
        with patch("src.cli.prompts.select") as prompt:
            prompt.return_value.ask_async = AsyncMock(return_value="resume_all")
            await handle_resume_paused(ctx)
        self.assertEqual((target / "0001.jpg").read_bytes(), b"\xff\xd8\xffdata")
        self.assertEqual(self.paused.load(), [])

    async def test_scan_prefers_saved_mode_and_falls_back_to_runtime_for_legacy_rows(self):
        profile = "https://pornhub.com/model/example"
        legacy = "https://pornhub.com/model/legacy"
        self.models.add(profile, mode="uploads")
        self.models.add(legacy)
        self.pool.runtime_config.profile_video_mode = "videos"
        target = SimpleNamespace(get_videos=self.listing([source(1)])[1].get_videos,
                                 get_uploads=self.listing([source(2)])[1].get_videos)
        self.resolve.side_effect = [(route_url(url), target) for url in (profile, legacy)]
        self.assertEqual(await self.invoke("--update-pending-urls"), 0)
        rows = dict(self.models.models())
        self.assertEqual(rows[profile]["pending"], [source(2).url])
        self.assertEqual(rows[legacy]["pending"], [source(1).url])

    async def test_invalid_tracking_input_is_actionable_without_echoing_credentials(self):
        url = f"https://user:{PRIVATE}@www.xvideos.com/pornstars/test"
        self.assertEqual(await self.invoke("--add-model-to-database", url), 1)
        self.assertIn("public profile", self.errors.getvalue())
        self.assertNotIn(PRIVATE, self.errors.getvalue())
        self.assertEqual(self.models.models(), [])

    async def test_best_effort_scan_keeps_valid_rows_around_an_invalid_link(self):
        self.models.add(PROFILE)
        self.resolve.return_value = self.listing([source(1), SimpleNamespace(url=PROFILE), source(2)])
        self.assertEqual(await self.invoke("--update-pending-urls", "--ignore-errors"), 1)
        self.assertEqual(self.models.models()[0][1]["pending"], [source(1).url, source(2).url])
