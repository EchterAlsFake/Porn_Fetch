"""Offline coverage for the shared CLI and GUI media preparation path."""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from base_api.modules.errors import AccessDeniedError, RateLimitError

from src.shared.creator_library import listing_item
from src.shared.media_listing import listing_video
from src.shared.media_preparation import _author, prepare_video
from src.shared.media_qualities import available_qualities, permitted_quality
from src.shared.provider_routing import route_url
from src.shared.public_media import account_video_row


class MediaPreparationTests(unittest.IsolatedAsyncioTestCase):
    async def test_scalar_resolution_is_one_height_and_invalid_fields_fall_through(self):
        for value in (720, "720p", "720", [None, "auto", 720, "720p"]):
            with self.subTest(value=value):
                video = SimpleNamespace(video_qualities=AsyncMock(return_value=value))
                self.assertEqual(await available_qualities(video), [720])
                self.assertEqual(permitted_quality(video, "best", value, False), "720")
        self.assertEqual(permitted_quality(video, "best", "1080p", False), "")
        for value in ([], ["auto"], b"720p", None):
            video = SimpleNamespace(video_qualities=value, available_qualities="480p")
            self.assertEqual(await available_qualities(video), [480])

    async def test_listing_id_and_author_match_prepared_row_without_extra_fetch(self):
        video = SimpleNamespace(url="https://www.xvideos.com/video.abc/test?tracking=private",
                                title="Example", author_information=["wrong shape"], author_name="N/A",
                                uploader=" A &amp; B ", poster_url="cover", video_qualities=AsyncMock(return_value=[720]))
        for identifier in (None, "Example", video.url, "https://cdn.invalid/file?token=private"):
            video.video_id = identifier
            preview = listing_video(video, "xvideos")
            assert preview is not None
            video.video_qualities.assert_not_awaited()
            prepared = await prepare_video(video, "xvideos")
            self.assertEqual((preview.video_id, preview.author, preview.thumbnail_url), ("abc", "A & B", "cover"))
            self.assertEqual(preview.video_id, prepared.video_id)
            self.assertEqual(preview.author, prepared.author)
            video.video_qualities.reset_mock()

    async def test_zero_seconds_is_not_replaced_by_a_different_duration_field(self):
        class Listing:
            title = "Example"
            url = "https://www.eporner.com/video-example/title/"
            length_seconds = 0
            video_qualities = [480]

            @property
            def duration(self):
                raise AssertionError("A fallback must only be read if needed")

        video = Listing()
        preview = listing_video(video, "eporner")
        assert preview is not None
        self.assertEqual(preview.length, 0)
        self.assertEqual(account_video_row(video, "eporner").length, 0)
        self.assertEqual(listing_item(route_url("https://www.eporner.com/channel/example/"), video)["duration"], "0:00")
        self.assertEqual((await prepare_video(video, "eporner")).length, 0)

    async def test_async_author_is_ignored_until_detail_lookup(self):
        class Listing:
            title = "Example"
            url = "https://www.xvideos.com/video.abc/test"
            video_qualities = [360]

            @property
            async def author(self):
                return "Studio"

        video = Listing()
        preview = listing_video(video, "xvideos")
        assert preview is not None
        self.assertEqual(preview.author, "")
        self.assertEqual((await prepare_video(video, "xvideos")).author, "Studio")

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

        author = await _author(VideoWithOnlyAsyncAuthor(), "xvideos")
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

    async def test_unusable_author_names_fall_through_to_uploader(self):
        for name in ("   ", "N/A", None, 42):
            with self.subTest(name=name):
                video = SimpleNamespace(author_information={"name": name}, author_name="  ",
                                        uploader="  Example &amp; Company  ")
                self.assertEqual(await _author(video, "pornhub"), "Example & Company")

    async def test_provider_specific_author_fallbacks_ignore_empty_names(self):
        video = SimpleNamespace(author_name="  ", pornstars_names=[" A ", " ", "B"])
        self.assertEqual(await _author(video, "porn"), "A, B")
        video = SimpleNamespace(pornstars=["  "], uploader_name="Studio")
        self.assertEqual(await _author(video, "xhamster"), "Studio")

    async def test_provider_blocks_stop_preparation_before_playback(self):
        for provider, field in (("xvideos", "get_author"), ("youporn", "author")):
            for error in (RateLimitError("Slow down", "https://example.test/creator"), AccessDeniedError("Blocked")):
                with self.subTest(provider=provider, error=type(error).__name__):
                    lookup = AsyncMock(side_effect=error)
                    playback = AsyncMock(return_value=[720])
                    video = SimpleNamespace(url="https://example.test/video", author_link="/creator",
                                            video_qualities=playback, **{field: lookup})
                    with self.assertRaises(type(error)) as raised:
                        await prepare_video(video, provider)
                    self.assertIs(raised.exception, error)
                    lookup.assert_awaited_once()
                    playback.assert_not_awaited()

    async def test_missing_optional_author_does_not_prevent_playback(self):
        video = SimpleNamespace(url="https://example.test/video", video_qualities=[360],
                                get_author=AsyncMock(side_effect=ValueError("No profile")))
        row = await prepare_video(video, "xvideos")
        self.assertEqual(row.author, "N/A")
        self.assertEqual(row.qualities, [360])
