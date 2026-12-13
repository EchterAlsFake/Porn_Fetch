"""Validation and connectivity testing for user supplied proxy URLs."""

from __future__ import annotations

from dataclasses import dataclass

from curl_cffi.const import CurlInfo

from src.shared.proxy_probe import PROXY_TEST_URL, probe_proxy
from src.shared.proxy_probe import validate_proxy_url as validate_proxy_url
from src.shared.tor_transport import active_settings


@dataclass(frozen=True, slots=True)
class ProxyTestResult:
    response_time_ms: int
    connection_time_ms: int
    connection_speed_mbps: float
    ssl_verified: bool
    status_code: int
    remote_ip: str
    downloaded_bytes: int
    ssl_verification_enabled: bool

    def as_qml_map(self) -> dict[str, object]:
        return {
            "responseTimeMs": self.response_time_ms,
            "connectionTimeMs": self.connection_time_ms,
            "connectionSpeedMbps": self.connection_speed_mbps,
            "sslStatus": (
                "Verification disabled"
                if not self.ssl_verification_enabled
                else "Verified"
                if self.ssl_verified
                else "Not verified"
            ),
            "sslVerificationEnabled": self.ssl_verification_enabled,
            "statusCode": self.status_code,
            "remoteIp": self.remote_ip,
            "downloadedBytes": self.downloaded_bytes,
        }


async def test_proxy(
    proxy_url: str,
    timeout: float,
    verify_ssl: bool = True,
    ca_file: str | None = None,
) -> ProxyTestResult:
    """Make an HTTPS request through ``proxy_url`` and collect basic stats."""
    response = await probe_proxy(active_settings(), proxy_url, timeout, verify_ssl=verify_ssl,
                                 ca_file=ca_file, url=PROXY_TEST_URL)

    total_seconds = max(response.elapsed.total_seconds(), 0.001)
    downloaded_bytes = response.download_size or len(response.content)
    speed_mbps = (downloaded_bytes * 8) / total_seconds / 1_000_000

    return ProxyTestResult(
        response_time_ms=round(
            float(response.infos.get(CurlInfo.STARTTRANSFER_TIME, total_seconds)) * 1000
        ),
        connection_time_ms=round(
            float(response.infos.get(CurlInfo.CONNECT_TIME, 0.0)) * 1000
        ),
        connection_speed_mbps=round(speed_mbps, 2),
        ssl_verified=(
            verify_ssl
            and response.infos.get(CurlInfo.SSL_VERIFYRESULT, 1) == 0
            and response.infos.get(CurlInfo.PROXY_SSL_VERIFYRESULT, 0) == 0
        ),
        status_code=response.status_code,
        remote_ip=response.primary_ip,
        downloaded_bytes=downloaded_bytes,
        ssl_verification_enabled=verify_ssl,
    )
