"""Use the same public item's MP4 when its HLS segments have gone away."""
from __future__ import annotations

import json
import shutil
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from base_api import CachePolicy, DownloadConfigRAW
from base_api.modules.errors import DownloadCancelled, DownloadFailed, HTTPStatusError, ResourceGone

from .download_transfer import check_stop, completed_download
from .file_integrity import file_fingerprint
from .file_io import run_worker
from .media_limits import report_rate_limit
from .public_media import account_media, check_public_host, require_public_media

_HLS_PROVIDERS = {"pornhub_api", "tube8_api", "redtube_api"}
_ROTATING_LINKS = _HLS_PROVIDERS | {"empflix_api", "tnaflix_api", "xfreehd_api", "porndoe_api"}

# Only the workers spawned for this download should interrupt an expired HLS
# plan. Other transfers can use the same core concurrently.
recovering_core = ContextVar("recovering_core", default=None)


@dataclass
class PublicFileConfig(DownloadConfigRAW):
    """Bind the in-memory link to the same public checkpoint as the file."""

    checkpoint_key: str = ""


def can_recover_hls(video) -> bool:
    return type(video).__module__.split(".", 1)[0] in _HLS_PROVIDERS and type(video).__name__ in {"Video", "Short"}


def file_config(video, checkpoint_key, **options) -> DownloadConfigRAW:
    """Keep the original provider configuration outside verified public downloads."""
    provider = type(video).__module__.split(".", 1)[0]
    if checkpoint_key and provider in _ROTATING_LINKS and not account_media(video):
        return PublicFileConfig(checkpoint_key=checkpoint_key, **options)
    return DownloadConfigRAW(**options)


class SegmentUnavailable(DownloadCancelled):
    """Ask the native HLS worker pool to stop and join before starting MP4."""


@contextmanager
def check_hls_source(core):
    try:
        yield
    except (HTTPStatusError, ResourceGone) as error:
        if recovering_core.get() is core and (isinstance(error, ResourceGone) or error.status_code in {404, 410, 412}):
            raise SegmentUnavailable("The HLS source is unavailable") from error
        raise


async def _public_mp4(video, config):
    """Resolve the selected rendition from the player's own public definitions."""
    await video.load_fields("media_definitions")
    check_stop(config.stop_event)
    require_public_media(video)
    origin = urlsplit(video.url)
    for definition in video.media_definitions or ():
        if not isinstance(definition, dict) or definition.get("format") != "mp4":
            continue
        if not isinstance(definition.get("videoUrl"), str) or not definition["videoUrl"]:
            continue
        candidates = [definition]
        if definition.get("remote"):
            endpoint = urljoin(video.url, definition["videoUrl"])
            parsed = urlsplit(endpoint)
            if parsed.scheme != "https" or parsed.netloc != origin.netloc:
                continue
            check_public_host(endpoint)
            check_stop(config.stop_event)
            payload = await video.core.fetch_text(endpoint, cache_policy=CachePolicy.BYPASS)
            check_stop(config.stop_event)
            try:
                candidates = json.loads(payload)
            except (TypeError, ValueError, RecursionError) as error:
                raise DownloadFailed("The public MP4 listing was invalid") from error
            if not isinstance(candidates, list):
                raise DownloadFailed("The public MP4 listing was invalid")
        for item in candidates:
            if not isinstance(item, dict) or item.get("format") != "mp4":
                continue
            height = str(item.get("quality", "")).removesuffix("p")
            if not height.isdigit() or height != str(config.quality).removesuffix("p"):
                continue
            url = item.get("videoUrl")
            if not isinstance(url, str) or not url:
                continue
            parsed = urlsplit(url)
            if parsed.scheme == "https" and parsed.hostname:
                check_public_host(url)
                return url
    raise DownloadFailed("The public player has no MP4 at the selected quality")


async def download(video, hls, raw, *, on_raw=None):
    from pornhub_api import Video as PornHubVideo

    from .pornhub_download import download as download_pornhub

    require_public_media(video)
    check_stop(hls.stop_event)
    checkpoint = Path(raw.resume_state_path or f"{raw.path}.raw-state.json")
    if not checkpoint.is_file():
        token = recovering_core.set(video.core)
        try:
            if isinstance(video, PornHubVideo):
                return await download_pornhub(video, hls, raw, on_raw=on_raw)
            # The provider wraps ordinary exceptions with the watch URL.
            # Surface long cooldowns after its cancellation handler returns.
            with report_rate_limit():
                return await video.download(hls)
        except SegmentUnavailable:
            pass
        finally:
            recovering_core.reset(token)

    check_stop(raw.stop_event)
    require_public_media(video)
    output = Path(raw.path)
    original = file_fingerprint(output) if not checkpoint.exists() and output.is_file() else None
    if isinstance(video, PornHubVideo):
        # The provider refreshes the public page and validates playback again.
        result = await download_pornhub(video, None, raw, on_raw=on_raw)
    else:
        url = await _public_mp4(video, raw)
        check_stop(raw.stop_event)
        if on_raw:
            on_raw()
        result = await video.core.legacy_download(url=url, configuration=raw)
    if result is True:
        if not completed_download(result, output, original=original, raw_state=checkpoint):
            raise DownloadFailed("The MP4 transfer did not produce a finished file")
        if hls.segment_state_path:
            Path(hls.segment_state_path).unlink(missing_ok=True)
        if hls.segment_dir:
            await run_worker(shutil.rmtree, hls.segment_dir, True)
    return result
