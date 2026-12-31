"""Completion and identity contracts at the creator/provider boundary."""
import unittest
from types import SimpleNamespace

from src.shared.creator_library import identity, listing_item, source_url
from src.shared.creator_scans import discover
from src.shared.provider_routing import route_url


class Stream:
    def __init__(self, status):
        self.summary = SimpleNamespace(status=status, exhausted=status == "exhausted")
        self.closed = False
        self.values = iter([SimpleNamespace(url="https://www.bellesa.co/videos/1", video_id="1")])

    def __aiter__(self):
        return self

    async def __anext__(self):
        try:
            return next(self.values)
        except StopIteration:
            raise StopAsyncIteration

    async def aclose(self):
        self.closed = True


class CreatorScanTests(unittest.IsolatedAsyncioTestCase):
    async def test_non_exhausted_summary_cannot_be_reported_as_complete(self):
        for status in ("incomplete", "limit_reached", "failed", "cancelled"):
            stream = Stream(status)
            with self.subTest(status=status), self.assertRaisesRegex(ValueError, "incomplete"):
                async for _ in discover(stream, route_url("https://www.bellesa.co/channels/example")):
                    pass
            self.assertTrue(stream.closed)

    async def test_complete_stream_deduplicates_and_closes(self):
        stream = Stream("exhausted")
        item = SimpleNamespace(url="https://www.bellesa.co/videos/1", video_id="1")
        stream.values = iter([item, item])
        items = [key async for key, _ in discover(stream, route_url("https://www.bellesa.co/channels/example"))]
        self.assertEqual(items, ["bellesa:video:1"])
        self.assertTrue(stream.closed)

    def test_listing_metadata_can_be_absent_without_loading_a_player(self):
        from dataclasses import dataclass
        @dataclass
        class Video:
            url: str = "https://www.bellesa.co/videos/123"
            video_id: str = "123"
            title: str = "Listing title"
            def is_field_loaded(self, name):
                if name not in self.__dataclass_fields__:
                    raise ValueError("Unknown field")
                return True
        result = listing_item(route_url("https://www.bellesa.co/channels/example"), Video())
        self.assertEqual(result["title"], "Listing title")
        self.assertEqual(result["duration"], "")
        self.assertEqual(result["published"], "")

    def test_video_identity_survives_title_and_host_variants(self):
        self.assertEqual(identity("bellesa", "https://www.bellesa.co/videos/123/old-title"), identity("bellesa", "https://bellesa.co/videos/123/new-title", "123"))
        self.assertEqual(identity("porntrex", "https://www.porntrex.com/video/123/old-title"), identity("porntrex", "https://www.porntrex.com/video/123/new-title", "123"))
        self.assertEqual(source_url("https://www.youjizz.com/most-popular/9.html"), "https://www.youjizz.com/most-popular/1.html")
        self.assertEqual(source_url("https://xhamster.com/creators/example/3?page=3"), "https://xhamster.com/creators/example")

    def test_listing_uses_provider_units_even_for_decimal_strings(self):
        route = route_url("https://www.bellesa.co/channels/example")
        for raw in ("120.0", "PT2M", 120):
            item = SimpleNamespace(url="https://www.bellesa.co/videos/1", duration=raw)
            self.assertEqual(listing_item(route, item)["duration"], "2:00")
        item = SimpleNamespace(url="https://xnxx.com/video-abc/title", length=12)
        self.assertEqual(listing_item(route_url("https://xnxx.com/profile/example"), item)["duration"], "12:00")

    def test_listing_url_keeps_filters_and_drops_transient_parameters(self):
        self.assertEqual(source_url("http://WWW.PORNHUB.COM:80/playlist?playlist_id=123&page=4&token=secret&utm_source=x"),
                         "https://www.pornhub.com/playlist?playlist_id=123")
        self.assertEqual(source_url("https://tnaflix.com/example-porn/featured/9/"), "https://tnaflix.com/example-porn")
        self.assertEqual(source_url("https://youjizz.com/profile/user/123/videos?order=rating&page=2"),
                         "https://youjizz.com/profile/user/123/videos?order=rating")

    def test_shorts_keep_separate_tracking_and_file_identities(self):
        from src.shared.output_targets import source_key
        from src.shared.provider_metadata import source_identity

        for provider, first, second, full in (
            ("pornhub", "shorties/123", "short/123", "embed/123"),
            ("xhamster", "moments/123", "shorts/123", "videos/title-123"),
        ):
            base = f"https://www.{provider}.com/"
            original, alias = base + first, base + second + "?token=private"
            self.assertEqual(identity(provider, original, "123"), identity(provider, alias))
            self.assertNotEqual(identity(provider, original, "123"), identity(provider, base + full, "123"))
            self.assertEqual(source_key(original), source_key(alias))
            self.assertNotEqual(source_key(original), source_key(base + full))
            self.assertEqual(source_identity(provider, alias), ("short", "123"))
        self.assertEqual(source_identity("xvideos", "https://xvideos.com/video.abc/short/title"), ("video", "abc"))

    def test_eporner_aliases_and_porntrex_images_keep_their_ids(self):
        for path in ("video-Ab1", "embed/Ab1", "hd-porn/Ab1/title", "porno-video/Ab1/title"):
            self.assertEqual(identity("eporner", f"https://eporner.com/{path}"), "eporner:video:Ab1")
        album = "https://www.porntrex.com/albums/123/example/"
        self.assertNotEqual(identity("porntrex", album + "#image-1"), identity("porntrex", album + "#image-2"))

    def test_watch_and_embed_aliases_match_across_frontends_and_exports(self):
        from src.cli.model_store import tracked_video
        from src.shared.output_targets import source_key
        from src.shared.provider_metadata import source_identity

        for provider, host, paths, key in (
            ("youporn", "youporn.com", ("watch/123/title", "embed/123"), "123"),
            ("xvideos", "xvideos.com", ("video.abc/title", "embedframe/abc"), "abc"),
            ("spankbang", "spankbang.com", ("a2/video/title", "a2/play", "a2/embed"), "a2"),
            ("youjizz", "youjizz.com", ("videos/title-457.html", "videos/embed/457"), "457"),
            ("redgifs", "www.redgifs.com", ("watch/Sample", "ifr/sample"), "sample"),
            ("pornhub", "pornhub.com", ("view_video.php?viewkey=phAb", "embed/phAb"), "phAb"),
            ("eporner", "eporner.com", ("video-Ab1/title", "embed/Ab1"), "Ab1"),
            ("empflix", "empflix.com", ("video/123", "videos/example-123.html", "category/video123"), "123"),
            ("tnaflix", "tnaflix.com", ("videos/123", "video/example-123.html", "video123"), "123"),
        ):
            owner = source_key(f"https://{host}/{paths[0]}")
            for path in paths:
                with self.subTest(provider=provider, path=path):
                    url = f"https://{host}/{path}"
                    self.assertEqual(tracked_video(url)[0], f"{provider}:video:{key}")
                    self.assertEqual(identity(provider, url, "other"), f"{provider}:video:{key}")
                    self.assertEqual(source_key(url), owner)
                    self.assertEqual(source_identity(provider, url), ("video", key))

    def test_creator_urls_reject_credentials(self):
        with self.assertRaises(ValueError):
            source_url("https://user:secret@xhamster.com/creators/example")
        with self.assertRaises(ValueError):
            identity("eporner", "https://user:secret@eporner.com/embed/Ab1")
        for url in ("file://eporner.com/embed/Ab1", "https://other.example/embed/Ab1",
                    "https://eporner.com:9999/embed/Ab1", "https://evil\\.eporner.com/embed/Ab1"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                identity("eporner", url)

    async def test_redgifs_scan_skips_stills_and_checks_native_summary(self):
        from unittest.mock import Mock

        from redgifs_api import Image

        route = route_url("https://redgifs.com/users/example")
        stream = Stream("exhausted")
        video = SimpleNamespace(url="https://redgifs.com/watch/Example", video_id="example")
        stream.values = iter([Mock(spec=Image), video])
        target = SimpleNamespace(videos=Mock(return_value=stream), items=Mock())
        self.assertEqual([v async for _, v in discover(target, route)], [video])
        target.items.assert_not_called()
        self.assertTrue(stream.closed)
        stream = Stream("limit_reached")
        stream.values = iter([Mock(spec=Image)])
        with self.assertRaisesRegex(ValueError, "incomplete"):
            async for _ in discover(SimpleNamespace(items=lambda **kw: stream), route):
                self.fail("A still image entered the video queue")
