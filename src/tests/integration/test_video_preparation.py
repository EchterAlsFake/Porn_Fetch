"""Queue behavior while public rows acquire playback details."""
import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["PORN_FETCH_TEST_ENV"] = "1"

from src.backend import clients
from src.backend.download_recovery import DownloadRecovery
from src.backend.preparation import optional_metadata
from src.shared.download_recovery import read_queue
from src.shared.media import VideoFilters, VideoObject
from src.shared.provider_routing import ContentKind, route_url
from src.shared.public_media import RestrictedMediaError
from src.tests.support.backend import make_test_backend

WATCH = "https://www.xvideos.com/video.1/example"
PROFILE = "https://www.xvideos.com/channels/example"


def details():
    return VideoObject(url=WATCH, title="Full title", author="Creator", length=4, tags=["tag"],
                       thumbnail_url="", video_id="1", publish_date=None, qualities=[144, 1080],
                       status="pending")


class PreparationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.backend = make_test_backend()
        self.model = self.backend.downloads
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.lookup = self.enterContext(patch.object(clients, "get_video", return_value=SimpleNamespace(
            url=WATCH, title="Player title", author_name="Creator", length="4 min")))
        self.metadata = self.enterContext(patch.object(clients, "load_video_attributes", return_value=details()))

    def phase(self):
        return self.model.data(self.model.index(0), self.model.PreparationRole)

    async def cards(self, count=1, **filters):
        async def listing():
            for i in range(count):
                yield SimpleNamespace(url=WATCH.replace(".1/", f".{i + 1}/"), title=f"Card {i + 1}",
                                      author_name="Creator", length="3 min")
            raise AssertionError("The processor fetched beyond the requested range")

        await self.backend.process_videos(listing(), "$index-$title", VideoFilters(end_index=count, **filters),
                                          origin_iterator_url=PROFILE, listing_provider="xvideos")
        return [self.model.get_video(job) for job in self.model.job_ids()]

    async def test_range_uses_only_cards_then_selection_and_download_share_one_lookup(self):
        rows = await self.cards(3, start_index=2)
        self.lookup.assert_not_awaited()
        self.metadata.assert_not_awaited()
        self.assertEqual([(v.title, v.length, v.index) for v in rows], [("Card 2", 3, 2), ("Card 3", 3, 3)])
        video = rows[0]
        job = video.identifier
        requested_url = video.url
        self.assertEqual(self.phase(), "listed")
        self.assertIsNone(video.source_video)
        self.assertIsNone(video.output_path)
        self.backend.set_video_selected(job, True)
        self.backend.prepare_quality(job)
        self.assertEqual(self.phase(), "loading")
        await self.backend._preparation.ensure(job, video)
        self.lookup.assert_awaited_once_with(requested_url, playback_only=True)
        self.metadata.assert_awaited_once()
        self.assertIs(self.model.get_video(job), video)
        self.assertEqual(self.model.selected_job_ids(), [job])
        self.assertEqual(self.phase(), "")
        self.assertEqual(video.output_path.name, "02-Full title")
        self.assertEqual(video.selected_quality, "144")
        self.assertIsNone(rows[1].source_video)

    async def test_clicking_download_while_loading_uses_one_player_and_verified_quality(self):
        video, = await self.cards()
        job = video.identifier
        video.pending_directory = str(self.directory)
        started = asyncio.Event()
        proceed = asyncio.Event()

        async def watch(url, **kwargs):
            started.set()
            await proceed.wait()
            return self.lookup.return_value

        self.lookup.side_effect = watch
        self.lookup.return_value.download = AsyncMock(return_value=SimpleNamespace(status="cancelled"))
        with (patch("src.backend.application.TEMP_DIRECTORY_STATES", self.directory / "states"),
              patch("src.backend.application.TEMP_DIRECTORY_SEGMENTS", self.directory / "segments")):
            self.backend.prepare_quality(job)
            await asyncio.wait_for(started.wait(), 1)
            self.backend.download_video(job)
            await asyncio.sleep(0)
            proceed.set()
            await self.backend._download_tasks[job]
        self.lookup.assert_awaited_once()
        self.metadata.assert_awaited_once()
        self.lookup.return_value.download.assert_awaited_once()
        config = self.lookup.return_value.download.call_args.args[0]
        self.assertEqual(str(config.quality), "144")
        self.assertEqual(config.path, self.directory / "01-Full title.mp4")
        self.assertEqual(self.model.get_status(job), "cancelled")

    async def test_unknown_quality_cannot_start_a_restricted_transfer(self):
        video, = await self.cards()
        self.metadata.return_value.qualities = [1080]
        self.lookup.return_value.download = AsyncMock()
        self.backend.download_video(video.identifier)
        await self.backend._download_tasks[video.identifier]
        self.lookup.return_value.download.assert_not_awaited()
        self.assertEqual(self.model.get_status(video.identifier), "failed")

    async def test_select_all_prepares_only_the_front_and_clear_cancels(self):
        self.backend._license_bridge.isPremium = True
        await self.cards(10)
        self.backend.select_all_videos(True)
        self.assertEqual(len(self.backend._preparation.tasks), self.backend._preparation.limit)
        self.backend.select_all_videos(False)
        await asyncio.sleep(0)
        self.assertFalse(self.backend._preparation.tasks)
        self.lookup.assert_not_awaited()

    async def test_field_filter_uses_exact_details_even_when_a_card_looks_too_short(self):
        row, = await self.cards(duration_minimum=4)
        self.metadata.assert_awaited_once()
        self.assertEqual(row.title, "Full title")
        self.assertIsNone(row.pending_template)

    async def test_direct_placeholder_then_player_title_then_qualities(self):
        async def watch(url, **kwargs):
            self.assertEqual(self.phase(), "loading")
            self.assertEqual(self.model.rowCount(), 1)
            return self.lookup.return_value

        async def metadata(source):
            self.assertEqual(self.model.get_video(self.model.job_ids()[0]).title, "Player title")
            self.assertEqual(self.phase(), "loading")
            return details()

        self.lookup.side_effect, self.metadata.side_effect = watch, metadata
        await self.backend._process_single_url(WATCH, "", VideoFilters())
        self.assertFalse(self.backend._preparation_had_errors)
        self.assertEqual(self.phase(), "")
        self.assertEqual(self.model.rowCount(), 1)
        self.assertEqual(self.model.get_video(self.model.job_ids()[0]).title, "Full title")

    async def test_failed_or_cancelled_direct_lookup_leaves_no_placeholder(self):
        self.lookup.side_effect = RestrictedMediaError()
        with self.assertRaises(RestrictedMediaError):
            await self.backend._preparation.single(WATCH, "$title", self.directory)
        self.assertFalse(self.model.job_ids())
        self.lookup.side_effect = asyncio.CancelledError
        with self.assertRaises(asyncio.CancelledError):
            await self.backend._preparation.single(WATCH, "$title", self.directory)
        self.assertFalse(self.model.job_ids())
        self.assertFalse(self.backend._preparation.tasks)

    async def test_removed_row_cancels_an_inflight_lookup(self):
        entered = asyncio.Event()

        async def hold(*args, **kwargs):
            entered.set()
            await asyncio.Event().wait()

        self.lookup.side_effect = hold
        video, = await self.cards()
        self.backend.prepare_quality(video.identifier)
        await asyncio.wait_for(entered.wait(), 1)
        task = self.backend._preparation.tasks[video.identifier]
        self.backend.remove_video(video.identifier)
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.metadata.assert_not_awaited()
        self.assertFalse(self.model.job_ids())

    async def test_restored_unresolved_row_keeps_template_and_access_limits(self):
        self.backend._license_bridge.isPremium = True
        rows = await self.cards(6)
        queue = DownloadRecovery(self.backend, self.directory / "queue.json")
        await queue.save()
        row, progress = read_queue(queue.path)[-1]
        self.assertEqual((row.pending_template, row.index, row.output_path, progress), ("$index-$title", 6, None, 0))
        self.assertEqual(row.pending_directory, rows[-1].pending_directory)
        restored = make_test_backend()
        DownloadRecovery(restored, queue.path).restore()
        restored.set_video_selected(row.identifier, True)
        restored.download_video(row.identifier)
        self.assertFalse(restored._preparation.tasks)
        self.assertFalse(restored._download_tasks)
        self.lookup.assert_not_awaited()

    async def test_optional_metadata_does_not_block_transfer_or_survive_cancellation(self):
        class Source:
            loaded_sources = {"html"}
            tags = ["extra"]

        video = details()
        source = video.source_video = Source()
        settings = SimpleNamespace(strict_enforcement=False, write_metadata=True, metadata_export="off")
        with patch.object(clients, "ph_Video", Source):
            async def hold(_name):
                await asyncio.Event().wait()

            source.load_sources = AsyncMock(side_effect=hold)
            async with optional_metadata(video, settings, Mock()) as task:
                await asyncio.sleep(0)
                self.assertFalse(task.done())
            self.assertTrue(task.cancelled())
            source.load_sources = AsyncMock(side_effect=OSError("offline"))
            async with optional_metadata(video, settings, Mock()) as task:
                await task
            self.assertEqual(video.tags, ["tag"])
            settings.strict_enforcement = True
            async with optional_metadata(video, settings, Mock()) as task:
                self.assertIsNone(task)
            source.load_sources.assert_awaited_once_with("api")
            settings.strict_enforcement = False
            source.load_sources = AsyncMock()
            video.url = "https://www.pornhub.com/view_video.php?viewkey=example"
            async with optional_metadata(video, settings, Mock()) as task:
                await task
            self.assertEqual(video.tags, ["extra"])
            self.assertEqual(video.library_metadata.tags, ["extra"])

    def test_xnxx_creator_route(self):
        route = route_url("https://www.xnxx.com/porn-maker/example")
        self.assertEqual((route.provider, route.kind), ("xnxx", ContentKind.PROFILE))


class SegmentProgressTests(unittest.IsolatedAsyncioTestCase):
    async def test_resume_and_failed_attempts_only_count_saved_segments(self):
        from base_api import BaseCore
        from base_api.modules.config import RuntimeConfig

        from src.shared.tor_transport import MediaCore

        reports = []
        def callback(current, total):
            reports.append((current, total))
        config = SimpleNamespace(callback=callback)
        url = "https://media.example.test/video"

        async def transfer(core, timeout, workers, master, configuration):
            configuration.callback(2, 400)
            for i in range(3, 6):
                await core.download_segment(url, timeout)
                configuration.callback(i, 400)

        segments = [(url, b"", False), (url, b"data", True), (url, b"", False)]
        with patch.object(BaseCore, "threaded_download", transfer), patch.object(BaseCore, "download_segment", side_effect=segments):
            core = MediaCore(RuntimeConfig())
            await core.threaded_download(1, 1, url, config)
        self.assertIs(config.callback, callback)
        self.assertEqual(reports, [(2, 400), (3, 400)])
