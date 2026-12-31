"""Qt-free media models shared by the graphical and terminal frontends."""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from functools import cached_property
from pathlib import Path

from .library_metadata import LibraryMetadata

try:
    from base_api.modules.static_functions import normalize_quality
except ImportError:  # Keep configuration/self-test imports dependency-light.
    def normalize_quality(value: str | int) -> int:
        text = str(value).strip().casefold().removesuffix("p")
        return int(text)


FREE_MAXIMUM_QUALITY = 720
PREMIUM_QUALITY_NAMES = {
    "best", "half", "4k", "uhd", "2k", "qhd", "fullhd", "fhd",
}


def xfreehd_quality(quality: str | int) -> str:
    """Translate UI resolutions to the provider's documented SD/HD names."""
    text = str(quality).strip().casefold()
    if text in {"sd", "worst"}:
        return "sd"
    if text in {"hd", "best", "half"}:
        return "hd"
    return "hd" if normalize_quality(quality) >= 720 else "sd"


def quality_requires_premium(quality: str | int) -> bool:
    """Return whether *quality* is restricted to licensed installations."""
    if str(quality).strip().casefold() in PREMIUM_QUALITY_NAMES:
        return True
    try:
        return int(normalize_quality(quality)) > FREE_MAXIMUM_QUALITY
    except (TypeError, ValueError):
        return False


def select_allowed_quality(
    preferred_quality: str | int,
    available_qualities: list[str | int],
    has_premium: bool,
) -> str:
    """Select the requested quality or the highest permitted concrete stream."""
    available = [str(quality) for quality in available_qualities]
    preferred = str(preferred_quality or "").strip().casefold()
    allowed = available if has_premium else [
        quality for quality in available if not quality_requires_premium(quality)
    ]
    if not allowed:
        return ""

    def rank(quality: str) -> tuple[int, int]:
        try:
            return 1, int(normalize_quality(quality))
        except (TypeError, ValueError):
            return 0, 0

    if preferred in allowed:
        return preferred
    requested = rank(preferred)
    if requested[0]:
        for quality in allowed:
            if rank(quality) == requested:
                return quality

    if preferred in {"worst", "half"}:
        ordered = sorted(allowed, key=rank)
        return ordered[0 if preferred == "worst" else len(ordered) // 2]
    return max(allowed, key=rank)


@dataclass(frozen=True)
class VideoFilters:
    """Immutable selection with one reusable matcher per lookup."""

    duration_minimum: int | None = None
    duration_maximum: int | None = None
    author_regex: str | None = None
    tags_regex: str | None = None
    title_regex: str | None = None
    quality_minimum: str | None = None
    quality_maximum: str | None = None
    published_before: str | None = None
    published_after: str | None = None
    start_index: int = 0
    end_index: int = 0

    @property
    def needs_metadata(self) -> bool:
        # Listing durations may be rounded and names truncated. Apply the same
        # provider values as before whenever an actual field affects inclusion.
        return (self.duration_minimum is not None or self.duration_maximum is not None
                or any((self.author_regex, self.tags_regex, self.title_regex,
                        self.quality_minimum, self.quality_maximum, self.published_before, self.published_after)))

    @staticmethod
    def quality_value(value: str | int) -> int:
        return 2160 if str(value).strip().casefold() == "4k" else normalize_quality(value)

    @staticmethod
    def compile_pattern(label: str, value: str) -> re.Pattern[str]:
        try:
            return re.compile(value, re.IGNORECASE)
        except (re.error, ValueError, OverflowError, RecursionError, TypeError) as error:
            raise ValueError(f"{label} regex is invalid: {error}") from error

    def validate(self) -> None:
        # Validate before contacting the provider, reusing the prepared predicate later.
        _ = self.matches

    @cached_property
    def matches(self) -> Callable[[VideoObject], bool]:
        """Validate the scope and prepare a reusable predicate for one lookup."""
        title = self.compile_pattern("Title", self.title_regex) if self.title_regex else None
        author = self.compile_pattern("Author", self.author_regex) if self.author_regex else None
        tags = self.compile_pattern("Tags", self.tags_regex) if self.tags_regex else None
        min_length, max_length = self.duration_minimum, self.duration_maximum
        min_quality = self.quality_value(self.quality_minimum) if self.quality_minimum else None
        max_quality = self.quality_value(self.quality_maximum) if self.quality_maximum else None
        for label, minimum, maximum in (("Duration", min_length, max_length), ("Quality", min_quality, max_quality)):
            if (minimum is not None and minimum < 0) or (maximum is not None and maximum < 0):
                raise ValueError(f"{label} limits must not be negative.")
            if minimum is not None and maximum is not None and minimum > maximum:
                raise ValueError(f"{label} minimum must not exceed maximum.")
        after = datetime.fromisoformat(self.published_after).date() if self.published_after else None
        before = datetime.fromisoformat(self.published_before).date() if self.published_before else None
        if after is not None and before is not None and after > before:
            raise ValueError("The publication date 'after' must not exceed 'before'.")
        if self.start_index < 0 or self.end_index < 0:
            raise ValueError("Start and End must not be negative.")
        if self.end_index and max(1, self.start_index) > self.end_index:
            raise ValueError("Start must not exceed End. Use 0 for no End limit.")

        def matches(video: VideoObject) -> bool:
            if min_length is not None and (video.length is None or video.length < min_length):
                return False
            if max_length is not None and (video.length is None or video.length > max_length):
                return False
            if author and not author.search(video.author):
                return False
            if title and not title.search(video.title):
                return False
            if tags and not any(tags.search(tag) for tag in video.tags or ()):
                return False
            if min_quality is not None or max_quality is not None:
                highest = 0
                for quality in video.qualities or ():
                    try:
                        highest = max(highest, self.quality_value(quality))
                    except (TypeError, ValueError):
                        continue
                if not highest:
                    return False
                if min_quality is not None and highest < min_quality:
                    return False
                if max_quality is not None and highest > max_quality:
                    return False
            if after or before:
                if video.publish_date is None:
                    return False
                day = video.publish_date.date()
                if (after and day < after) or (before and day > before):
                    return False
            return True

        return matches


@dataclass(slots=True)
class VideoObject:
    url: str
    title: str
    author: str
    length: int | None  # Rounded minutes, as returned by parse_length().
    tags: list[str] | None
    thumbnail_url: str
    video_id: str
    publish_date: datetime | None
    qualities: list[int]
    status: str
    identifier: str | None = None
    output_path: Path | None = None
    index: int | None = None
    selected_quality: str | None = None
    source_video: object | None = None
    origin_iterator_url: str | None = None
    origin_iterator_name: str | None = None
    is_hls: bool | None = None
    missing_segments: list[int] | None = None
    is_from_account: bool = False
    provider_restricted: bool = False
    thumbnail_data: bytes | None = None
    library_metadata: LibraryMetadata | None = None
    export_destination: str | None = None
    sha256: str = ""
    file_fingerprint: dict | None = None
    # Keep the original naming choices until a public listing row has been
    # resolved. An empty set of verified qualities is a different state.
    pending_template: str | None = None
    pending_directory: str | None = None


