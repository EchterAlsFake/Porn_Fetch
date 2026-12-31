"""Offline checks for CLI worker admission, cancellation and lazy diagnostics."""
import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock, patch

from src.cli.concurrency import bounded_map, run_workers
from src.cli.downloads import DownloadController, download_gallery
from src.cli.selftest import runner
from src.cli.selftest.models import TestResult
from src.cli.settings import CliSettings
from src.shared.access import download_parallelism


async def rows():
    for index in range(20):
        yield index


class WorkerTests(unittest.IsolatedAsyncioTestCase):
    async def test_invalid_limits_do_not_start_tasks(self):
        for limit in (False, True, 0, -1, 101, 2.5, "2", None):
            with self.subTest(limit=limit), patch("src.cli.concurrency.asyncio.create_task") as create:
                with self.assertRaises(ValueError):
                    await run_workers(rows(), AsyncMock(), limit)
                with self.assertRaises(ValueError):
                    await bounded_map([], AsyncMock(), limit)
                create.assert_not_called()
        for key in ("parallel_downloads", "download_workers", "pages_concurrency", "videos_concurrency"):
            for value in (0, 2.5, True, 101):
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    CliSettings().overridden(**{key: value})
            CliSettings().overridden(**{key: 100})
        self.assertEqual(download_parallelism(1000, True), 100)
        self.assertEqual(download_parallelism(1000, False), 1)

    async def test_first_failure_discards_buffered_work_and_joins_async_close(self):
        calls = []
        closed = asyncio.Event()

        async def source():
            try:
                for index in range(20):
                    yield index
            finally:
                await asyncio.sleep(0)
                closed.set()

        async def fail(index):
            calls.append(index)
            if index == 0:
                raise OSError("first fetch failed")

        with self.assertRaisesRegex(OSError, "first fetch failed"):
            await run_workers(source(), fail, 3)
        self.assertEqual(calls, [0])
        self.assertTrue(closed.is_set())

    async def test_source_failure_discards_queued_items(self):
        async def source():
            yield 1
            yield 2
            raise OSError("page failed")

        operation = AsyncMock()
        with self.assertRaisesRegex(OSError, "page failed"):
            await run_workers(source(), operation, 3)
        operation.assert_not_awaited()

    async def test_source_close_error_discards_queued_items(self):
        class Source:
            def __init__(self):
                self.values = iter([1, 2])

            def __aiter__(self):
                return self

            async def __anext__(self):
                value = next(self.values, None)
                if value is None:
                    raise StopAsyncIteration
                return value

            async def aclose(self):
                raise OSError("close failed")

        operation = AsyncMock()
        with self.assertRaisesRegex(OSError, "close failed"):
            await run_workers(Source(), operation, 3)
        operation.assert_not_awaited()

    async def test_cancellation_consumed_by_handler_cannot_strand_producer(self):
        loop = asyncio.get_running_loop()
        started = loop.create_future()

        async def handler(item):
            started.set_result(asyncio.current_task())
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                return

        async with asyncio.timeout(2):
            pool = asyncio.create_task(run_workers(rows(), handler, 1))
            worker = await started
            worker.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await pool

    async def test_iterator_without_aclose_and_empty_map(self):
        class Iterator:
            def __init__(self):
                self.values = iter([1, 2, 3])

            def __aiter__(self):
                return self

            async def __anext__(self):
                item = next(self.values, None)
                if item is None:
                    raise StopAsyncIteration
                return item

        seen = []

        async def collect(item):
            seen.append(item)

        await run_workers(Iterator(), collect, 1)
        self.assertEqual(seen, [1, 2, 3])
        self.assertEqual(await bounded_map([], collect, 5), [])
        self.assertEqual(seen, [1, 2, 3])


class GalleryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.started = asyncio.Event()
        self.closed = asyncio.Event()

    async def blocked(self, *args):
        self.started.set()
        try:
            await asyncio.Event().wait()
        finally:
            await asyncio.sleep(0)
            self.closed.set()

    async def test_first_image_failure_prevents_later_writes(self):
        async def fetch(url):
            if url.endswith("/0.jpg"):
                raise OSError("image failed")
            return b"other image"

        urls = [f"https://example.test/{i}.jpg" for i in range(10)]
        album = SimpleNamespace(title="gallery", core=SimpleNamespace(fetch_bytes=fetch),
                                get_all_images=AsyncMock(return_value=urls))
        with self.assertRaisesRegex(OSError, "image failed"):
            await download_gallery(album, self.root, concurrency=3)
        self.assertEqual(list(self.root.rglob("*.jpg")), [])

    async def test_stop_during_album_load_does_not_create_destination(self):
        stop = asyncio.Event()
        album = SimpleNamespace(title="gallery", loader_methods={"html": True}, load_sources=self.blocked)
        async with asyncio.timeout(2):
            task = asyncio.create_task(download_gallery(album, self.root, stop_event=stop))
            await self.started.wait()
            stop.set()
            result = await task
        self.assertEqual(result.status, "cancelled")
        self.assertTrue(self.closed.is_set())
        self.assertEqual(list(self.root.iterdir()), [])

    async def test_pause_cancels_blocked_fetch_and_keeps_resume_entry(self):
        controller = DownloadController(url="https://example.test/album", state_directory=self.root / "state")
        album = SimpleNamespace(title="gallery", core=SimpleNamespace(fetch_bytes=self.blocked),
                                get_all_images=AsyncMock(return_value=["https://example.test/image.jpg"]))
        async with asyncio.timeout(2):
            task = asyncio.create_task(download_gallery(album, self.root, controller=controller))
            await self.started.wait()
            controller.pause()
            result = await task
        self.assertEqual(result.status, "paused")
        self.assertTrue(self.closed.is_set())
        self.assertEqual(controller.paused_store.load()[0]["target"], str(result.path.resolve()))
        self.assertEqual(list(result.path.iterdir()), [])

    async def test_stop_cancels_blocked_discovery(self):
        stop = asyncio.Event()
        album = SimpleNamespace(title="gallery", get_all_images=self.blocked)
        async with asyncio.timeout(2):
            task = asyncio.create_task(download_gallery(album, self.root, stop_event=stop))
            await self.started.wait()
            stop.set()
            result = await task
        self.assertEqual(result.status, "cancelled")
        self.assertTrue(self.closed.is_set())


class DiagnosticTests(unittest.IsolatedAsyncioTestCase):
    async def test_cancel_does_not_create_queued_coroutines_and_joins_before_close(self):
        started = asyncio.Event()
        order = []

        async def check(*args):
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                order.append("joined")

        # Count coroutine creation, including calls that would never be awaited.
        create = Mock(side_effect=check)
        pool = SimpleNamespace(close=AsyncMock(side_effect=lambda: order.append("closed")))
        with patch.multiple(
            runner, terminal_console=MagicMock(), ClientPool=Mock(return_value=pool),
            SettingsStore=MagicMock(), run_offline_tests=AsyncMock(return_value=[]),
            SINGLE_VIDEO_TESTS=[("test", "example")] * 4, SHORTS_TESTS=[], GALLERY_TESTS=[],
            COLLECTION_TESTS=[], PROFILE_TESTS=[], test_video=create,
        ):
            async with asyncio.timeout(2):
                task = asyncio.create_task(runner.run_cli_self_test(concurrency=1))
                await started.wait()
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
        self.assertEqual(create.call_count, 1)
        self.assertEqual(order, ["joined", "closed"])

    async def test_filters_and_order_survive_out_of_order_completion(self):
        second_finished = asyncio.Event()
        completed = []

        async def check(name, url, pool):
            if name == "target 1":
                await second_finished.wait()
            else:
                second_finished.set()
            completed.append(name)
            return TestResult("test", name, url, True, "ok", 0)

        pool = SimpleNamespace(close=AsyncMock())
        table = MagicMock()
        with patch.multiple(
            runner, terminal_console=MagicMock(), ClientPool=Mock(return_value=pool),
            Table=Mock(return_value=table), SettingsStore=MagicMock(), run_offline_tests=AsyncMock(return_value=[]),
            SINGLE_VIDEO_TESTS=[("target 1", "one"), ("ignore", "two")], SHORTS_TESTS=[],
            GALLERY_TESTS=[("target 2", "three")], COLLECTION_TESTS=[], PROFILE_TESTS=[],
            test_video=check, test_gallery=check,
        ):
            async with asyncio.timeout(2):
                result = await runner.run_cli_self_test(filter_pattern="TARGET", concurrency=2)
        self.assertEqual(result, 0)
        self.assertEqual(completed, ["target 2", "target 1"])
        self.assertEqual([call.args[2] for call in table.add_row.call_args_list], ["target 1", "target 2"])
        pool.close.assert_awaited_once()
