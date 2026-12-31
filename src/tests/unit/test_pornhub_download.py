"""Porn Fetch delegates recovery to the released PornHub API."""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from base_api import DownloadConfigHLS, DownloadConfigRAW
from base_api.modules.errors import RateLimitError
from pornhub_api import Video
from pornhub_api.modules.errors import SourcesUnavailable

from src.shared.pornhub_download import PornHubSourcesUnavailable, download
from src.shared.public_media import RestrictedMediaError


class PornHubRecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_delegates_both_configurations_and_mode_callback(self):
        video = SimpleNamespace(download=AsyncMock(return_value=True))
        hls = DownloadConfigHLS(quality=720, path='fixture.mp4')
        raw = DownloadConfigRAW(quality=720, path='fixture.mp4')
        on_raw = Mock()
        self.assertTrue(await download(video, hls, raw, on_raw=on_raw))
        video.download.assert_awaited_once_with(hls, backup_configuration=raw, on_raw=on_raw)

    async def test_exhausted_sources_show_porn_fetch_message_and_keep_cause(self):
        cause = SourcesUnavailable('No working source')
        video = SimpleNamespace(download=AsyncMock(side_effect=cause))
        for config in (DownloadConfigHLS(720), None):
            with self.subTest(hls=config is not None), self.assertRaises(PornHubSourcesUnavailable) as raised:
                await download(video, config, DownloadConfigRAW(720))
            self.assertIs(raised.exception.__cause__, cause)
            self.assertEqual(str(raised.exception), "None of the available PornHub streams worked. Please try again later.")

    async def test_unrelated_failures_keep_their_original_error(self):
        video = SimpleNamespace(download=AsyncMock(side_effect=OSError('Disk full')))
        with self.assertRaisesRegex(OSError, 'Disk full'):
            await download(video, DownloadConfigHLS(720), DownloadConfigRAW(720))

    async def test_playback_restrictions_and_cooldowns_stay_actionable(self):
        for error in (RestrictedMediaError(), RateLimitError("Wait", url="", retry_after=120)):
            with self.subTest(error=type(error).__name__):
                core = SimpleNamespace(download=AsyncMock(side_effect=error))
                video = Video(core=core, url="https://example.test/video", title="Example",
                              m3u8_base_url="https://cdn.example.test/master.m3u8")
                with self.assertRaises(type(error)) as caught:
                    await download(video, DownloadConfigHLS(144), DownloadConfigRAW(144))
                self.assertIs(caught.exception, error)
