"""Focused tests for provider date and duration normalization."""

import unittest
from datetime import timezone

from src.shared.provider_parsing import parse_duration_seconds, parse_length, parse_publish_date


class DurationParsingTests(unittest.TestCase):
    def test_common_duration_formats(self):
        self.assertEqual(parse_length("16:19"), 16)
        self.assertEqual(parse_length("1h 2m 3s"), 62)
        self.assertEqual(parse_length("PT11M42S"), 12)

    def test_provider_numeric_units(self):
        for raw in (120, 120.0, "120", " 120.0 "):
            with self.subTest(raw=raw):
                self.assertEqual(parse_length(raw, video_source="PornHub"), 2)
                self.assertEqual(parse_length(raw, video_source="xnxx"), 120)
        self.assertEqual(parse_length("12.5", video_source="eporner"), 1)
        self.assertEqual(parse_length("12.5"), 12)

    def test_youporn_seconds_and_formatted_duration(self):
        # YouPorn's video_duration field contains seconds, while the HTML
        # fallback can contain a clock-formatted duration.
        self.assertEqual(parse_length("570", video_source="youporn"), 10)
        self.assertEqual(parse_length(570, video_source="youporn"), 10)
        self.assertEqual(parse_length("9:30", video_source="youporn"), 10)

    def test_missing_duration(self):
        self.assertIsNone(parse_length(None))
        self.assertIsNone(parse_length("not available"))
        for raw in (True, float("nan"), float("inf")):
            self.assertIsNone(parse_length(raw, video_source="pornhub"))

    def test_display_and_export_share_validated_times(self):
        for raw in ("01:02:03", "62:03", "PT1H2M3S", "1h2m3s", "62 minutes 3 seconds"):
            with self.subTest(raw=raw):
                self.assertEqual(parse_length(raw), 62)
                self.assertEqual(parse_duration_seconds(raw, precise=True), 3723)
        self.assertEqual(parse_duration_seconds("PT1.5M", precise=True), 90)
        self.assertIsNone(parse_duration_seconds("12 min", precise=True))
        self.assertEqual(parse_length("12 min"), 12)

    def test_invalid_times_do_not_become_filter_or_export_values(self):
        for raw in (-12, "-1 min", "12:60", "1:60:00", "PT", "1:2:3:4", "1 min junk",
                    "9" * 5000 + ":30", "1.5 minutes ago", "²:00"):
            with self.subTest(raw=raw):
                self.assertIsNone(parse_length(raw))
                self.assertIsNone(parse_duration_seconds(raw, precise=True))


class PublishDateParsingTests(unittest.TestCase):
    def test_out_of_range_dates_are_optional(self):
        for raw in (False, "9" * 5000 + " days ago", "999999 months ago", "0001-01-01T00:00:00+05:00"):
            self.assertIsNone(parse_publish_date(raw))
        self.assertIsNotNone(parse_publish_date("1 month ago"))
        self.assertIsNotNone(parse_publish_date("2 weeks ago"))

    def test_iso_date_is_normalized_to_utc(self):
        parsed = parse_publish_date("2026-09-19T12:30:00+02:00")

        assert parsed is not None
        self.assertEqual(parsed.tzinfo, timezone.utc)
        self.assertEqual(parsed.hour, 10)

    def test_human_readable_and_missing_dates(self):
        parsed = parse_publish_date("Published on September 17, 2024")
        assert parsed is not None
        self.assertEqual(parsed.date().isoformat(), "2024-09-17")
        self.assertIsNone(parse_publish_date("N/A"))


if __name__ == "__main__":
    unittest.main()
