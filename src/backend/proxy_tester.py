"""Present the shared proxy probe's connection statistics to QML."""
from __future__ import annotations

from dataclasses import dataclass

from curl_cffi.const import CurlInfo

from src.shared.proxy_probe import probe_proxy


@dataclass(frozen=True, slots=True)
class ProxyTestResult:
    response_time_ms: int
    connection_time_ms: int
    connection_speed_mbps: float | None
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
            "sslVerified": self.ssl_verified,
            "sslVerificationEnabled": self.ssl_verification_enabled,
            "statusCode": self.status_code,
            "remoteIp": self.remote_ip,
            "downloadedBytes": self.downloaded_bytes,
        }


async def test_proxy(settings, proxy_url: str, timeout: float, verify_ssl: bool = True,
                     ca_file: str | None = None) -> ProxyTestResult:
    response = await probe_proxy(settings, proxy_url, timeout, verify_ssl=verify_ssl, ca_file=ca_file)
    elapsed = response.elapsed.total_seconds()
    first_byte = response.infos.get(CurlInfo.STARTTRANSFER_TIME, elapsed)
    # A short sample can finish in the same clock tick as its first byte.
    transfer = elapsed - first_byte
    size = len(response.content)
    speed = round(size * 8 / transfer / 1_000_000, 2) if transfer > 0 else None
    return ProxyTestResult(
        response_time_ms=round(first_byte * 1000),
        connection_time_ms=round(response.infos.get(CurlInfo.CONNECT_TIME, 0.0) * 1000),
        connection_speed_mbps=speed,
        ssl_verified=(
            verify_ssl
            and response.infos.get(CurlInfo.SSL_VERIFYRESULT) == 0
            and (not proxy_url.strip().lower().startswith("https://")
                 or response.infos.get(CurlInfo.PROXY_SSL_VERIFYRESULT) == 0)
        ),
        status_code=response.status_code,
        remote_ip=response.primary_ip,
        downloaded_bytes=size,
        ssl_verification_enabled=verify_ssl,
    )
