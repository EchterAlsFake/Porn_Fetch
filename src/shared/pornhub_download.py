"""Porn Fetch presentation for the PornHub API's download recovery."""
from base_api import DownloadConfigHLS, DownloadConfigRAW
from base_api.modules.errors import RateLimitError
from pornhub_api.modules.errors import DownloadFailed, SourcesUnavailable

from .public_media import RestrictedMediaError

UNAVAILABLE_MESSAGE = "None of the available PornHub streams worked. Please try again later."


class PornHubSourcesUnavailable(Exception):
    """Present an exhausted provider recovery without exposing CDN URLs."""

    def __init__(self):
        super().__init__(UNAVAILABLE_MESSAGE)


async def download(video, hls: DownloadConfigHLS | None, raw: DownloadConfigRAW, *, on_raw=None):
    try:
        if hls is None:
            return await video.download(raw, on_raw=on_raw)
        return await video.download(hls, backup_configuration=raw, on_raw=on_raw)
    except SourcesUnavailable as error:
        raise PornHubSourcesUnavailable() from error
    except DownloadFailed as error:
        # The provider adds watch-page context around errors from our media core.
        original = error.__cause__
        if not isinstance(original, (RestrictedMediaError, RateLimitError)):
            raise
    # Raise outside the handler so the wrapper cannot become its cause's context.
    raise original
