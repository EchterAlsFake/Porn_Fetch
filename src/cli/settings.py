"""CLI preferences and translation to a dedicated provider runtime."""
from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from typing import Any, get_type_hints

from src.shared import version
from src.shared.dns_providers import DEFAULT_DOH_ENDPOINT
from src.shared.error_reporting import reporting_decided
from src.shared.update_channels import validate_channel

from .concurrency import validate_concurrency
from .reporting import prompt_error_reporting_consent as prompt_error_reporting_consent
from .settings_store import SETTINGS_VERSION as SETTINGS_VERSION
from .settings_store import SettingsStore as SettingsStore
from .settings_store import default_settings_path as default_settings_path


@dataclass(slots=True)
class CliSettings:
    update_channel: str = field(default_factory=lambda: version.BUILD_CHANNEL)
    # Video
    quality: str = "best"
    profile_video_mode: str = "videos"
    locale: str = "en-US"
    strict_language: bool = False
    result_limit: int = 50
    output_path: str = "."
    path_template: str = "$title"
    write_metadata: bool = True
    metadata_export: str = "off"
    metadata_layout: str = "alongside"
    metadata_genres: bool = False
    metadata_studio_fallback: bool = False
    jellyfin_url: str = ""
    jellyfin_local_root: str = ""
    jellyfin_server_root: str = ""
    skip_existing: bool = True
    # Performance
    parallel_downloads: int = 2
    processing_delay: float = 0.0
    request_delay: int = 0
    timeout: int = 20
    request_attempts: int = 4
    retry_initial_delay: float = 0.5
    retry_max_delay: float = 30.0
    retry_multiplier: float = 2.0
    retry_jitter: float = 0.5
    bandwidth_limit_mb: float = 0.0
    download_workers: int = 20
    pages_concurrency: int = 2
    videos_concurrency: int = 5
    response_cache_mb: int = 32
    response_cache_ttl: float = 300.0
    segment_cache_mb: int = 8
    segment_cache_ttl: float = 300.0
    # Network / privacy
    proxy: str = field(default="", repr=False)
    service_transport: str = "direct"
    proxy_auth: str = field(default="", repr=False)
    proxy_ca_file: str = ""
    interface: str = ""
    http_version: str = "v2"
    ip_preference: str = "auto"
    dns_over_https: bool = True
    doh_endpoint: str = DEFAULT_DOH_ENDPOINT
    impersonation: str = "chrome"
    custom_ja3: str = ""
    verify_ssl: bool = True
    require_protected_connection: bool = False
    trust_environment: bool = False
    encrypted_client_hello: bool = True
    require_ech: bool = False
    pq_mode: str = "prefer"
    # Logging / appearance
    log_level: str = "INFO"
    debug: bool = False
    error_reporting: bool = False
    error_reporting_full_traceback: bool = False
    error_reporting_decided: bool = False
    error_reporting_consent_version: int = 0
    # Database / PocketBase tracking
    track_videos: bool = False
    pocketbase_data_path: str = "./pocketbase_data"
    pocketbase_binary: str = ""
    legacy_database_path: str = "./downloads.db"

    # dataclasses.replace carries the original profile through successive edits.
    # This private snapshot must never be serialized, displayed or compared.
    _original: dict[str, Any] | None = field(default=None, kw_only=True, repr=False, compare=False)

    @classmethod
    def from_preferences(cls, values: dict[str, Any]) -> "CliSettings":
        return cls(**{key: values[key] for key in _TYPES if key in values})

    def preferences(self) -> dict[str, Any]:
        return {key: getattr(self, key) for key in _TYPES}

    @property
    def reporting_enabled(self) -> bool:
        return self.error_reporting is True and reporting_decided(
            enabled=self.error_reporting, decided=self.error_reporting_decided,
            version=self.error_reporting_consent_version,
        )

    def validate(self) -> None:
        from src.shared.download_options import title_template
        from src.shared.encrypted_dns import resolver_endpoint
        from src.shared.errors import SNILeak
        from src.shared.post_quantum import PQ_MODES
        from src.shared.proxy_probe import validate_proxy_url

        for name, kind in _TYPES.items():
            value = getattr(self, name)
            if kind is float:
                try:
                    valid = type(value) in (float, int) and math.isfinite(value)
                except OverflowError:
                    valid = False
                if not valid:
                    raise ValueError(f"{name} must be a finite number")
            elif type(value) is not kind:
                label = {bool: "true or false", int: "an integer", str: "a string"}[kind]
                raise ValueError(f"{name} must be {label}.")

        # Tor handles all routing in this mode. Check dormant inputs when reactivating them.
        if self.service_transport != "tor_all":
            if self.proxy:
                validate_proxy_url(self.proxy)
            try:
                resolver_endpoint(self.doh_endpoint)
            except SNILeak as error:
                raise ValueError(f"Invalid doh_endpoint. {error}") from None
        validate_channel(self.update_channel)
        if self.pq_mode not in PQ_MODES:
            raise ValueError("pq_mode must be auto, prefer or strict")
        title_template(self.path_template)
        if self.metadata_export not in {"off", "jellyfin"} or self.metadata_layout not in {"alongside", "scene-folder"}:
            raise ValueError("Invalid media library export mode or layout")
        if self.service_transport not in {"direct", "tor", "tor_all"}:
            raise ValueError("service transport must be direct, tor, or tor_all")
        for name in ("parallel_downloads", "download_workers", "pages_concurrency", "videos_concurrency"):
            validate_concurrency(getattr(self, name), name.replace("_", " "))
        for name in ("result_limit", "timeout", "request_attempts"):
            if getattr(self, name) < 1:
                raise ValueError(f"{name.replace('_', ' ')} must be at least 1")
        nonnegative = (
            "processing_delay", "request_delay", "retry_initial_delay",
            "retry_max_delay", "retry_jitter", "bandwidth_limit_mb",
            "response_cache_mb", "response_cache_ttl", "segment_cache_mb",
            "segment_cache_ttl", "error_reporting_consent_version",
        )
        for name in nonnegative:
            if getattr(self, name) < 0:
                raise ValueError(f"{name.replace('_', ' ')} cannot be negative")
        if self.retry_multiplier < 1:
            raise ValueError("retry multiplier must be at least 1")
        if self.http_version not in {"v1", "v2", "v3"}:
            raise ValueError("http version must be v1, v2 or v3")
        if self.ip_preference not in {"auto", "ipv4", "ipv6"}:
            raise ValueError("IP preference must be auto, ipv4 or ipv6")
        if self.profile_video_mode not in {"videos", "uploads", "both"}:
            raise ValueError("profile video mode must be videos, uploads or both")
        if self.log_level.upper() not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ValueError("log level must be DEBUG, INFO, WARNING, ERROR or CRITICAL")
        if not self.output_path.strip():
            raise ValueError("output path cannot be blank")
        if not self.pocketbase_data_path.strip():
            raise ValueError("pocketbase data path cannot be blank")

    def overridden(self, **values: Any) -> "CliSettings":
        valid = {key: value for key, value in values.items() if value is not None}
        result = replace(self, **valid)
        result.reset_proxy_consent(self)
        result.validate()
        return result

    def reset_proxy_consent(self, previous: "CliSettings") -> None:
        if (self.proxy, self.proxy_auth) != (previous.proxy, previous.proxy_auth):
            self.proxy_ca_file = ""
            self.verify_ssl = True
        if not self.proxy or self.proxy_ca_file != previous.proxy_ca_file:
            self.verify_ssl = True

    def to_runtime_config(self):
        """Return a dedicated BaseCore RuntimeConfig; never mutate its singleton."""
        from base_api.modules.config import RuntimeConfig

        from src.shared.route_guard import RouteGuard
        from src.shared.runtime_config import configure_performance, configure_provider

        self.validate()
        runtime = RuntimeConfig()
        configure_performance(
            runtime, response_cache_mb=self.response_cache_mb, segment_cache_mb=self.segment_cache_mb,
            attempts=self.request_attempts, initial_delay=self.retry_initial_delay, max_delay=self.retry_max_delay,
            multiplier=self.retry_multiplier, jitter=self.retry_jitter, request_delay=self.request_delay,
            bandwidth_mb=self.bandwidth_limit_mb or None,
        )
        runtime.proxy_auth = self.proxy_auth.strip() or None
        runtime.ip_resolve = {"auto": None, "ipv4": 1, "ipv6": 2}[self.ip_preference]
        runtime.route_guard = RouteGuard()
        configure_provider(
            runtime, self, locale=self.locale, dns_endpoint=self.doh_endpoint.strip(),
            encrypted_hello=self.encrypted_client_hello, verify_ssl=self.verify_ssl,
        )
        runtime.strict_language = self.strict_language
        runtime.profile_video_mode = self.profile_video_mode
        return runtime


_TYPES = {key: kind for key, kind in get_type_hints(CliSettings).items() if not key.startswith("_")}
