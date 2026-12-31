"""Offline checks of GUI dispatch through the shared provider adapters."""
from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from src.backend import clients
from src.backend.application import Backend
from src.backend.download_manager import DownloadListModel, DownloadManager
from src.shared.media import VideoFilters, VideoObject


async def items(*values):
    for value in values:
        yield value


class GuiProviderTests(unittest.IsolatedAsyncioTestCase):
    def test_gui_does_not_expose_keyword_search(self):
        self.assertFalse(hasattr(Backend, "process_search"))
        self.assertFalse(hasattr(Backend, "_process_search"))
        ui = Path(__file__).resolve().parents[2] / "frontend/UI"
        for filename in ("DownloadsPage.qml", "AndroidDownloadsPage.qml"):
            source = (ui / filename).read_text(encoding="utf-8")
            self.assertNotIn("process_search", source)
            self.assertNotIn("searchProvider", source)

    def backend(self):
        return SimpleNamespace(
            process_videos=AsyncMock(), showMessage=Mock(), has_premium_access=lambda: False, notifications=Mock(), tr=lambda text: text,
            _iterator_display_name=lambda target, url, fallback: fallback,
        )

    async def test_gui_pornhub_uploaded_mode_and_user_profiles(self):
        backend = self.backend()
        profile = SimpleNamespace(get_uploads=lambda pages, iterator_config: items("uploaded"),
                                  get_videos=lambda pages, iterator_config: items("featured"))
        client = SimpleNamespace(get_model=AsyncMock(return_value=profile),
                                 get_user=AsyncMock(return_value=profile))
        settings = SimpleNamespace(model_videos=1, strict_enforcement=False)
        with patch("src.backend.application.clients.client_for", return_value=client), \
                patch("src.backend.application.app_settings", settings):
            await Backend._process_model_url(backend, "https://pornhub.com/model/example", "", VideoFilters())
            stream = backend.process_videos.call_args.kwargs["iterator"]
            self.assertEqual([item async for item in stream], ["uploaded"])
            await Backend._process_model_url(backend, "https://pornhub.com/users/example", "", VideoFilters())
            client.get_user.assert_awaited_once()

    async def test_gui_xvideos_playlists_and_redtube_profiles(self):
        backend = self.backend()
        client = SimpleNamespace(get_playlist=Mock(side_effect=lambda url, pages, iterator_config: items("video")),
                                 get_channel=AsyncMock(return_value=SimpleNamespace(videos=lambda pages, iterator_config: items("video"))))
        with patch("src.backend.application.clients.client_for", return_value=client):
            await Backend._process_playlist_url(backend, "https://xvideos.com/playlist/123", "", VideoFilters())
            self.assertEqual(client.get_playlist.call_args.kwargs["iterator_config"].load_specific_sources, ())
            stream = backend.process_videos.call_args.kwargs["iterator"]
            self.assertEqual([item async for item in stream], ["video"])
            await Backend._process_model_url(backend, "https://redtube.com/channel/example", "", VideoFilters())
            client.get_channel.assert_awaited_once()
        backend.showMessage.emit.assert_not_called()

    async def test_gui_xhamster_desi_video_dispatch(self):
        url = "https://ge.xhamster.desi/videos/example-xh123"
        client = SimpleNamespace(get_video=AsyncMock(return_value="video"))
        with patch("src.backend.clients.client_for", return_value=client) as client_for:
            self.assertEqual(await clients.get_video(url), "video")
        client_for.assert_called_once_with("xhamster")
        client.get_video.assert_awaited_once_with(url, load_html=True)

    @staticmethod
    def download_backend(video):
        model = DownloadListModel()
        manager = DownloadManager(model)
        video.identifier = "job"
        manager.add_video(video)
        model.add_video(video, video.selected_quality)
        return SimpleNamespace(
            _download_semaphore=asyncio.Semaphore(1), _downloads_model=model,
            download_manager=manager, logger=Mock(), notifications=Mock(),
            _record_result=Mock(), has_premium_access=lambda: False, tr=lambda text: text,
        )

    async def test_gui_xfreehd_hd_quality_and_metadata(self):
        async def transfer(config):
            config.path.write_bytes(b"downloaded")
            return True

        class Video:
            __module__ = "xfreehd_api.api"

            def __init__(self):
                self.download = AsyncMock(side_effect=transfer)
        source = Video()
        settings = SimpleNamespace(processing_delay=0, skip_existing_files=False, download_workers=1,
                                   timeout=30, retries=1, write_metadata=True)
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "video.mp4"
            video = VideoObject(url="https://xfreehd.com/video/1", title="Example", author="Example",
                                length=1, tags=[], thumbnail_url="", video_id="1", publish_date=None,
                                qualities=[480, 720], status="pending", selected_quality="720",
                                output_path=output, source_video=source)
            backend = self.download_backend(video)
            with patch("src.backend.application.clients.xf_Video", Video), \
                    patch("src.backend.application.app_settings", settings), \
                    patch("src.backend.application.FORCE_DISABLE_AV", False), \
                    patch("src.backend.application.asyncio.to_thread", new_callable=AsyncMock,
                          side_effect=lambda function, *args: function(*args)), \
                    patch("src.backend.application.TEMP_DIRECTORY_STATES", Path(directory) / "states"), \
                    patch("src.backend.application.TEMP_DIRECTORY_SEGMENTS", Path(directory) / "segments"), \
                    patch("src.shared.metadata.write_tags", return_value=True) as writer:
                await Backend._download_video(backend, "job", video, asyncio.Event(), False)
            self.assertEqual(source.download.call_args.args[0].quality, "hd")
            self.assertEqual(video.status, "completed")
            backend._record_result.assert_called_once_with("job", output)
            writer.assert_called_once_with(str(output), video)

    async def test_gui_hls_single_pass_metadata_skips_second_write_tags_pass(self):
        async def transfer(config):
            config.path.write_bytes(b"downloaded")
            return SimpleNamespace(status="completed", metadata_written=True)

        class HLSVideo:
            def __init__(self):
                self.download = AsyncMock(side_effect=transfer)
        source = HLSVideo()
        settings = SimpleNamespace(processing_delay=0, skip_existing_files=False, download_workers=1,
                                   timeout=30, retries=1, write_metadata=True)
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "hls_video.mp4"
            video = VideoObject(url="https://pornhub.com/view_video.php?viewkey=ph123", title="HLS Example",
                                author="HLS Author", length=1, tags=["tag1"], thumbnail_url="",
                                video_id="ph123", publish_date="2026-10-16", qualities=[720],
                                status="pending", selected_quality="720", output_path=output,
                                source_video=source)
            backend = self.download_backend(video)
            with patch("src.backend.application.app_settings", settings), \
                    patch("src.backend.application.FORCE_DISABLE_AV", False), \
                    patch("src.backend.application.TEMP_DIRECTORY_STATES", Path(directory) / "states"), \
                    patch("src.backend.application.TEMP_DIRECTORY_SEGMENTS", Path(directory) / "segments"), \
                    patch("src.shared.metadata.write_tags", return_value=True) as writer:
                await Backend._download_video(backend, "job", video, asyncio.Event(), False)
            dl_config = source.download.call_args.args[0]
            self.assertIs(dl_config.metadata, video)
            self.assertTrue(dl_config.remux)
            self.assertEqual(video.status, "completed")
            backend._record_result.assert_called_once_with("job", output)
            writer.assert_not_called()

    def test_unknown_youporn_mp4_is_available_only_with_entitlement(self):
        class Video:
            __module__ = "youporn_api.api"
            is_hls = False
        def spawn(coroutine, **options):
            coroutine.close()
            return Mock()
        media = SimpleNamespace(source_video=Video(), qualities=[], selected_quality=None, pending_template=None,
                                origin_iterator_url=None, is_from_account=False, index=1)
        for premium in (False, True):
            backend = SimpleNamespace(
                _download_tasks={}, _download_stop_events={}, _is_shutting_down=False,
                _downloads_model=Mock(get_video=Mock(return_value=media)),
                has_premium_access=lambda: premium, logger=Mock(), showMessage=Mock(),
                tr=lambda message: message,
                _spawn=Mock(side_effect=spawn), _run_transfer=AsyncMock(),
            )
            with patch("src.backend.application.clients.yp_Video", Video):
                Backend.download_video(backend, "job")
            self.assertEqual(backend._spawn.call_count, int(premium))
        self.assertEqual(media.selected_quality, "best")


if __name__ == "__main__":
    unittest.main()
