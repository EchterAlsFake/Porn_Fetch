"""Opt-in live network checks. Uses no browser cookies, saved settings or license."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import os
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from base_api.modules.config import DownloadConfigRAW
from curl_cffi.const import CurlOpt

from src.cli.providers import ClientPool
from src.cli.settings import CliSettings
from src.shared.post_quantum import PQ_MODES, PostQuantumError
from src.shared.service_transport import ServiceCore
from src.shared.tor_runtime import runtime
from src.shared.transfer_activity import Activity, observe

VIDEO = "https://interactive-examples.mdn.mozilla.net/media/cc0-videos/flower.mp4"
VIDEO_HASH = "0cd83d944a6ca7822b4a8306cecc60a36e859b041f6702c6a1ad9ead78924451"
TRACE = "https://crypto.cloudflare.com/cdn-cgi/trace"


async def exercise(route: str, folder: Path, proxy: str | None, interface: str = "", pq_mode: str = "prefer"):
    tor = route == "tor"
    env = route == "environment"
    settings = CliSettings(
        pq_mode=pq_mode,
        service_transport="tor_all" if tor else "direct",
        require_protected_connection=bool(tor or proxy or interface),
        proxy="https://unused.invalid:9" if tor else proxy or "",
        proxy_ca_file=os.getenv("SSL_CERT_FILE", "") if proxy else "",
        interface="pf-no-device" if tor else interface,
        # The direct run deliberately exposes SNI as the positive capture control.
        encrypted_client_hello=route == "ech",
        require_ech=route == "ech",
        dns_over_https=route != "dns-control",
        trust_environment=tor or env or bool(proxy),
        request_attempts=1,
        timeout=45 if tor else 12,
        http_version="v3" if tor or proxy else "v2",
    )
    if tor:
        settings.doh_endpoint = "https://unused.invalid/dns-query"
    config = settings.to_runtime_config()
    async with ClientPool(config) as pool:
        core = pool.client("redgifs").core
        core.initialize_session()
        if env and os.getenv("SSL_CERT_FILE"):
            core.session.curl_options[CurlOpt.PROXY_CAINFO] = os.fsencode(os.environ["SSL_CERT_FILE"])
        if route == "ech" or pq_mode == "strict":
            trace = await core.fetch_bytes(TRACE)
            if pq_mode == "strict" and b"kex=X25519MLKEM768" not in trace.splitlines():
                raise RuntimeError("Origin did not confirm hybrid key exchange")
            print("Origin reported", next((s.decode("ascii") for s in trace.splitlines() if s.startswith(b"kex=")), "no key exchange"))
        if route == "ech":
            if b"sni=encrypted" not in trace.splitlines():
                raise RuntimeError("Origin did not confirm ECH")
            print("Origin confirmed encrypted SNI")
            return
        if route == "dns-control":
            # Use a public diagnostic name, never a provider, for the clear DNS control.
            response = await core.request(TRACE)
            if response.status_code != 200:
                raise RuntimeError("DNS control did not reach the trace endpoint")
            print("DNS control reached the test endpoint")
            return
        if tor:
            response = await core.request("https://check.torproject.org/api/ip")
            if response.json().get("IsTor") is not True:
                raise RuntimeError("Tor Project did not recognize this route")
            print("Tor Project confirmed a Tor exit")
            async with ServiceCore(settings) as service:
                url = "https://api.pornfetch.to/repo/cli/metadata/root.json"
                if pq_mode == "strict":
                    try:
                        await service.request(url)
                    except PostQuantumError:
                        print("Strict blocked the onion service")
                    else:
                        raise RuntimeError("Strict allowed a non-TLS service request")
                else:
                    response = await service.request(url)
                    if response.status_code != 200 or "signed" not in response.json():
                        raise RuntimeError("Service did not return update metadata over the onion route")
                    print("Received update metadata via onion service")
        # No account access. A provider can still deny a request from a Tor exit.
        response = await core.request("https://www.redgifs.com/robots.txt", method="HEAD")
        print(f"Provider HEAD returned HTTP {response.status_code}")
        if not 200 <= response.status_code < 400:
            raise RuntimeError("Provider did not accept the test request")
        dest = folder / "flower.mp4"
        activity = Activity()
        with observe(activity):
            await core.legacy_download(VIDEO, DownloadConfigRAW(
                quality="best", path=str(dest), allow_multipart=True, max_workers=2,
                chunk_size=262144, callback=lambda *_: None, max_retries=1, read_timeout=45,
            ))
        digest = hashlib.sha256(dest.read_bytes()).hexdigest()
        if digest != VIDEO_HASH:
            raise RuntimeError("The downloaded sample does not match the reference SHA-256")
        print(f"Verified {dest.stat().st_size} MP4 bytes in {activity.finished} requests, SHA-256 {digest}")


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("route", choices=("direct", "dns-control", "ech", "https", "environment", "tor"))
    parser.add_argument("--interface", default="", help="Network interface or source IP for non-Tor routes")
    parser.add_argument("--pq-mode", choices=PQ_MODES, default="prefer")
    args = parser.parse_args()
    if args.route == "dns-control" and args.pq_mode == "strict":
        parser.error("Strict requires encrypted DNS and cannot run the cleartext control")
    route = args.route
    proxy = None
    if route == "https":
        proxy = os.environ.get("PORNFETCH_TEST_HTTPS_PROXY")
        if not proxy or urlsplit(proxy).scheme != "https":
            parser.error("Set PORNFETCH_TEST_HTTPS_PROXY to the test HTTPS proxy URL")
    if route == "environment":
        gateway = os.getenv("https_proxy") or os.getenv("HTTPS_PROXY") or ""
        if urlsplit(gateway).scheme != "https" or os.getenv("no_proxy") or os.getenv("NO_PROXY"):
            parser.error("Set an HTTPS gateway in HTTPS_PROXY and clear NO_PROXY for this test")
    with tempfile.TemporaryDirectory() as directory:
        folder = Path(directory)
        runtime.directory = folder / "tor"
        try:
            await exercise(route, folder, proxy, args.interface, args.pq_mode)
        finally:
            await asyncio.to_thread(runtime.stop)


if __name__ == "__main__":
    asyncio.run(main())
