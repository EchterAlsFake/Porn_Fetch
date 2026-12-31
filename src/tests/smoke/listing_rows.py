"""Live public listing check. Run with python -m src.tests.smoke.listing_rows."""
from __future__ import annotations

import argparse
import asyncio
import json
import time
from contextlib import aclosing
from urllib.parse import urlsplit

from base_api import BaseCore, ErrorMode, ResultOrder, make_iterator_config
from base_api.modules.config import RuntimeConfig

from src.shared.media_listing import listing_video
from src.shared.provider_routing import (
    PROVIDER_MODULES,
    ContentKind,
    container_stream,
    provider_client_class,
    resolve_container,
    route_url,
    unwrap_scrape_result,
)
from src.shared.public_media import listed_value, restricted_media
from src.tests.collection_cases import collection_cases


class ListingCore(BaseCore):
    """Observe real requests. A listing must never start a media transfer."""

    def __init__(self):
        config = RuntimeConfig()
        config.request_attempts = 1
        config.timeout = 20
        super().__init__(config)
        self.requests = 0
        self.received = 0

    async def request(self, url, *args, **kwargs):
        path = urlsplit(str(url)).path.lower()
        if path.endswith((".mp4", ".ts", ".m4s", ".m3u8", ".webm", ".mov")):
            raise AssertionError("Unexpected media request while listing videos")
        self.requests += 1
        response = await super().request(url, *args, **kwargs)
        self.received += len(response.content)
        return response


async def check(provider, url):
    options = make_iterator_config(
        load_specific_sources=(), order=ResultOrder.ORIGINAL,
        page_error_mode=ErrorMode.RAISE, item_error_mode=ErrorMode.RAISE,
    )
    async with ListingCore() as core:
        client = provider_client_class(provider)(core=core)
        start = time.perf_counter()
        if provider == "xfreehd":
            stream = client.search(query="natural", pages=1, iterator_config=options)
        elif provider == "porn":
            # Inspect the native cards. The app removes outbound referrals.
            channel = await client.get_channel(url, load_html=False)
            stream = channel.videos(pages=1, iterator_config=options)
        else:
            route = route_url(url, container_kind=ContentKind.PROFILE)
            target = await resolve_container(client, route, pages=1, iterator_config=options, listing_only=True)
            stream = container_stream(target, provider=provider, pages=1, iterator_config=options)

        rows = authors = durations = thumbs = referrals = restricted = 0
        first = None
        async with aclosing(stream):
            async for result in stream:
                item = unwrap_scrape_result(result)
                if item.loaded_sources:
                    raise AssertionError("A listing item loaded detail sources")
                if restricted_media(item):
                    restricted += 1
                    continue
                if provider == "porn" and urlsplit(item.link_url or "").path.startswith("/out/"):
                    if listed_value(item, "is_playable") is not False:
                        raise AssertionError("Unmarked outbound referral")
                    referrals += 1
                    continue
                row = listing_video(item, provider)
                if not row or row.qualities or row.source_video is not None:
                    raise AssertionError("Expected a deferred public row")
                if first is None:
                    first = round(1000 * (time.perf_counter() - start), 1)
                rows += 1
                authors += bool(row.author)
                durations += row.length is not None
                thumbs += bool(row.thumbnail_url)
        if not rows and not referrals:
            raise AssertionError("No public cards found")
        return dict(rows=rows, referrals=referrals, restricted=restricted, authors=authors,
                    durations=durations, thumbnails=thumbs, first_ms=first,
                    page_ms=round(1000 * (time.perf_counter() - start), 1),
                    requests=core.requests, response_bytes=core.received)


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider", action="append", choices=sorted(PROVIDER_MODULES))
    args = parser.parse_args()
    cases = collection_cases({
        "xnxx.model": "https://www.xnxx.com/porn-maker/erotikvonnebenan",
        "xvideos.model": "https://de.xvideos.com/channels/teddy_tarantino",
        "porn.model": "https://www.porn.com/bratty-sis",
    })
    targets = {c["provider"]: c["url"] for c in cases if c["kind"] == "model" and c["status"] == "AUTOMATED"}
    targets["xfreehd"] = None
    failed = False
    for provider in args.provider or targets:
        if provider not in targets:
            print(json.dumps(dict(provider=provider, status="manual")))
            continue
        try:
            result = await check(provider, targets[provider])
        except Exception as error:
            failed = True
            result = dict(error=type(error).__name__)
            if isinstance(error, AssertionError):
                result["reason"] = str(error)
        print(json.dumps(dict(provider=provider, **result)), flush=True)
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
