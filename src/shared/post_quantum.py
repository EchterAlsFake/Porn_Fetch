"""TLS key agreement policy for Porn Fetch's curl clients, independent of ECH."""
from __future__ import annotations

import os
from functools import cache

from curl_cffi import Curl, CurlOpt, CurlSslVersion, lib

from .errors import SNILeak

PQ_MODES = ("auto", "prefer", "strict")
HYBRID = b"X25519MLKEM768"
PREFERRED = HYBRID + b":X25519:P-256:P-384"


class PostQuantumError(SNILeak):
    """The selected route cannot enforce hybrid key exchange."""


def mode_for(settings) -> str:
    mode = getattr(settings, "pq_mode", "prefer")
    if mode not in PQ_MODES:
        raise PostQuantumError("Choose a valid post-quantum mode before connecting.")
    return mode


@cache
def supported_backend() -> bool:
    # SSL_EC_CURVES is backend-specific. All supported release wheels use
    # curl-impersonate with BoringSSL. Never assume a different backend obeys it.
    curl = Curl()
    try:
        version = curl.version()
        return b"BoringSSL" in version and b"IMPERSONATE" in version
    finally:
        curl.close()


def native_doh_guard() -> bool:
    # The Android recipe adds this capability to the pinned curl_cffi wrapper.
    return hasattr(lib, "pf_require_hybrid_tls")


def tls_options(mode: str) -> dict[CurlOpt, bytes | int]:
    """Applied after curl_cffi browser profiles and JA3, before the first handshake."""
    if mode not in PQ_MODES:
        raise PostQuantumError("Choose a valid post-quantum mode before connecting.")
    if mode == "auto" or (mode == "prefer" and not supported_backend()):
        return {}
    strict = mode == "strict"
    groups = HYBRID if strict else PREFERRED
    result: dict[CurlOpt, bytes | int] = {CurlOpt.SSL_EC_CURVES: groups}
    if hasattr(CurlOpt, "HTTP3_SSL_EC_CURVES"):
        result[CurlOpt.HTTP3_SSL_EC_CURVES] = groups
    if strict:
        require_backend()
        if native_doh_guard():
            result[CurlOpt.SSL_CTX_FUNCTION] = True
        result.update({
            CurlOpt.SSLVERSION: CurlSslVersion.TLSv1_3 | CurlSslVersion.MAX_DEFAULT,
            CurlOpt.SSL_VERIFYPEER: 1,
            CurlOpt.SSL_VERIFYHOST: 2,
            CurlOpt.SSL_SESSIONID_CACHE: 0,
        })
    return result


def require_backend() -> None:
    if not supported_backend():
        raise PostQuantumError("This TLS library cannot enforce post-quantum key exchange.")


def check_route(mode: str, proxy: str | None, trust_env: bool) -> None:
    if mode != "strict":
        return
    require_backend()
    # HTTPS proxy TLS has no independent group selector in curl. HTTP and
    # ordinary SOCKS proxies expose their own requests before destination TLS.
    if proxy or (trust_env and any(value for key, value in os.environ.items()
                                   if key.lower() in {"http_proxy", "https_proxy", "all_proxy"})):
        raise PostQuantumError("Strict post-quantum mode cannot protect the connection to a custom or environment proxy.")
