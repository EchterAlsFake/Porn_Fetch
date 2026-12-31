"""Offline checks for download numbering and GUI fetch lifecycle."""
from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from PySide6.QtCore import QObject

from src.backend.application import Backend
from src.backend.download_manager import DownloadListModel
from src.backend.video_processor import ProcessVideos
from src.shared.media import VideoFilters, VideoObject


class VideoProcessingTests(unittest.IsolatedAsyncioTestCase):
    async def test_numbering_and_filenames_start_at_one_with_result_limit(self):
        async def videos():
            for index in range(3):
                yield str(index)

        async def prepare(url):
            return object(), VideoObject(
                url=url, title="Example", author="Author", length=60, tags=[],
                thumbnail_url="", video_id=url, publish_date=None,
                qualities=[720], status="pending",
            )

        with tempfile.TemporaryDirectory() as directory:
            settings = SimpleNamespace(
                retries=1, output_path=directory, result_limit=2,
                quality=2, mappings_quality={2: "720"},
                processing_delay=0, log_level=1, log_level_map={1: "INFO"},
            )
            manager = Mock()
            with patch("src.backend.video_processor.app_settings", settings):
                processor = ProcessVideos(
                    videos(), "$index-$title", VideoFilters(), manager, asyncio.Event(),
                )
                processor.process_single_video = AsyncMock(side_effect=prepare)
                await processor.start_processing()

            prepared = [call.args[0] for call in manager.add_video.call_args_list]
            self.assertEqual([video.index for video in prepared], [1, 2])
            output = Path(directory).resolve()
            self.assertEqual([video.output_path for video in prepared], [
                output / "01-Example", output / "02-Example",
            ])
            model = DownloadListModel()
            for video in prepared:
                model.add_video(video, "720")
            self.assertEqual(model.data(model.index(0, 0), model.TitleRole), "1) Example")
            self.assertEqual(model.data(model.index(1, 0), model.TitleRole), "2) Example")

    def backend(self):
        backend = Backend.__new__(Backend)
        QObject.__init__(backend)
        backend.notifications = Mock()
        backend._video_fetch_task = None
        backend._fetch_stop = asyncio.Event()
        backend._account_fetch_task = None
        backend._account_fetch_in_progress = False
        backend._is_shutting_down = False
        backend._spawn = lambda coroutine, **kwargs: asyncio.create_task(coroutine)
        return backend

    async def test_cancellation_is_local_to_each_backend(self):
        first, second = self.backend(), self.backend()
        first.cancel_fetching()
        self.assertTrue(first._fetch_stop.is_set())
        self.assertFalse(second._fetch_stop.is_set())

    async def test_submitted_links_are_not_echoed_to_stdout_or_preparation_logs(self):
        backend = self.backend()
        backend.logger = Mock()
        url = "https://example.invalid/video?token=private-marker"
        with patch.object(backend, "_start_filtered_fetch") as start, patch("builtins.print") as output:
            backend.process_single_url(url, "", {})
            backend.process_model_url(url, "", {})
            self.assertEqual([call.args[1] for call in start.call_args_list], [url, url])
            self.assertNotIn("private-marker", str(output.mock_calls))

        with patch.object(backend, "process_videos", new_callable=AsyncMock) as prepare:
            await backend._process_single_url(url, "", VideoFilters())
            assert prepare.await_args is not None
            stream = prepare.await_args.kwargs["iterator"]
            self.assertEqual([entry async for entry in stream], [url])
            self.assertNotIn("private-marker", str(backend.logger.mock_calls))

    async def test_busy_clears_after_completion_and_failure(self):
        backend = self.backend()
        changes = []
        backend.busyChanged.connect(lambda: changes.append(backend.busy))

        async def fetch(fail):
            await asyncio.sleep(0)
            if fail:
                raise ValueError("fetch failed")

        for fail in (False, True):
            task = backend._start_video_fetch(fetch(fail), name="test-fetch")
            self.assertTrue(backend.busy)
            await asyncio.gather(task, return_exceptions=True)
            self.assertFalse(backend.busy)
        self.assertEqual(changes, [True, False, True, False])

    async def test_cancel_fetch_then_start_again(self):
        backend = self.backend()
        started = asyncio.Event()

        async def fetch():
            started.set()
            await asyncio.Event().wait()

        task = backend._start_video_fetch(fetch(), name="test-fetch")
        assert task is not None
        await started.wait()
        backend.cancel_fetching()
        await asyncio.gather(task, return_exceptions=True)
        self.assertTrue(task.cancelled())
        self.assertFalse(backend.busy)

        task = backend._start_video_fetch(asyncio.sleep(0), name="next-fetch")
        assert task is not None
        self.assertFalse(backend._fetch_stop.is_set())
        await task
        self.assertFalse(backend.busy)


class CollectionProcessingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.directory = self.enterContext(tempfile.TemporaryDirectory())
        self.settings = SimpleNamespace(output_path=self.directory, result_limit=50, processing_delay=0,
                                        log_level=1, log_level_map={1: "INFO"}, enable_logging=False,
                                        error_reporting_full_traceback=False)
        self.enterContext(patch("src.backend.video_processor.app_settings", self.settings))
        self.report = self.enterContext(patch("src.backend.video_processor.report_exception", return_value="local"))
        self.manager = Mock()
        self.messages = []
        self.read = []
        self.closed = False

    async def stream(self, *items):
        try:
            for item in items:
                self.read.append(item)
                yield item
        finally:
            self.closed = True

    def processor(self, source, filters=None, **kwargs):
        processor = ProcessVideos(source, "$index-$title", filters or VideoFilters(), self.manager,
                                  asyncio.Event(), **kwargs)
        processor.error_signal.connect(self.messages.append)
        return processor

    @staticmethod
    def card():
        return SimpleNamespace(url="https://www.xvideos.com/video.1/example", title="Listed")

    async def test_item_errors_keep_original_positions_and_respect_cap(self):
        from pornhub_api.modules.errors import GifPendingReview, VideoDisabled

        from src.shared.errors import AppNotFoundError
        from src.shared.public_media import RestrictedMediaError

        failures = [AppNotFoundError(), VideoDisabled(), GifPendingReview(), RestrictedMediaError(),
                    RuntimeError("unexpected metadata failure")]
        self.settings.result_limit = len(failures) + 1
        processor = self.processor(self.stream(*range(8)))
        good = VideoObject(url="ok", title="Example", author="", length=3, tags=[], thumbnail_url="",
                           video_id="ok", publish_date=None, qualities=[720], status="pending")
        with patch.object(processor, "process_single_video", side_effect=[*failures, (object(), good)]):
            await processor.start_processing()
        self.assertEqual(len(self.read), 6)
        self.assertTrue(self.closed)
        self.assertEqual(len(self.messages), 5)
        self.assertEqual(self.report.await_count, 4)  # Restricted content is not a provider failure.
        self.manager.add_video.assert_called_once_with(good)
        self.assertEqual(good.index, 6)
        self.assertEqual(good.output_path, Path(self.directory).resolve() / "06-Example")

    async def test_yielded_network_failure_is_recoverable_even_for_listing_cards(self):
        from base_api import ScrapeResult, ScrapeStage
        from base_api.modules.errors import ItemFetchError, NetworkRequestError

        error = ItemFetchError("fixture", NetworkRequestError(), 1, 1, 1)
        failure = ScrapeResult(ScrapeStage.ITEM, "fixture", 1, 1, 1, error=error)
        for provider in (None, "xvideos"):
            with self.subTest(provider=provider):
                self.manager.reset_mock()
                processor = self.processor(self.stream(failure, self.card()), listing_provider=provider)
                row = VideoObject(url="ok", title="OK", author="", length=1, tags=[], thumbnail_url="",
                                  video_id="ok", publish_date=None, qualities=[720], status="pending")
                with patch.object(processor, "process_single_video", return_value=(object(), row)) as prepare:
                    await processor.start_processing()
                self.assertEqual(prepare.await_count, int(provider is None))
                self.assertIn("network error", self.messages[-1])
                self.manager.add_video.assert_called_once()
                self.assertEqual(self.manager.add_video.call_args.args[0].index, 2)

    async def test_provider_blocks_stop_immediately_including_nested_rate_limits(self):
        from base_api.modules.errors import (
            AccessDeniedError,
            BotProtectionDetected,
            ItemFetchError,
            RateLimitError,
            RequestRetriesExhausted,
        )

        limited = RateLimitError("slow", "fixture")
        for error, message in ((AccessDeniedError(), "denied access"), (BotProtectionDetected(), "denied access"),
                               (ItemFetchError("fixture", RequestRetriesExhausted("fixture", 2, limited), 1, 1, 1),
                                "limiting requests")):
            with self.subTest(error=type(error).__name__):
                self.read.clear()
                self.closed = False
                processor = self.processor(self.stream("first", "extra"))
                with patch.object(processor, "process_single_video", side_effect=error):
                    await processor.start_processing()
                self.assertEqual(self.read, ["first"])
                self.assertTrue(self.closed)
                self.assertIn(message, self.messages[-1])
        self.manager.add_video.assert_not_called()

    async def test_page_failure_is_reported_once_and_diagnostics_can_inspect_it(self):
        from base_api.modules.errors import PageFetchError, RateLimitError

        error = PageFetchError("fixture", RateLimitError("slow", "fixture"), 1, 2)

        async def pages():
            yield self.card()
            raise error

        await self.processor(pages(), listing_provider="xvideos").start_processing()
        self.manager.add_video.assert_called_once()
        self.assertIn("limiting requests", self.messages[0])
        with self.assertRaises(PageFetchError) as caught:
            await self.processor(pages(), listing_provider="xvideos").start_processing(propagate_stream_errors=True)
        self.assertIs(caught.exception, error)
        self.report.assert_awaited_once()

    async def test_account_page_error_reaches_session_handler_without_a_python_cause(self):
        from base_api import ScrapeResult, ScrapeStage
        from base_api.modules.errors import HTTPStatusError, PageFetchError

        from src.backend.account_controller import account_entries, account_page_failure

        denied = HTTPStatusError("session expired", 401, "fixture")
        failure = PageFetchError("fixture", denied, 1, 1)
        page = ScrapeResult(ScrapeStage.PAGE, "fixture", 1, None, 1, error=failure)
        processor = self.processor(account_entries(self.stream(page, "extra")))
        with self.assertRaises(PageFetchError) as caught:
            await processor.start_processing(propagate_stream_errors=True)
        self.assertEqual(account_page_failure(caught.exception), "expired")
        self.assertTrue(self.closed)
        self.assertEqual(self.read, [page])
        self.report.assert_not_awaited()

    async def test_skipped_positions_ignore_item_failures_but_honor_provider_blocks(self):
        from base_api import ScrapeResult, ScrapeStage
        from base_api.modules.errors import ItemFetchError, NetworkRequestError, RateLimitError

        errors = (NetworkRequestError(), RateLimitError("slow", "fixture"))
        failures = [ScrapeResult(ScrapeStage.ITEM, "fixture", 1, i, 1,
                                 error=ItemFetchError("fixture", error, 1, 1, i))
                    for i, error in enumerate(errors, 1)]
        await self.processor(self.stream(*failures, "extra"), VideoFilters(start_index=3)).start_processing()
        self.assertEqual(self.read, failures)
        self.report.assert_awaited_once()
        self.assertIn("limiting requests", self.messages[0])
        self.manager.add_video.assert_not_called()

    async def test_buffered_rows_yield_to_cancellation_and_close_the_stream(self):
        self.settings.result_limit = 5000
        processor = self.processor(self.stream(*([self.card()] * 5000)), listing_provider="xvideos")
        asyncio.get_running_loop().call_soon(processor.stop_flag.set)
        await processor.start_processing()
        self.assertTrue(processor.stop_flag.is_set())
        self.assertTrue(self.closed)
        self.assertLess(len(self.read), 5000)
        self.assertEqual(len(self.read), self.manager.add_video.call_count)
        self.report.assert_not_awaited()

    async def test_zero_collection_limit_never_blocks_filtered_or_unfiltered_single_links(self):
        self.settings.result_limit = 0
        await self.processor(self.stream("collection")).start_processing()
        self.assertFalse(self.read)
        backend = SimpleNamespace(download_manager=self.manager, _fetch_stop=asyncio.Event(), logger=Mock(),
                                  _preparation=SimpleNamespace(single=AsyncMock()))
        await Backend.process_videos(backend, self.stream("direct"), "$title", VideoFilters(), direct=True)
        backend._preparation.single.assert_awaited_once_with("direct", "$title", self.directory)
        good = VideoObject(url="ok", title="Example", author="", length=3, tags=[], thumbnail_url="",
                           video_id="ok", publish_date=None, qualities=[720], status="pending")
        with patch.object(ProcessVideos, "process_single_video", return_value=(object(), good)):
            await Backend.process_videos(backend, self.stream("filtered"), "$title",
                                         VideoFilters(title_regex="example"), direct=True)
        self.manager.add_video.assert_called_once_with(good)
        self.assertEqual(self.read, ["direct", "filtered"])

    async def test_account_fallback_logs_only_the_exception_type(self):
        account = SimpleNamespace(core=SimpleNamespace(account_only=True), title="Account entry",
                                  url="https://www.xvideos.com/video.1/example?token=private")
        with (patch("src.backend.clients.get_video", side_effect=RuntimeError("secret detail")),
              self.assertLogs("Porn Fetch - [ProcessVideos]", level="WARNING") as logs):
            source, row = await ProcessVideos.process_single_video(account)
        self.assertIsNone(source)
        self.assertTrue(row.is_from_account)
        self.assertNotIn("token", row.url)
        self.assertIn("RuntimeError", logs.output[0])
        self.assertNotIn("private", logs.output[0])
        self.assertNotIn("secret", logs.output[0])
