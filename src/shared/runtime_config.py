"""Translate frontend preferences into a fresh provider runtime, without Qt."""
from .media_routing import configure_media_route
from .provider_clients import locale_headers_and_cookies


def configure_performance(config, *, response_cache_mb, segment_cache_mb, attempts, initial_delay,
                          max_delay, multiplier, jitter, request_delay, bandwidth_mb):
    config.response_cache_size_bytes = response_cache_mb * 1024 * 1024
    config.segment_cache_size_bytes = segment_cache_mb * 1024 * 1024
    config.request_attempts = attempts
    config.request_retry_initial_delay = initial_delay
    config.request_retry_max_delay = max_delay
    config.request_multiplier = multiplier
    config.request_retry_jitter = jitter
    config.request_delay = request_delay
    config.max_bandwidth_mb = bandwidth_mb


def configure_provider(config, settings, *, locale, dns_endpoint, encrypted_hello, verify_ssl,
                       fallback_dns=None):
    """Apply shared preferences after frontend-specific credentials and route inputs."""
    config.response_cache_ttl = settings.response_cache_ttl
    config.segment_cache_ttl = settings.segment_cache_ttl
    config.timeout = settings.timeout
    config.service_transport = settings.service_transport
    config.pq_mode = settings.pq_mode
    config.require_protected_connection = settings.require_protected_connection
    config.proxy = settings.proxy.strip() or None
    config.proxy_ca_file = settings.proxy_ca_file
    config.interface = settings.interface.strip() or None
    config.http_version = settings.http_version
    config.encrypted_client_hello = encrypted_hello
    config.require_ech = settings.require_ech
    use_doh = settings.dns_over_https or config.require_ech or config.pq_mode == "strict"
    config.dns_over_https = dns_endpoint if use_doh else None
    config.fallback_dns = fallback_dns if use_doh else None
    config.impersonation = settings.impersonation.strip() or "chrome"
    config.custom_ja3 = settings.custom_ja3.strip() or None
    config.verify_ssl = verify_ssl or not config.proxy
    config.trust_env = settings.trust_environment
    config.max_workers_download = settings.download_workers
    config.pages_concurrency = settings.pages_concurrency
    config.videos_concurrency = settings.videos_concurrency
    configure_media_route(config)
    headers, config.cookies = locale_headers_and_cookies(locale)
    config.locale = headers["Accept-Language"]
