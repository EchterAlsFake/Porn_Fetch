"""RedGIFs rendition labels mapped to measured resolutions for both frontends.

Only small MP4 metadata ranges are read, through the supplied core. Files and
resume state remain entirely owned by the shared RAW downloader.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from typing import Any

from base_api import RequestCacheKey
from base_api.modules.static_functions import choose_quality_from_list, normalize_quality_preference

from .download_transfer import check_stop
from .media_redirects import metadata_range
from .public_media import check_public_host, require_public_media

_HEADER_SIZE = 65536
_MAX_MOOV_SIZE = 2 * 1024 * 1024


class _InvalidMetadata(ValueError):
    """A malformed rendition, distinct from a network or access failure."""


def _box(data: bytes, offset: int, remaining: int):
    size = int.from_bytes(data[offset:offset + 4], "big")
    kind = data[offset + 4:offset + 8]
    header = 8
    if size == 1:
        header = 16
        size = int.from_bytes(data[offset + 8:offset + 16], "big")
    elif size == 0:
        size = remaining
    if not header <= size <= remaining:
        raise _InvalidMetadata("Invalid MP4 metadata box")
    return size, kind, header


def _children(data: bytes, wanted: bytes):
    offset = 0
    while offset + 8 <= len(data):
        size, kind, header = _box(data, offset, len(data) - offset)
        if kind == wanted:
            yield data[offset + header:offset + size]
        offset += size


def _dimensions(moov_body: bytes) -> tuple[int, int]:
    for track in _children(moov_body, b"trak"):
        for body in _children(track, b"tkhd"):
            # Version 1 has wider creation, modification and duration fields.
            if not body or body[0] not in (0, 1):
                continue
            offset = 76 if body[0] == 0 else 88
            if len(body) < offset + 8:
                continue
            width = int.from_bytes(body[offset:offset + 2], "big")
            height = int.from_bytes(body[offset + 4:offset + 6], "big")
            if width and height:
                return width, height
    raise _InvalidMetadata("MP4 has no video track dimensions")


async def _range(core: Any, url: str, start: int, end: int, total: int | None = None) -> tuple[bytes, int]:
    response = await metadata_range(core, url, start, end)
    match = re.fullmatch(r"bytes ([0-9]{1,20})-([0-9]{1,20})/([0-9]{1,20})",
                         response.headers.get("Content-Range", ""), re.I)
    if response.status_code != 206 or not match:
        raise _InvalidMetadata("RedGIFs did not return a metadata range")
    first, last, length = map(int, match.groups())
    if (first != start or last < first or last != min(end, length - 1)
            or (total is not None and total != length) or len(response.content) != last - first + 1):
        raise _InvalidMetadata("Inconsistent RedGIFs metadata range")
    return response.content, length


async def _resolution(core: Any, url: str) -> int:
    start = 0
    total = None
    for _ in range(8):
        if total is not None and start + 8 > total:
            break
        end = start + _HEADER_SIZE - 1
        data, total = await _range(core, url, start, min(end, total - 1) if total is not None else end, total)
        offset = 0
        while offset + 8 <= len(data):
            if data[offset:offset + 4] == b"\0\0\0\1" and offset + 16 > len(data):
                if start + offset + 16 > total:
                    raise _InvalidMetadata("Incomplete MP4 extended header")
                break
            size, kind, header = _box(data, offset, total - start - offset)
            if kind == b"moov":
                if size > _MAX_MOOV_SIZE:
                    raise _InvalidMetadata("RedGIFs MP4 metadata exceeds the inspection limit")
                body = data[offset + header:offset + size]
                if offset + size > len(data):
                    tail, _ = await _range(core, url, start + len(data), start + offset + size - 1, total)
                    body += tail
                return min(_dimensions(body))
            offset += size
        start += offset
    raise _InvalidMetadata("RedGIFs MP4 has no readable resolution metadata")


def _jpeg_resolution(data: bytes) -> int:
    """Read the dimensions in a JPEG start-of-frame marker."""
    if data.startswith(b"\xff\xd8"):
        offset = 2
        while offset + 9 <= len(data) and data[offset] == 0xff:
            marker = data[offset + 1]
            if marker == 0xff:
                offset += 1
                continue
            length = int.from_bytes(data[offset + 2:offset + 4], "big")
            if length < 2 or marker in {0xda, 0xd9}:
                break
            if marker in {0xc0, 0xc1, 0xc2, 0xc3} and length >= 8:
                height = int.from_bytes(data[offset + 5:offset + 7], "big")
                width = int.from_bytes(data[offset + 7:offset + 9], "big")
                if min(height, width) > 0:
                    return min(height, width)
                break
            offset += 2 + length
    raise _InvalidMetadata("RedGIFs image dimensions could not be read")


async def _measure(video, url: str) -> int:
    check_public_host(url)
    if video.media_type == 2:
        data, _ = await _range(video.core, url, 0, _HEADER_SIZE - 1)
        return _jpeg_resolution(data)
    return await _resolution(video.core, url)


async def rendition_map(video: Any) -> dict[int, str]:
    await video.load_fields("sources", "media_type")
    if not isinstance(video.sources, Mapping):
        raise _InvalidMetadata("RedGIFs has no media sources")
    # Prefer HD if the labels share a URL or measure the same resolution.
    sources = {label: url for label in ("sd", "hd")
               if isinstance(url := video.sources.get(label), str) and url.strip()}
    fingerprint = hashlib.sha256(json.dumps(sources, sort_keys=True).encode()).hexdigest()
    key = RequestCacheKey(
        method="JPEG-RENDITIONS" if video.media_type == 2 else "MP4-RENDITIONS",
        url=video.url,
        allow_redirects=True,
        params_fingerprint=fingerprint,
        body_fingerprint="",
        headers_fingerprint="",
        cookies_fingerprint="",
    )
    cached = video.core.cache.get_response(key)
    if cached is not None:
        try:
            values = json.loads(cached)
            if isinstance(values, dict) and values and all(
                re.fullmatch(r"[1-9][0-9]{0,4}", k) and isinstance(v, str) and v in sources
                for k, v in values.items()
            ):
                return {int(k): v for k, v in values.items()}
        except (ValueError, TypeError, RecursionError):
            pass
    result = {}
    failed = False
    by_url = {url: label for label, url in sources.items()}
    for url, label in by_url.items():
        try:
            resolution = await _measure(video, url)
        except _InvalidMetadata:
            failed = True
            continue
        result[resolution] = label
    if not result:
        raise ValueError("RedGIFs exposes no readable media renditions")
    if not failed:
        video.core.cache.set_response(key, json.dumps(result))
    return result


async def available_qualities(video: Any) -> list[int]:
    return sorted(await rendition_map(video))


def _choose_height(mapping: dict[int, str], quality: str | int) -> int:
    preference = {"sd": "worst", "hd": "best"}.get(str(quality).strip().casefold(), quality)
    chosen = normalize_quality_preference(preference)
    if isinstance(chosen, str):
        chosen = choose_quality_from_list(sorted(mapping), chosen)
    if chosen not in mapping:
        raise ValueError("The selected RedGIFs resolution is no longer available.")
    return chosen


async def selected_height(video: Any, quality: str | int) -> int:
    return _choose_height(await rendition_map(video), quality)


async def refreshed_url(video, quality, *, stop_event=None) -> str:
    """Bind the approved height to the refreshed URL before the RAW transfer."""
    require_public_media(video)
    mapping = await rendition_map(video)
    height = _choose_height(mapping, quality)
    label = mapping[height]
    measured_url = video.sources[label]
    check_stop(stop_event)
    source = await video.get_download_url(label, refresh=True)
    check_stop(stop_event)
    if source != measured_url and await _measure(video, source) != height:
        raise ValueError("The RedGIFs resolution changed during refresh.")
    check_stop(stop_event)
    require_public_media(video)
    return source
