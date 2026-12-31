"""Queue persistence contains recoverable metadata, never native sessions."""
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from src.shared.download_recovery import (
    discard_changed_hls_quality,
    has_range_validator,
    queue_record,
    read_queue,
    write_queue,
)
from src.shared.media import VideoObject


class QueueRecoveryTests(unittest.TestCase):
    def test_changed_quality_discards_incompatible_segments_but_matching_quality_reuses_them(self):
        with tempfile.TemporaryDirectory() as directory:
            checkpoint = Path(directory) / "checkpoint"
            checkpoint.write_text(json.dumps({"quality": "1080"}))
            segments = Path(directory) / "segments"
            segments.mkdir()
            (segments / "0.ts").write_bytes(b"explicit checkpoint fixture")
            self.assertFalse(discard_changed_hls_quality(checkpoint, segments, "1080"))
            self.assertFalse(discard_changed_hls_quality(checkpoint, segments, "1080p"))
            self.assertTrue(checkpoint.is_file())
            self.assertTrue(discard_changed_hls_quality(checkpoint, segments, "720"))
            self.assertFalse(checkpoint.exists())
            self.assertFalse(segments.exists())

    def video(self, path):
        return VideoObject(url="https://www.pornhub.com/view_video.php?viewkey=abc123", title="日本語 / title | name",
                           author="Author", length=2, tags=["test"], thumbnail_url="https://images.invalid/private",
                           video_id="abc123", publish_date=datetime(2026, 10, 27, tzinfo=timezone.utc),
                           qualities=[240, 720], status="downloading", identifier="a" * 32, output_path=path,
                           selected_quality="240", source_video=object(), thumbnail_data=b"synthetic-thumbnail-secret")

    def test_only_explicitly_unstarted_rows_reopen_ready(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "queue.json"
            video = self.video(Path(directory) / "movie.mp4")
            for status, progress, expected in (("pending", 0, "pending"), ("cancelled", 0, "cancelled"),
                                               ("pending", 5, "cancelled"), ("downloading", 10, "cancelled")):
                write_queue(path, [queue_record(video, progress, status=status)])
                restored, _ = read_queue(path)[0]
                self.assertEqual(restored.status, expected)

    def test_round_trip_keeps_job_and_path_but_restores_paused_without_a_session(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "queue.json"
            video = self.video(Path(directory) / "movie.mp4")
            write_queue(path, [queue_record(video, 42)])
            restored, progress = read_queue(path)[0]
            self.assertEqual(restored.identifier, video.identifier)
            self.assertEqual(restored.output_path, (path.parent / "movie.mp4").resolve())
            self.assertEqual(restored.publish_date, video.publish_date)
            self.assertEqual(restored.title, video.title)
            self.assertEqual(restored.selected_quality, "240")
            self.assertEqual(restored.status, "cancelled")
            self.assertEqual(progress, 42)
            self.assertIsNone(restored.source_video)
            self.assertIsNone(restored.thumbnail_data)
            serialized = path.read_text(encoding="utf-8")
            self.assertNotIn(video.thumbnail_url, serialized)
            self.assertNotIn("synthetic-thumbnail-secret", serialized)
            self.assertTrue({"thumbnail_url", "thumbnail_data", "source_video"}.isdisjoint(json.loads(serialized)["rows"][0]))
            self.assertEqual(list(Path(directory).glob(".queue-*")), [])
            write_queue(path, [])
            self.assertEqual(read_queue(path), [])

    def test_corrupt_or_unsafe_identifiers_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "queue.json"
            record = queue_record(self.video(Path(directory) / "movie.mp4"))
            for rows in ([record | {"identifier": "../outside"}], [record, record]):
                write_queue(path, rows)
                with self.assertRaises(ValueError):
                    read_queue(path)
            path.write_text("{broken")
            with self.assertRaises(json.JSONDecodeError):
                read_queue(path)
            path.write_text("[]")
            with self.assertRaises(ValueError):
                read_queue(path)

    def test_bad_optional_fields_do_not_prevent_later_recovery(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "queue.json"
            row = queue_record(self.video(path.parent / "movie.mp4"))
            broken = [{"is_hls": "false"}, {"missing_segments": [True]}, {"file_fingerprint": "bad"}]
            write_queue(path, [row | fields for fields in broken] + [row])
            rejected = []
            self.assertEqual(len(read_queue(path, rejected=rejected)), 1)
            self.assertEqual(rejected, [1, 2, 3])

    def test_only_usable_http_validators_reuse_a_signed_url(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state"
            for fields, expected in (({"etag": '"abc"'}, True), ({"etag": 'W/"abc"'}, False),
                                     ({"last_modified": True}, False), ({"etag": '"abc\n"'}, False),
                                     ({"last_modified": "Tue, 15 Dec 2026 08:00:00 GMT"}, True)):
                path.write_text(json.dumps(fields))
                self.assertEqual(has_range_validator(path), expected)
