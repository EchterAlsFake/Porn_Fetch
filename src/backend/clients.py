"""GUI access to provider clients, runtime settings and public media."""
from __future__ import annotations

from typing import Any, TypeAlias, get_args

from base_api import ScrapeResult
from base_api.modules.config import config
from base_api.modules.static_functions import choose_quality_from_list, normalize_quality, normalize_quality_value
from beeg_api import Video as bg_Video
from bellesa_api import Video as bl_Video
from empflix_api import Video as ef_Video
from eporner_api import Video as ep_Video
from porn_api import Video as pc_Video
from porndoe_api import Video as pd_Video
from pornhat_api import Video as pht_Video
from pornhub_api import Short as ph_Short
from pornhub_api import Video as ph_Video
from porntrex_api import Image as pt_Image
from porntrex_api import Video as pt_Video
from redgifs_api import Video as rg_Video
from redtube_api import Video as rt_Video
from spankbang_api import Video as sp_Video
from thumbzilla_api import Video as th_Video
from tnaflix_api import Video as tf_Video
from tube8_api import Video as tu_Video
from xfreehd_api import Video as xf_Video
from xhamster_api import Video as xh_Video
from xhamster_api.api import Short as xh_Short
from xnxx_api import Video as xn_Video
from xvideos_api import Video as xv_Video
from youjizz_api import Video as yj_Video
from youporn_api import Video as yp_Video

from src.backend.client_configuration import (
    CACHE_SETTINGS,
    configure_client_logging,
    runtime_configuration,
)
from src.backend.client_configuration import (
    DEFAULT_CONTENT_LOCALE as DEFAULT_CONTENT_LOCALE,
)
from src.backend.client_configuration import (
    SUPPORTED_CONTENT_LOCALES as SUPPORTED_CONTENT_LOCALES,
)
from src.backend.client_configuration import (
    generate_locale_headers_and_cookies as generate_locale_headers_and_cookies,
)
from src.backend.client_registry import ClientRegistry
from src.backend.config import app_settings
from src.shared.error_reporting import measure_video_lookup
from src.shared.errors import InvalidInput
from src.shared.media import VideoObject
from src.shared.media_preparation import prepare_video
from src.shared.media_qualities import available_qualities
from src.shared.media_routing import media_preferences, session_identity
from src.shared.provider_routing import ContentKind, media_provider, resolve_video, route_url
from src.shared.public_media import check_public_host, require_public_media
from src.shared.route_guard import RouteGuard

# Native provider types consumed by the GUI preparation and download adapters.
AllowedVideoType: TypeAlias = (
    ph_Video | xn_Video | xv_Video | yp_Video | tu_Video | ph_Short |
    xh_Video | xh_Short | sp_Video | bg_Video | rt_Video | th_Video | pht_Video | bl_Video | pc_Video | yj_Video
)

AllowedVideoType_Legacy: TypeAlias = (
    xf_Video | ep_Video | pt_Video | pt_Image | ef_Video | tf_Video | pd_Video | rg_Video
)

AnyVideoClass: TypeAlias = AllowedVideoType | AllowedVideoType_Legacy

get_available_qualities = available_qualities
_VIDEO_TYPES = get_args(AnyVideoClass)
_registry = ClientRegistry(config, app_settings)
core = _registry.core
client_for = _registry.public_client
account_client = _registry.account_client
existing_account_client = _registry.existing_account
new_account_client = _registry.new_account_client
replace_account_client = _registry.replace_account_client
close_retired_sessions = _registry.close_retired
schedule_retired_session_cleanup = _registry.schedule_cleanup
close_all_clients = _registry.close_all

_applied_route = None
_applied_identity = None
_applied_logging = None


def route_changed() -> bool:
    return app_settings.route_guard.revoked or _applied_route != (
        app_settings.service_transport, media_preferences(app_settings)
    )


def refresh_clients(*, new_identity: bool = False, invalidate: bool = False) -> bool:
    """Apply settings to active clients, preserving identity only on compatible routes."""
    global _applied_route, _applied_identity, _applied_logging
    identity = session_identity(app_settings)
    new_identity = (new_identity or app_settings.route_guard.revoked
                    or (_applied_identity is not None and _applied_identity != identity))
    replace_route = new_identity or invalidate or route_changed()
    if replace_route:
        app_settings.route_guard.revoke()
        app_settings.route_guard = RouteGuard()

    logging_settings = (app_settings.debug_mode, app_settings.log_level)
    try:
        configure_client_logging()
        updated = runtime_configuration(config)
        changed = {key for key, value in vars(updated).items() if vars(config).get(key) != value}
        # Keep the config object referenced by the GUI, service status and provider libraries.
        vars(config).update(vars(updated))
        if (not replace_route and core.session is not None and changed <= CACHE_SETTINGS
                and (changed or logging_settings != _applied_logging)):
            if changed:
                _registry.update_caches()
        else:
            _registry.refresh(new_identity=new_identity)
    except Exception:
        app_settings.route_guard.revoke()
        app_settings.mediaRouteChanged.emit()
        raise
    _applied_identity = identity
    _applied_route = (app_settings.service_transport, media_preferences(app_settings))
    _applied_logging = logging_settings
    # Keeping existing preferences can still lift the migration block.
    if replace_route or "network_choice_pending" in changed:
        app_settings.mediaRouteChanged.emit()
    return new_identity


def __getattr__(name: str) -> Any:
    """Read-only compatibility for older diagnostic scripts holding named clients."""
    aliases = {"ph": "pornhub", "xh": "xhamster", "xv": "xvideos", "yj": "youjizz"}
    if name.endswith("_client") and (provider := aliases.get(name.removesuffix("_client"))):
        return account_client(provider)
    if name.startswith("core_") and (provider := aliases.get(name.removeprefix("core_"))):
        return account_client(provider).core
    raise AttributeError(name)


async def get_video(
    url: str | AnyVideoClass | ScrapeResult[AnyVideoClass], *, playback_only: bool = False,
) -> AnyVideoClass:
    """Resolve a public video URL or validate an existing provider result."""
    if not isinstance(url, str):
        video = url.unwrap() if isinstance(url, ScrapeResult) else url
        if not isinstance(video, _VIDEO_TYPES):
            raise InvalidInput
        require_public_media(video)
        return video

    check_public_host(url)
    try:
        route = route_url(url)
    except ValueError as error:
        raise InvalidInput from error
    if route.kind != ContentKind.VIDEO:
        raise InvalidInput
    with measure_video_lookup(lambda: app_settings.enable_logging):
        # Pornhub playback and access checks come from HTML. Its additional
        # metadata API is optional and can run alongside the transfer.
        return await resolve_video(client_for(route.provider), route, defer_playback=playback_only,
                                   strict_language=app_settings.strict_enforcement or
                                   (playback_only and route.provider == "pornhub"))


async def load_video_attributes(video: AnyVideoClass) -> VideoObject:
    provider = media_provider(video)
    if provider is None:
        raise InvalidInput
    return await prepare_video(video, provider, strict_language=app_settings.strict_enforcement)


async def get_direct_url_legacy(video: AllowedVideoType_Legacy, quality: str | int) -> str:
    """Resolve the selected progressive URL for diagnostics and resume checks."""
    if isinstance(video, rg_Video):
        from src.shared.redgifs import refreshed_url
        return await refreshed_url(video, quality)

    if isinstance(video, xf_Video):
        await video.load_fields("cdn_urls")
        available = video.video_qualities()
        preference = {"hd": "best", "sd": "worst"}.get(
            str(quality).strip().casefold(), quality
        )
        chosen_height = choose_quality_from_list(available, preference)
        return dict(zip(available, video.cdn_urls))[chosen_height]

    elif isinstance(video, pt_Image):
        return video.download_url

    elif isinstance(video, pt_Video):
        await video.load_fields("video_qualities", "direct_download_urls")
        qn = normalize_quality_value(quality)
        chosen_height = choose_quality_from_list(video.video_qualities, qn)

        quality_url_map = {
            normalize_quality(q): url
            for q, url in zip(video.video_qualities, video.direct_download_urls)
        }
        return quality_url_map[chosen_height]

    elif isinstance(video, ep_Video):
        await video.load_fields("parsed_urls")
        return video.get_url_by_quality(quality=quality, mode="h264")

    elif isinstance(video, (ef_Video, tf_Video, pd_Video)):
        await video.load_fields("video_qualities", "direct_download_urls")
        qn = normalize_quality_value(quality)
        available = video.video_qualities or []
        chosen_height = choose_quality_from_list(available, qn)
        return (video.direct_download_urls or {})[chosen_height]

    raise TypeError(f"Unsupported legacy video type: {type(video).__name__}")
