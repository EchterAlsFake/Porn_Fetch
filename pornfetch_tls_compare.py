#!/usr/bin/env python3
"""Safe, read-only TLS comparison for Porn Fetch primary licensing endpoint.

Run from the Porn_Fetch Git checkout: uv run python pornfetch_tls_compare.py
No license keys or local license databases are read or transmitted.
Only the public / endpoint is requested, and TLS verification is never disabled.
"""
import asyncio
from types import SimpleNamespace

from curl_cffi.requests import AsyncSession

from src.licensing.transport import LicensingCore

URL = "https://licenses.pornfetch.to/"


def summary(label, response=None, error=None):
    if error is not None:
        print(f"{label}: {type(error).__name__}, curl_code={getattr(error, 'code', None)}", flush=True)
    else:
        print(f"{label}: HTTP {response.status_code}", flush=True)


async def raw_probe(label, impersonate=None):
    try:
        async with AsyncSession(trust_env=False, impersonate=impersonate, http_version="v2") as session:
            response = await session.get(URL, proxy="", verify=True, timeout=(5, 15),
                                         allow_redirects=False, http_version="v2")
            summary(label, response=response)
    except Exception as error:
        summary(label, error=error)


async def core_probe(label, *, impersonate_override=False):
    core = LicensingCore(SimpleNamespace(service_transport="direct"))
    if impersonate_override:
        core.configuration.impersonation = None
    try:
        response = await core.request(URL, method="GET", timeout=(5, 15), allow_redirects=False)
        summary(label, response=response)
    except Exception as error:
        summary(label, error=error)
    finally:
        await core.close()


async def main():
    await raw_probe("RAW/default", impersonate=None)
    await raw_probe("RAW/Chrome", impersonate="chrome")
    await core_probe("LICENSING/default")
    await core_probe("LICENSING/without-Chrome", impersonate_override=True)
    print("Done. No licenses, database files or Caddy settings were changed.")


if __name__ == "__main__":
    asyncio.run(main())
