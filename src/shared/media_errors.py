"""Classify provider failures consistently across terminal and GUI listings."""
from base_api import is_resource_gone
from base_api.modules.errors import (
    AccessDeniedError,
    BotDetection,
    BotProtectionDetected,
    ChallengeMathError,
    ChallengeRegexError,
    DataNotLoadedError,
    ItemFetchError,
    MediaLoadError,
    MediaLoadErrors,
    NetworkError,
    NetworkRequestError,
    PageFetchError,
    ProxyError,
    RateLimitError,
    UnknownNetworkError,
)
from pornhub_api.modules.errors import GifPendingReview, VideoDisabled

from .errors import AppBotBlocked, AppNetworkError, AppNotFoundError, provider_errors
from .public_media import PublicMediaUnavailableError, RestrictedMediaError

PROVIDER_BLOCKS = {"limited", "challenge", "blocked"}


def media_failure_kind(error: Exception) -> str:
    """Prefer provider-wide blocks over individual source failures."""
    causes = tuple(provider_errors(error))
    statuses = {code for cause in causes if isinstance(code := getattr(cause, "status_code", None), int)}

    def has(*types):
        return any(isinstance(cause, types) for cause in causes)

    if 429 in statuses or has(RateLimitError):
        return "limited"
    if has(ChallengeMathError, ChallengeRegexError):
        return "challenge"
    if has(BotDetection, BotProtectionDetected, AppBotBlocked):
        return "blocked"
    if has(RestrictedMediaError):
        return "restricted"
    if has(AccessDeniedError) or statuses.intersection({401, 403, 451}):
        return "denied" if has(ItemFetchError) else "blocked"
    if has(VideoDisabled, GifPendingReview):
        return "disabled"
    if has(AppNotFoundError, PublicMediaUnavailableError) or any(is_resource_gone(cause) for cause in causes):
        return "missing"
    if has(AppNetworkError, NetworkRequestError, NetworkError, UnknownNetworkError, ProxyError, ConnectionError, TimeoutError):
        return "network"
    if has(DataNotLoadedError, MediaLoadError, MediaLoadErrors, ItemFetchError):
        return "incomplete"
    return "unexpected"


def raise_page_error(result) -> None:
    """A yielded page error ends the listing even if its cause is an ordinary item error."""
    if getattr(result, "stage", None) == "page" and getattr(result, "error", None) is not None:
        raise result.error


def stops_listing(error: Exception, kind: str | None = None) -> bool:
    return isinstance(error, PageFetchError) or (kind or media_failure_kind(error)) in PROVIDER_BLOCKS
