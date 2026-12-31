"""Offline rendition probes, including a split MP4 header and a moving source."""
import asyncio
import re
import struct
import unittest
from types import SimpleNamespace
from unittest.mock import ANY, AsyncMock, Mock, patch

from src.shared.download_transfer import transfer_media
from src.shared.public_media import RestrictedMediaError
from src.shared.redgifs import _HEADER_SIZE, _resolution, rendition_map, selected_height


def box(kind, data, extended=False):
    if extended:
        return struct.pack(">I4sQ", 1, kind, len(data) + 16) + data
    return struct.pack(">I4s", len(data) + 8, kind) + data


def movie(width, height, version=0):
    dimensions = struct.pack(">II", width << 16, height << 16)
    body = bytes([version]) + bytes(87 if version else 75) + dimensions
    return box(b"moov", box(b"trak", box(b"tkhd", body)), extended=True)


def media(files):
    async def request(url, headers):
        start, end = map(int, re.findall(r"\d+", headers["Range"]))
        data = files[url]
        end = min(end, len(data) - 1)
        return SimpleNamespace(status_code=206, content=data[start:end+1],
                               headers={"Content-Range": f"bytes {start}-{end}/{len(data)}"})

    core = SimpleNamespace(cache=Mock(), request=AsyncMock(side_effect=request))
    core.cache.get_response.return_value = None
    return SimpleNamespace(media_type=1, core=core, load_fields=AsyncMock(), url="https://redgifs.com/watch/example",
                           sources={name: name for name in files})


class RenditionTests(unittest.IsolatedAsyncioTestCase):
    async def test_split_extended_header_and_duplicate_sources(self):
        video = media({"sd": box(b"mdat", bytes(_HEADER_SIZE - 16)) + movie(480, 854, 1)})
        video.sources["hd"] = "sd"
        self.assertEqual(await rendition_map(video), {480: "hd"})
        self.assertEqual(video.core.request.await_count, 2)
        start = _HEADER_SIZE - 8
        end = start + len(movie(480, 854, 1)) - 1
        video.core.request.assert_awaited_with("sd", headers={"Range": f"bytes={start}-{end}"})

    async def test_invalid_sd_does_not_hide_hd_or_cache_partial_result(self):
        video = media({"sd": box(b"moov", box(b"trak", box(b"tkhd", bytes(76)))), "hd": movie(1920, 1080)})
        video.core.cache.get_response.return_value = '{"720":"other"}'
        self.assertEqual(await rendition_map(video), {1080: "hd"})
        video.core.cache.set_response.assert_not_called()
        with self.assertRaisesRegex(ValueError, "no longer available"):
            await selected_height(video, "720p")
        video.core.request.side_effect = RestrictedMediaError()
        with self.assertRaises(RestrictedMediaError):
            await rendition_map(video)

    async def test_invalid_ranges_and_nested_boxes_do_not_trigger_more_requests(self):
        video = media({"sd": box(b"mdat", b"no tracks")})
        with self.assertRaises(ValueError):
            await _resolution(video.core, "sd")
        video.core.request.assert_awaited_once()
        data = movie(1280, 720)
        for header in (f"bytes 0-{len(data)-1}/1", f"bytes 0-{len(data)-1}/1000"):
            video.core.request = AsyncMock(return_value=SimpleNamespace(
                status_code=206, headers={"Content-Range": header}, content=data))
            with self.assertRaises(ValueError):
                await _resolution(video.core, "sd")
        for _ in range(1100):
            data = box(b"moov", data)
        with self.assertRaises(ValueError):
            await rendition_map(media({"hd": data}))

    async def test_jpeg_and_cached_selection(self):
        video = media({"sd": b"\xff\xd8\xff\xc2\x00\x0b\x08\x01\xe0\x02\x80\x01\x01\x11\x00"})
        video.media_type = 2
        self.assertEqual(await selected_height(video, 480), 480)
        video.core.cache.get_response.return_value = '{"480":"sd"}'
        self.assertEqual(await selected_height(video, "best"), 480)
        video.core.request.assert_awaited_once()

    async def test_signed_url_refresh_must_preserve_selected_height(self):
        files = {"sd": movie(854, 480)}
        video = media(files)
        files["refreshed"] = movie(1920, 1080)
        video.core.legacy_download = AsyncMock(return_value=True)
        video.get_download_url = AsyncMock(return_value="refreshed")
        async def transfer():
            with patch("src.shared.download_transfer.media_provider", return_value="redgifs"):
                return await transfer_media(video, "output.mp4", 480, "", None, state_path=None, segment_dir=None,
                                            workers=1, timeout=1, retries=1, remux=False, metadata=None,
                                            progress=lambda _: None, remux_progress=None)

        with self.assertRaisesRegex(ValueError, "changed"):
            await transfer()
        video.core.legacy_download.assert_not_awaited()
        files["refreshed"] = movie(854, 480)
        self.assertTrue(await transfer())
        video.get_download_url.assert_called_with("sd", refresh=True)
        video.core.legacy_download.assert_awaited_once_with("refreshed", configuration=ANY)

    async def test_real_core_stops_an_ignored_or_oversized_range(self):
        from curl_cffi.requests import AsyncSession

        from src.cli.settings import CliSettings
        from src.shared.tor_transport import MediaCore

        for status in (200, 206):
            async def chunks():
                if status == 200:
                    self.fail("An ignored range must stop at headers")
                yield bytes(_HEADER_SIZE + 1)
                self.fail("Oversized metadata must stop immediately")

            response = SimpleNamespace(status_code=status, url="https://media.invalid/example.mp4",
                                       headers={"content-type": "video/mp4", "Content-Range": "bytes 0-65535/99999"},
                                       quit_now=asyncio.Event(), aclose=AsyncMock(), aiter_content=chunks)
            with patch.object(AsyncSession, "request", AsyncMock(return_value=response)) as send:
                async with MediaCore(CliSettings().to_runtime_config()) as core:
                    with self.assertRaises(ValueError):
                        await _resolution(core, response.url)
                self.assertTrue(send.call_args.kwargs["stream"])
                self.assertTrue(response.quit_now.is_set())
                response.aclose.assert_awaited_once()
