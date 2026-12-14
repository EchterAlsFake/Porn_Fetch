"""License-only BaseCore transport retaining JSON:API error bodies.

BaseCore.request discards non-2xx bodies and runs scraper challenge handlers.
Use its managed curl session directly here so licensing can interpret Keygen
errors without logging response bodies or executing website challenges.
HTTP retries and deadlines are owned by LicenseClient.
"""
from contextlib import asynccontextmanager

from curl_cffi import CurlOpt
from curl_cffi.requests import AsyncSession

from src.shared.network_policy import trusted_ca_options
from src.shared.post_quantum import tls_options
from src.shared.service_transport import ServiceCore

from .crypto import EMERGENCY_URL, LicenseError


class _GuestTransport:
    """Only the fixed licensing endpoints may use this one-check connection."""

    def __init__(self, session):
        self._session = session

    async def request(self, url, *, method, headers, json_data, timeout, allow_redirects, retry_non_idempotent):
        if (allow_redirects or retry_non_idempotent or method not in {"GET", "POST"}
                or not (url.startswith("https://licenses.pornfetch.to/v1/accounts/") or url == EMERGENCY_URL)):
            raise LicenseError("Unexpected guest license request")
        return await self._session.request(method, url, headers=headers, json=json_data, timeout=timeout,
                                           allow_redirects=False, verify=True, proxy="")


@asynccontextmanager
async def guest_transport():
    # No app settings, shared handles, cookies or credentials from the environment.
    # Disable libcurl's own proxy discovery as well as curl_cffi's.
    options = {**trusted_ca_options(), **tls_options("prefer"), CurlOpt.PROXY: b"", CurlOpt.NOPROXY: b"*"}
    async with AsyncSession(trust_env=False, discard_cookies=True, curl_options=options,
                            verify=True, allow_redirects=False) as session:
        yield _GuestTransport(session)


class LicensingCore(ServiceCore):
    """License client using the shared service route and encrypted DNS fallback."""
