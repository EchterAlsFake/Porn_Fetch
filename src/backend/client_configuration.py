"""Translate GUI preferences into provider configuration and shared logging."""
import logging
from copy import copy
from typing import Any

from src.backend.app_constants import (
    DEFAULT_CONTENT_LOCALE as DEFAULT_CONTENT_LOCALE,
)
from src.backend.app_constants import (
    SUPPORTED_CONTENT_LOCALES as SUPPORTED_CONTENT_LOCALES,
)
from src.backend.app_constants import (
    content_locale,
)
from src.backend.config import app_settings
from src.shared.ffmpeg import find_ffmpeg
from src.shared.logging_setup import configure_app_logging, log_file_path, protect_logs
from src.shared.provider_clients import locale_headers_and_cookies
from src.shared.runtime_config import configure_performance, configure_provider


def generate_locale_headers_and_cookies(
    locale: str | None = None,
) -> tuple[dict[str, str], dict[str, str]]:
    """Build curl-cffi-ready headers and cookies for a content locale.

    ``locale`` may be one of the full locale tags used by the settings menu or
    its short language code (for example, ``"de-DE"`` or ``"de"``). Unknown
    and empty values safely fall back to English.

    Example::

        headers, cookies = generate_locale_headers_and_cookies("de-DE")
        session.headers.update(headers)
        session.cookies.update(cookies)
    """
    requested_locale = locale if locale is not None else app_settings.locale
    return locale_headers_and_cookies(content_locale(str(requested_locale)))


CACHE_SETTINGS = frozenset({
    "response_cache_size_bytes", "response_cache_ttl", "segment_cache_size_bytes", "segment_cache_ttl",
})


def runtime_configuration(previous: Any) -> Any:
    """Apply route constraints to a new snapshot before exposing it to clients."""
    config = copy(previous)
    configure_performance(
        config, response_cache_mb=app_settings.response_cache_size, segment_cache_mb=app_settings.segment_cache_size,
        attempts=app_settings.retries, initial_delay=app_settings.request_initial_retry_delay,
        max_delay=app_settings.request_retry_max_delay, multiplier=app_settings.request_retry_multiplier,
        jitter=app_settings.request_retry_jitter, request_delay=app_settings.network_delay,
        bandwidth_mb=app_settings.speed_limit,
    )
    config.network_choice_pending = app_settings.network_choice_pending
    configure_provider(
        config, app_settings, locale=content_locale(app_settings.locale), dns_endpoint=app_settings.dns_server,
        fallback_dns=app_settings.fallback_dns, encrypted_hello=app_settings.encrypted_ch,
        verify_ssl=app_settings.proxy_ssl_verification,
    )
    found_ffmpeg = find_ffmpeg()
    config.ffmpeg_path = str(found_ffmpeg) if found_ffmpeg else None
    config.route_guard = app_settings.route_guard
    return config


_debug_handler: logging.FileHandler | None = None


def configure_client_logging() -> None:
    """All BaseCore instances use the same logger. Only manage our own file."""
    global _debug_handler
    debug = app_settings.debug_mode
    level = logging.DEBUG if debug else getattr(logging, app_settings.log_level_map.get(app_settings.log_level, "INFO"))
    logger = configure_app_logging("base_api.base", level=level)
    if _debug_handler is not None and not debug:
        logger.removeHandler(_debug_handler)
        _debug_handler.close()
        _debug_handler = None
    if debug and _debug_handler is None:
        _debug_handler = logging.FileHandler(log_file_path("BaseCore.log"), encoding="utf-8")
        _debug_handler.setFormatter(logging.Formatter("%(asctime)s - %(name)s - %(levelname)s - %(message)s"))
        logger.addHandler(_debug_handler)
        protect_logs(logger)
