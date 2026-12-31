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
    def accepts(self, draft, video):
        result = compile_selection(draft)
        self.assertEqual(result["errors"], {})
        return VideoFilters(**result["filters"]).matches(video)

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

    def test_validated_matcher_is_reused_and_rebuilt_for_edited_filters(self):
        filters = VideoFilters(title_regex="reise", published_before="2025-03-30", quality_minimum="4k")
        filters.validate()
        matcher = filters.matches
        self.assertTrue(matcher(VIDEO))
        self.assertIs(filters.matches, matcher)
        self.assertFalse(replace(filters, title_regex="another").matches(VIDEO))

    def test_legacy_resolution_and_scope_round_trip_without_losing_other_filters(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        settings = SettingsManager(QSettings(str(Path(directory) / "settings.ini"), QSettings.IniFormat))
        wire = {"quality_minimum": 250, "quality_maximum": "540p", "start_index": "0",
                "end_index": "8", "duration_minimum": 0, "title_regex": "Reise"}
        settings._settings.setValue("VideoSelection/v1", json.dumps(wire))
        rows = settings.video_selection()
        self.assertEqual(rows["quality"], {"op": "between", "lo": "250p", "hi": "540p"})
        for label in ("250p", "540p", "4k"):
            self.assertIn(label, settings.selection_qualities)
        self.assertEqual(compile_selection(rows)["filters"],
                         {"quality_minimum": "250p", "quality_maximum": "540p", "end_index": 8,
                          "duration_minimum": 0, "title_regex": "Reise"})

    def test_malformed_drafts_produce_field_errors_without_partial_filters(self):
        self.assertTrue(compile_selection(None)["errors"])
        draft = from_filters({"quality_minimum": "best", "published_before": 42, "title_regex": "Reise"})
        draft.update(tags=None, duration={"op": "min", "lo": 1}, author={"op": "regex", "regex": "a{99999999999}"})
        self.assertEqual(compile_selection(draft), {"filters": {}, "errors": {
            "quality": "quality", "date": "date", "tags": "invalid", "duration": "invalid", "author": "regex",
        }})
        with self.assertRaisesRegex(ValueError, "Author regex"):
            VideoFilters(author_regex="a{99999999999}").validate()

    def test_bad_saved_regex_remains_editable_without_disabling_other_filters(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        settings = SettingsManager(QSettings(str(Path(directory) / "settings.ini"), QSettings.IniFormat))
        stored = json.dumps({"title_regex": "[", "duration_minimum": 0, "tags": 3})
        settings._settings.setValue("VideoSelection/v1", stored)
        draft = settings.video_selection()
        self.assertEqual(set(draft), {"title", "duration"})
        self.assertEqual(settings.edit_video_selection(draft), {"filters": {}, "errors": {"title": "regex"}})
        self.assertEqual(settings._settings.value("VideoSelection/v1"), stored)
        draft["title"]["regex"] = "Reise"
        self.assertEqual(settings.edit_video_selection(draft)["filters"], {"title_regex": "Reise", "duration_minimum": 0})

    def test_unknown_resolutions_do_not_abort_a_lookup_or_match_a_maximum(self):
        filters = VideoFilters(quality_maximum="720p")
        self.assertFalse(filters.matches(replace(VIDEO, qualities=[0])))
        self.assertTrue(filters.matches(replace(VIDEO, qualities=[0, 540])))
        self.assertFalse(filters.matches(replace(VIDEO, qualities=[0, 540, 1080])))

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

        manager = Mock()
        filters = VideoFilters(start_index=2, end_index=3, title_regex="A|C|D")
        async def load(value):
            return None, replace(VIDEO, title=value)

        processor = ProcessVideos(sources(), "$title", filters, manager, asyncio.Event())
        processor.result_limit = 10
        with patch.object(processor, "process_single_video", AsyncMock(side_effect=load)) as metadata, \
             patch("src.backend.video_processor.app_settings", processing_delay=0):
            asyncio.run(processor.start_processing())
        self.assertEqual([call.args[0] for call in metadata.await_args_list], ["B", "C"])
        manager.add_video.assert_called_once()
        queued = manager.add_video.call_args.args[0]
        self.assertEqual((queued.title, queued.index), ("C", 3))
