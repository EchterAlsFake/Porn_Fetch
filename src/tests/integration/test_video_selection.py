"""Contracts between editor drafts, QSettings and the production preparation loop."""
import asyncio
import json
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from PySide6.QtCore import QSettings

from src.backend.config import SettingsManager
from src.backend.video_processor import ProcessVideos
from src.shared.media import VideoFilters, VideoObject
from src.shared.provider_parsing import parse_length
from src.shared.video_selection import compile_selection, from_filters

VIDEO = VideoObject(url="fixture", title="Reise", author="Studio", length=5,
                    tags=["Reise", "Europa"], thumbnail_url="", video_id="1",
                    publish_date=datetime.fromisoformat("2025-03-30T23:59:59-08:00"),
                    qualities=[1080, 2160], status="pending")


class VideoSelectionTests(unittest.TestCase):
    def setUp(self):
        self.manager = Mock()
        self.processor = ProcessVideos(None, "$title", VideoFilters(), self.manager, False, asyncio.Event())

    def accepts(self, draft, video):
        result = compile_selection(draft)
        self.assertEqual(result["errors"], {})
        return self.processor.process_filter(VideoFilters(**result["filters"]), video)

    def test_literal_matching_uses_the_production_engine(self):
        literal = ".+(|?[Ä"
        for field in ("title", "author", "tags"):
            for op, expected in (("contains", [True, True, True, True]),
                                 ("starts", [True, False, True, False]),
                                 ("ends", [True, True, False, False]),
                                 ("exact", [True, False, False, False])):
                draft = {field: {"op": op, "literal": literal}}
                for value, matches in zip((literal.lower(), "x" + literal, literal + "x",
                                           "x" + literal + "x"), expected):
                    with self.subTest(field=field, op=op, value=value):
                        video = replace(VIDEO, **{field: ["other", value] if field == "tags" else value})
                        self.assertEqual(self.accepts(draft, video), matches)
        self.assertFalse(self.accepts({"tags": {"op": "regex", "regex": "reise.*europa"}}, VIDEO))

    def test_combined_bounds_and_unknown_metadata(self):
        self.assertTrue(self.accepts({}, replace(VIDEO, length=None, tags=None, publish_date=None, qualities=[])))
        self.assertEqual(parse_length("300", "eporner"), 5)
        draft = from_filters({"duration_minimum": 5, "duration_maximum": 5,
                              "published_after": "2025-03-30", "published_before": "2025-03-30",
                              "title_regex": "^reise$", "author_regex": "STUDIO", "tags_regex": "europ",
                              "quality_minimum": "4k", "quality_maximum": "4k"})
        self.assertTrue(self.accepts(draft, VIDEO))
        for key, value in (("length", 4), ("length", 6), ("length", None), ("author", ""),
                           ("tags", []), ("qualities", []), ("publish_date", None)):
            self.assertFalse(self.accepts(draft, replace(VIDEO, **{key: value})))
        self.assertFalse(self.accepts(from_filters({"quality_maximum": "1080p"}), VIDEO))
        self.assertFalse(self.accepts({"duration": {"op": "max", "hi": "0"}}, VIDEO))

    def test_invalid_bounds_and_incomplete_rows(self):
        for field, row in (("title", {"op": "regex", "regex": "["}),
                           ("title", {"op": "contains", "literal": ""}),
                           ("duration", {"op": "between", "lo": "0", "hi": ""}),
                           ("duration", {"op": "min", "lo": "1.5"}),
                           ("quality", {"op": "between", "lo": "4k", "hi": "720p"}),
                           ("date", {"op": "min", "lo": "2025-02-29"}),
                           ("date", {"op": "between", "lo": "2024-02-29", "hi": "2023-02-28"}),
                           ("scope", {"op": "between", "lo": "1000001"}),
                           ("scope", {"op": "between", "lo": "5", "hi": "4"})):
            with self.subTest(field=field, row=row):
                self.assertIn(field, compile_selection({field: row})["errors"])

    def test_persistence_regex_drafts_and_explicit_removal(self):
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "settings.ini")
            def reopen():
                return SettingsManager(QSettings(path, QSettings.IniFormat))

            settings = reopen()
            self.assertEqual(settings.video_selection(), {})
            pattern = r" (?i:École)\s+\\ "
            wire = {"title_regex": pattern, "start_index": 0, "end_index": 50}
            settings._settings.setValue("VideoSelection/v1", json.dumps(wire))
            rows = settings.video_selection()
            self.assertEqual(rows["title"], {"op": "regex", "regex": pattern})
            self.assertEqual(compile_selection(rows)["filters"]["title_regex"], pattern)
            rows["title"].update(op="exact", literal="Reise+")
            applied = settings.edit_video_selection(rows)
            self.assertFalse(applied["errors"])
            invalid = dict(rows, title={"op": "regex", "regex": "["})
            self.assertTrue(settings.edit_video_selection(invalid)["errors"])
            settings.sync()
            saved = reopen().video_selection()
            self.assertEqual(saved, rows)
            self.assertEqual(saved["title"]["regex"], pattern)
            del saved["title"]
            self.assertEqual(settings.edit_video_selection(saved)["filters"], {"end_index": 50})

    def test_original_positions_are_scoped_before_extraction_and_matching(self):
        async def sources():
            for value in ("A", "B", "C", "D"):
                yield value

        self.processor.iterator = sources()
        self.processor.result_limit = 10
        self.processor.video_filters = VideoFilters(start_index=2, end_index=3, title_regex="A|C|D")
        async def load(value):
            return None, replace(VIDEO, title=value)

        with patch.object(self.processor, "process_single_video", AsyncMock(side_effect=load)) as metadata, \
             patch("src.backend.video_processor.app_settings", processing_delay=0, mappings_quality={0: "best"}, quality=0):
            asyncio.run(self.processor.start_processing())
        self.assertEqual([call.args[0] for call in metadata.await_args_list], ["B", "C"])
        self.manager.add_video.assert_called_once()
        queued = self.manager.add_video.call_args.args[0]
        self.assertEqual((queued.title, queued.index), ("C", 3))
