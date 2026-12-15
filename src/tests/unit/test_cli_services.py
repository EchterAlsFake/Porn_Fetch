from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.cli.downloads import download_gallery, download_video, progress_percentage
from src.cli.model_store import ModelStore
from src.cli.providers import ClientPool, ContentKind, route_url, unwrap_scrape_result
from src.cli.settings import CliSettings, SettingsStore
from src.shared.media import quality_requires_premium, select_allowed_quality


class ProviderRoutingTests(unittest.TestCase):
    def test_capability_matrix_routes(self):
        cases = {
            "https://pornhub.com/short/1": ("pornhub", ContentKind.VIDEO),
            "https://pornhub.com/model/name": ("pornhub", ContentKind.PROFILE),
            "https://pornhub.com/playlist/12": ("pornhub", ContentKind.COLLECTION),
            "https://eporner.com/pornstar/name/": ("eporner", ContentKind.PROFILE),
            "https://xnxx.com/profile/name": ("xnxx", ContentKind.PROFILE),
            "https://xvideos.com/pornstars/name": ("xvideos", ContentKind.PROFILE),
            "https://xvideos.com/playlist/12/name": ("xvideos", ContentKind.COLLECTION),
            "https://xhamster.com/creators/name": ("xhamster", ContentKind.PROFILE),
            "https://spankbang.com/pornstar/name": ("spankbang", ContentKind.PROFILE),
            "https://youporn.com/collections/videos/12/": ("youporn", ContentKind.COLLECTION),
            "https://porntrex.com/model/name/": ("porntrex", ContentKind.PROFILE),
            "https://xfreehd.com/album/12/name": ("xfreehd", ContentKind.GALLERY),
            "https://redtube.com/playlist?playlist_id=1": ("redtube", ContentKind.COLLECTION),
            "https://thumbzilla.com/playlist/1": ("thumbzilla", ContentKind.COLLECTION),
            "https://tube8.com/pornstar/name/": ("tube8", ContentKind.PROFILE),
            "https://beeg.com/-123": ("beeg", ContentKind.VIDEO),
        }
        for url, expected in cases.items():
            route = route_url(url)
            self.assertEqual((route.provider, route.kind), expected)

    def test_quality_gate(self):
        self.assertTrue(quality_requires_premium("best"))
        self.assertTrue(quality_requires_premium(1080))
        self.assertFalse(quality_requires_premium(720))
        self.assertEqual(select_allowed_quality("best", [360, 720, 1080], False), "720")


class _Core:
    def __init__(self, configuration):
        self.configuration = configuration
        self.closed = False

    async def close(self):
        self.closed = True


class ClientPoolTests(unittest.IsolatedAsyncioTestCase):
    async def test_pool_cleanup_and_result_unwrap(self):
        class Client:
            def __init__(self, core):
                self.core = core

        pool = ClientPool(object(), client_factories={"pornhub": Client}, core_factory=_Core)
        client = pool.client("pornhub")
        await pool.close()
        self.assertTrue(client.core.closed)

        marker = object()
        success = type("Result", (), {"succeeded": True, "unwrap": lambda self: marker})()
        self.assertIs(unwrap_scrape_result(success), marker)
        failure = type("Result", (), {"succeeded": False, "error": ValueError("no")})()
        with self.assertRaises(ValueError):
            unwrap_scrape_result(failure)


class PersistenceTests(unittest.TestCase):
    def test_ignores_working_directory_ini_and_saves_atomically(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            legacy = root / "config.ini"
            legacy.write_text("[Video]\nquality=6\noutput_path=/tmp/out\nresult_limit=7\n[Performance]\ntimeout=25\nspeed_limit=0\n", encoding="utf-8")
            store = SettingsStore(root / "settings.json")
            from contextlib import chdir
            with chdir(root):
                settings = store.load()
            self.assertEqual(settings, CliSettings())
            store.save(settings.overridden(quality="720"))
            self.assertEqual(store.load().quality, "720")
            self.assertTrue(legacy.exists())

    def test_unknown_settings_versions_are_left_untouched(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SettingsStore(Path(directory) / "settings.json")
            for content in ('{"version":999,"settings":{}}', '{"version":"invalid"}', '{"settings":[]}'):
                store.path.write_text(content)
                with self.assertRaises(ValueError):
                    store.load()
                self.assertEqual(store.path.read_text(), content)

    def test_runtime_config_translation(self):
        settings = CliSettings(
            response_cache_mb=3, segment_cache_mb=4, bandwidth_limit_mb=0,
            proxy="", custom_ja3="", ip_preference="ipv6", locale="de-DE",
        )
        runtime = settings.to_runtime_config()
        self.assertEqual(runtime.response_cache_size_bytes, 3 * 1024 * 1024)
        self.assertEqual(runtime.segment_cache_size_bytes, 4 * 1024 * 1024)
        self.assertIsNone(runtime.max_bandwidth_mb)
        self.assertIsNone(runtime.proxy)
        self.assertEqual(runtime.ip_resolve, 2)
        self.assertIn("de-DE", runtime.locale)
        self.assertEqual(runtime.cookies["lang"], "de")

    def test_model_store_only_marks_successes(self):
        with tempfile.TemporaryDirectory() as directory:
            store = ModelStore(Path(directory) / "models.json", legacy_paths=[])
            store.add("https://example.test/model")
            self.assertEqual(store.update_pending("https://example.test/model", ["v2", "v1", "v2"]), 2)
            store.mark_downloaded("https://example.test/model", "v1")
            downloaded, pending = store.counts("https://example.test/model")
            self.assertEqual((downloaded, pending), (1, 1))


class DownloadTests(unittest.IsolatedAsyncioTestCase):
    async def test_active_selftest_rejects_partial_or_missing_output(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        from src.cli.downloads import DownloadOutcome
        from src.cli.selftest.downloads import test_active_download

        pool = AsyncMock()
        pool.resolve.return_value = (SimpleNamespace(provider="pornhub"), object())
        media = SimpleNamespace(source_video=object(), qualities=[240])
        for status, missing, message in (
            ("failed", (), "failed"),
            ("completed", (1, 3), "2 missing segments"),
            ("completed", (), "no nonempty output"),
        ):
            outcome = DownloadOutcome(status, Path("unused"), missing)
            with (self.subTest(status=status, missing=missing),
                  patch("src.cli.selftest.downloads.prepare_video", AsyncMock(return_value=media)),
                  patch("src.cli.selftest.downloads.download_video", AsyncMock(return_value=outcome))):
                result = await test_active_download(pool, CliSettings())
                self.assertFalse(result.passed)
                self.assertIn(message, result.error or "")

    async def test_progress_skip_and_raw_hls_dispatch(self):
        self.assertIsNone(progress_percentage(1, 0))
        self.assertEqual(progress_percentage(11, 10), 100)
        with tempfile.TemporaryDirectory() as directory:
            settings = CliSettings(output_path=directory, skip_existing=True, write_metadata=False)
            existing = Path(directory) / "done.mp4"
            existing.write_bytes(b"x")
            skipped = await download_video(object(), existing, "720", settings, has_premium=False)
            self.assertTrue(skipped.skipped)

            raw_type = type("RawVideo", (), {"__module__": "eporner_api.api"})
            raw = raw_type()
            raw_progress = []
            async def raw_download(configuration, mode=None):
                raw.configuration = configuration
                raw.mode = mode
                configuration.callback(1024, 2048)
                return True
            raw.download = raw_download
            result = await download_video(
                raw, Path(directory) / "raw.mp4", "best", settings,
                has_premium=False, available_qualities=[720, 1080],
                progress=lambda completed, total, unit: raw_progress.append((completed, total, unit)),
            )
            await asyncio.sleep(0)
            self.assertEqual(result.status, "completed")
            self.assertEqual(str(raw.configuration.quality), "720")
            self.assertEqual(raw.mode, "h264")
            self.assertIn((1024, 2048, "bytes"), raw_progress)

            hls_type = type("HlsVideo", (), {"__module__": "pornhub_api.api"})
            hls = hls_type()
            hls_progress = []
            async def hls_download(configuration):
                hls.configuration = configuration
                configuration.callback(4, 10)
                return type("Report", (), {"status": "missing", "missing": [2, 3]})()
            hls.download = hls_download
            with patch("src.cli.downloads.data_dir", return_value=Path(directory) / "state"):
                result = await download_video(
                    hls, Path(directory) / "hls.mp4", 720, settings,
                    has_premium=False, available_qualities=[720],
                    progress=lambda completed, total, unit: hls_progress.append((completed, total, unit)),
                )
            await asyncio.sleep(0)
            self.assertEqual(result.status, "failed")
            self.assertEqual(result.missing_segments, (2, 3))
            self.assertIn((4, 10, "segments"), hls_progress)

    async def test_protected_downloads_resume_after_network_interruption(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        from curl_cffi import CurlError

        from src.shared.route_guard import ProtectedTransfer, interrupted

        async def fail_once(*args, **kwargs):
            if fail_once.failed:
                return True
            fail_once.failed = True
            failure = CurlError("network disconnected", 7)
            interrupted(failure)
            raise failure

        with tempfile.TemporaryDirectory() as directory, patch.object(
            ProtectedTransfer, "retry", new=AsyncMock(return_value=True)
        ) as retry, patch("src.cli.downloads.data_dir", return_value=Path(directory)):
            settings = CliSettings(output_path=directory, write_metadata=False, require_protected_connection=True,
                                   proxy="https://127.0.0.1:38443")
            for module in ("eporner_api.api", "pornhub_api.api"):
                fail_once.failed = False
                video = type("Fixture", (), {"__module__": module})()
                video.download = fail_once
                outcome = await download_video(video, Path(directory) / (module + ".mp4"), 720, settings,
                                               has_premium=False, available_qualities=[720])
                self.assertEqual(outcome.status, "completed")
            fail_once.failed = False

            async def fetch_bytes(url):
                await fail_once()
                return b"fixture"

            album = SimpleNamespace(core=SimpleNamespace(configuration=settings, fetch_bytes=fetch_bytes),
                                    title="Example", get_all_images=AsyncMock(return_value=["https://img.test/1.jpg"]))
            result = await download_gallery(album, directory)
            self.assertEqual(result.status, "completed")
            self.assertEqual((result.path / "0001.jpg").read_bytes(), b"fixture")
            self.assertEqual(retry.await_count, 3)
            album.core.fetch_bytes = AsyncMock(side_effect=CurlError("bad certificate", 60))
            album.title = "Certificate error"
            with self.assertRaises(CurlError):
                await download_gallery(album, directory)
            self.assertEqual(retry.await_count, 3)

    async def test_gallery_names_and_progress(self):
        class Core:
            async def fetch_bytes(self, url):
                return url.encode()
        class Album:
            title = "An / Album"
            loader_methods = {}
            core = Core()
            async def get_all_images(self):
                return ["https://img.test/a.png", "https://img.test/no-extension"]
        progress = []
        with tempfile.TemporaryDirectory() as directory:
            result = await download_gallery(Album(), directory, progress=progress.append)
            self.assertEqual(result.status, "completed")
            self.assertTrue((result.path / "0001.png").exists())
            self.assertTrue((result.path / "0002.jpg").exists())
            self.assertEqual(progress[-1], 100)


from src.cli.media import _author


class MediaPreparationTests(unittest.IsolatedAsyncioTestCase):
    async def test_author_async_property_without_warning(self):
        class VideoWithAsyncAuthorProperty:
            author_information = {"name": "InfoAuthor"}

            @property
            async def author(self):
                return "SlowAuthor"

        author = await _author(VideoWithAsyncAuthorProperty(), "pornhub")
        self.assertEqual(author, "InfoAuthor")

    async def test_author_awaited_when_only_async_property(self):
        class VideoWithOnlyAsyncAuthor:
            @property
            async def author(self):
                return "OnlyAsyncAuthor"

        author = await _author(VideoWithOnlyAsyncAuthor(), "test")
        self.assertEqual(author, "OnlyAsyncAuthor")

    async def test_author_async_callable_and_getter(self):
        class AuthorObj:
            name = "ObjectAuthor"

        class VideoWithAsyncMethod:
            async def author(self):
                return AuthorObj()

        author = await _author(VideoWithAsyncMethod(), "youporn")
        self.assertEqual(author, "ObjectAuthor")

        class VideoWithGetAuthor:
            async def get_author(self):
                return AuthorObj()

        author = await _author(VideoWithGetAuthor(), "xvideos")
        self.assertEqual(author, "ObjectAuthor")


if __name__ == "__main__":
    unittest.main()
