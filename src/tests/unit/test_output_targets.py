"""Filesystem regressions for shared destinations, identity and resume decisions."""
import asyncio
import hashlib
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from src.cli.download_state import DownloadController, PausedStore, get_resume_paths
from src.cli.downloads import download_gallery, download_video
from src.cli.output import OutputTargets, output_path_for
from src.cli.settings import CliSettings
from src.shared.download_options import video_file_path
from src.shared.download_recovery import prepare_public_checkpoint
from src.shared.library_export import ExportOptions, export_library_bundle, export_paths
from src.shared.library_metadata import LibraryMetadata
from src.shared.media import VideoObject
from src.shared.output_targets import finish_unremuxed, record_video, source_key


def media(key, title="Clip"):
    url = f"https://www.xvideos.com/video.{key}/title"
    video = VideoObject(url, title, "Example", 1, [], "", key, None, [720], "pending")
    video.library_metadata = LibraryMetadata("xvideos", "video", key, url, title)
    return video


class DestinationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.private = self.root / "private"
        self.enterContext(patch("src.shared.output_targets.shared_data_dir", return_value=self.private))
        self.enterContext(patch("src.cli.download_state.data_dir", return_value=self.private))
        self.settings = CliSettings(output_path=str(self.root), write_metadata=False)

    def test_unremuxed_output_never_replaces_a_sibling_and_keeps_real_mp4(self):
        existing = self.root / "Clip.ts"
        existing.write_bytes(b"unrelated")
        item = media("abc")
        with patch("src.shared.ffmpeg.has_ffmpeg", return_value=False):
            path = output_path_for(item, self.settings)
            self.assertEqual(path.name, "Clip (2).mp4")
            path.write_bytes(b"\0\0\0\x18ftypisom" + bytes(1024))
            self.assertEqual(finish_unremuxed(path), path)
            path.write_bytes((Path(__file__).parents[1] / "fixtures/ffmpeg/sample.ts").read_bytes())
            late = path.with_suffix(".ts")
            late.write_bytes(b"appeared during transfer")
            with self.assertRaises(FileExistsError):
                finish_unremuxed(path)
            self.assertEqual(late.read_bytes(), b"appeared during transfer")
            late.unlink()
            stream = finish_unremuxed(path)
            record_video(stream, source_key(item.url))
            self.assertEqual(output_path_for(item, self.settings), stream)
            stream.write_bytes(b"changed")
            self.assertEqual(output_path_for(item, self.settings).name, "Clip (3).mp4")
        self.assertEqual(existing.read_bytes(), b"unrelated")

    def test_raw_mp4_does_not_reserve_transport_stream_name(self):
        (self.root / "Clip.ts").write_bytes(b"unrelated")
        item = media("abc")
        item.source_video = type("Video", (), {"__module__": "eporner_api"})()
        with patch("src.shared.ffmpeg.has_ffmpeg", return_value=False):
            self.assertEqual(output_path_for(item, self.settings).name, "Clip.mp4")

    async def test_repeat_batch_in_reverse_reuses_correct_files_even_with_renamed_urls(self):
        first, second = media("abc"), media("def")
        targets = OutputTargets()
        for item in (first, second):
            async def transfer(configuration, **kwargs):
                configuration.path.write_text(item.video_id)
                return True
            source = type("Source", (), {"__module__": "eporner_api.api"})()
            source.url = item.url
            source.download = AsyncMock(side_effect=transfer)
            item.source_video = source
            path = targets.video(item, self.settings, False)
            outcome = await download_video(source, path, "720", self.settings, has_premium=False,
                                           metadata=item, destination_ready=True, available_qualities=[720])
            self.assertEqual(outcome.status, "completed")
        self.assertEqual((self.root / "Clip (2).mp4").read_text(), "def")
        second.url = "https://xvideos.com/video.def/renamed?token=private"
        for item in (second, first):
            self.assertEqual(output_path_for(item, self.settings).read_text(), item.video_id)
        repeated = OutputTargets()
        for item in (second, first):
            path = repeated.video(item, self.settings, False)
            self.assertEqual(path.read_text(), item.video_id)
            outcome = await download_video(item.source_video, path, "720", self.settings, has_premium=False,
                                           metadata=item, destination_ready=True, available_qualities=[720])
            self.assertTrue(outcome.skipped)
            assert item.source_video is not None
            item.source_video.download.assert_awaited_once()
        for record in (self.private / "output-owners").glob("*/*"):
            self.assertNotIn("xvideos", record.read_text())
            self.assertNotIn("Clip", record.read_text())

    async def test_old_embed_owner_is_reusable_but_still_checks_the_file(self):
        item = media("123")
        item.url = "https://www.youporn.com/watch/123/"
        base = output_path_for(item, self.settings)
        base.write_bytes(b"existing")
        record_video(base, hashlib.sha256(b"youporn:video:/embed/123").hexdigest())
        self.assertEqual(output_path_for(item, self.settings), base)
        source = SimpleNamespace(url=item.url)
        result = await download_video(source, base, "720", self.settings, has_premium=False, metadata=item,
                                      destination_ready=True, available_qualities=[720])
        self.assertTrue(result.skipped)
        item.url = "https://www.youporn.com/watch/124/"
        self.assertNotEqual(output_path_for(item, self.settings), base)
        item.url = "https://www.youporn.com/embed/123/"
        base.write_bytes(b"manually changed")
        self.assertNotEqual(output_path_for(item, self.settings), base)

    def test_modified_file_and_unregistered_numbered_siblings_are_preserved(self):
        item = media("abc")
        base = output_path_for(item, self.settings)
        base.write_bytes(b"original")
        record_video(base, source_key(item.url))
        base.write_bytes(b"edited by user")
        (self.root / "Clip (2).mp4").write_bytes(b"other")
        self.assertEqual(output_path_for(item, self.settings).name, "Clip (3).mp4")

    def test_resume_state_precedes_scene_layout(self):
        item = media("abc")
        base = output_path_for(item, self.settings)
        self.settings.metadata_export = "jellyfin"
        self.settings.metadata_layout = "scene-folder"
        self.assertNotEqual(output_path_for(item, self.settings, premium=True), base)
        checkpoint, _ = get_resume_paths(base)
        checkpoint.parent.mkdir(parents=True)
        for marker in (checkpoint, Path(f"{base}.raw-state.json")):
            marker.write_text("{}")
            self.assertEqual(output_path_for(item, self.settings, premium=True), base)
            marker.unlink()
        PausedStore().add(item.url, base, "Saved", "720")
        self.assertEqual(output_path_for(item, self.settings, premium=True), base)

    def test_jellyfin_sidecars_are_reserved_as_a_group(self):
        self.settings.metadata_export = "jellyfin"
        targets = OutputTargets()
        first = targets.video(media("abc", "Clip.mp4"), self.settings, True)
        second = targets.video(media("def", "Clip.mkv"), self.settings, True)
        self.assertEqual(second.name, "Clip (2).mkv")
        self.assertTrue(set(export_paths(first, "alongside")).isdisjoint(export_paths(second, "alongside")))
        with self.assertRaises(ValueError):
            targets.reserve(self.root / "Clip-poster.jpg", exact=True)
        with self.assertRaises(ValueError):
            targets.reserve(self.root / "Clip.mkv", exact=True, layout="alongside")
        self.settings.metadata_layout = "scene-folder"
        targets.video(media("abc"), self.settings, True)
        with self.assertRaises(ValueError):
            targets.video(media("abc"), self.settings, True)

    def test_scene_folder_cannot_resolve_a_shared_poster_conflict_by_renaming(self):
        targets = OutputTargets()
        targets.reserve(self.root / "poster.jpg", job="artwork")
        with self.assertRaises(ValueError):
            targets.reserve(self.root / "movie.mp4", layout="scene-folder")
        targets.release("artwork")
        self.assertEqual(targets.reserve(self.root / "movie.mp4", layout="scene-folder"), self.root / "movie.mp4")

    def test_duplicate_job_cannot_orphan_an_earlier_reservation(self):
        targets = OutputTargets()
        path = self.root / "movie.mp4"
        targets.reserve(path, job="one", layout="alongside")
        with self.assertRaises(ValueError):
            targets.reserve(self.root / "other.mp4", job="one")
        targets.release("one")
        self.assertEqual(targets.reserve(path, exact=True, layout="alongside"), path)

    def test_invalid_metadata_destination_is_never_adopted(self):
        path = self.root / "movie.mp4"
        path.write_bytes(b"existing")
        (self.root / "movie.nfo").mkdir()
        self.assertEqual(OutputTargets().reserve(path, layout="alongside"), self.root / "movie (2).mp4")
        with self.assertRaises(ValueError):
            OutputTargets().reserve(path, layout="alongside", exact=True)

    def test_old_short_path_owner_does_not_authorize_full_length_video(self):
        item = media("123")
        item.url = "https://pornhub.com/shorties/123"
        base = output_path_for(item, self.settings)
        base.write_bytes(b"existing")
        record_video(base, hashlib.sha256(b"pornhub:video:/short/123").hexdigest())
        self.assertEqual(output_path_for(item, self.settings), base)
        item.url = "https://pornhub.com/embed/123"
        self.assertNotEqual(output_path_for(item, self.settings), base)

    async def test_exported_library_without_local_records_preserves_the_original_owner(self):
        item = media("abc")
        self.settings.metadata_export = "jellyfin"
        base = self.root / "Clip.mp4"
        base.write_bytes(b"saved movie")
        await export_library_bundle(base, item.library_metadata, ExportOptions("jellyfin"), premium=True)
        self.assertEqual(output_path_for(item, self.settings, premium=True), base)
        other = output_path_for(media("def"), self.settings, premium=True)
        self.assertEqual(other.name, "Clip (2).mp4")

    def test_existing_long_checkpoint_uses_the_legacy_path(self):
        item = media("abc", "x" * 234)
        original = self.root / (item.title + ".mp4")
        self.assertNotEqual(output_path_for(item, self.settings), original)
        checkpoint, _ = get_resume_paths(original)
        checkpoint.parent.mkdir(parents=True)
        checkpoint.write_text("{}")
        self.assertEqual(output_path_for(item, self.settings), original)

    async def test_parallel_reservations_cannot_duplicate_a_name(self):
        targets = OutputTargets()
        results = await asyncio.gather(*(asyncio.to_thread(targets.reserve, self.root / "Clip.mp4")
                                         for _ in range(40)))
        self.assertEqual(len(set(results)), 40)
        self.assertIn(self.root / "Clip (40).mp4", results)

    def test_checkpoint_temporary_files_and_quarantine_fit_long_unicode_names(self):
        targets = OutputTargets()
        for title in ("x" * 240, "映画" * 150):
            item = media("abc", title)
            for _ in range(2):
                path = targets.video(item, self.settings, False)
                self.assertEqual(video_file_path(path), path)
                path.write_bytes(b"partial")
                raw = Path(f"{path}.raw-state.json")
                temp = Path(f"{raw}.tmp")
                self.assertLessEqual(len(temp.name.encode()), 255)
                temp.write_text("{}")
                temp.replace(raw)
                checkpoint, segments = get_resume_paths(path)
                prepare_public_checkpoint(path, checkpoint, segments, item.url, "720")
                self.assertFalse(raw.exists())
                self.assertFalse(path.exists())
        states = list(self.root.glob("*.raw-state.json.unverified-*"))
        self.assertEqual(len(states), 4)
        for state in states:
            matching = state.with_name(state.name.replace(".raw-state.json.unverified-", ".unverified-"))
            self.assertEqual(matching.read_bytes(), b"partial")

    async def test_album_reuse_requires_matching_identity_and_preserves_legacy_folder(self):
        original = self.root / "Gallery"
        original.mkdir()
        (original / "0001.jpg").write_bytes(b"\xff\xd8\xfflegacy")
        for index in (1, 2, 2, 1):
            content = b"\xff\xd8\xff" + bytes([index])
            url = f"https://xfreehd.com/album/{index}/title"
            fetch = AsyncMock(return_value=content)
            album = SimpleNamespace(title="Gallery", url=url, core=SimpleNamespace(fetch_bytes=fetch),
                                    get_all_images=AsyncMock(return_value=["https://example.test/image.jpg"]))
            expected = self.root / f"Gallery ({index + 1})"
            previously_saved = expected.exists()
            result = await download_gallery(album, self.root)
            self.assertEqual(result.path, expected)
            self.assertEqual(fetch.await_count, 0 if previously_saved else 1)
            assert result.path is not None
            self.assertEqual((result.path / "0001.jpg").read_bytes(), content)
        self.assertEqual((original / "0001.jpg").read_bytes(), b"\xff\xd8\xfflegacy")

    async def test_gallery_resume_rejects_another_owner(self):
        album = SimpleNamespace(title="Gallery", url="https://xfreehd.com/album/1/title",
                                core=SimpleNamespace(fetch_bytes=AsyncMock(return_value=b"\xff\xd8\xffone")),
                                get_all_images=AsyncMock(return_value=["https://example.test/image.jpg"]))
        result = await download_gallery(album, self.root)
        album.url = "https://xfreehd.com/album/2/title"
        with self.assertRaises(ValueError):
            await download_gallery(album, self.root, resume_target=result.path,
                                   controller=DownloadController(url=album.url, state_directory=self.private))
        self.assertEqual(album.core.fetch_bytes.await_count, 1)
