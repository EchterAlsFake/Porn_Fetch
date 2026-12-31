"""Read one explicitly scoped browser cookie jar at a time."""
from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from http.cookiejar import CookieJar

from .account_capabilities import ACCOUNT_PROVIDERS, account_provider_key

logger = logging.getLogger(__name__)
BROWSERS = ("chrome", "firefox", "edge", "brave", "opera", "vivaldi", "safari", "librewolf")


def read_browser_cookies(provider: str, *, browser_name: str) -> CookieJar:
    """Filter the loader's substring matches before any cookie loses its domain."""
    definition = ACCOUNT_PROVIDERS[account_provider_key(provider)]
    name = browser_name.strip().casefold()
    if name not in BROWSERS:
        raise ValueError("Unsupported browser")
    try:
        import browser_cookie3
    except ImportError:
        return CookieJar()

    loader = getattr(browser_cookie3, name, None)
    if loader is None:
        return CookieJar()
    host = definition.browser_cookie_parent or definition.cookie_host
    result = CookieJar()
    try:
        for cookie in loader(domain_name=host):
            if definition.accepts_cookie_domain(cookie.domain or "", browser=True) and not cookie.is_expired():
                result.set_cookie(cookie)
    except Exception as error:
        # A locked profile or keychain failure must not return a partial session.
        logger.debug("Skipping %s browser import (%s)", name, type(error).__name__)
        return CookieJar()
    return result


async def browser_sessions(provider: str, browser_name: str | None = None) -> AsyncIterator[tuple[str, CookieJar]]:
    """Stop reading profiles as soon as the caller accepts a session."""
    names = (browser_name.strip().casefold(),) if browser_name is not None else BROWSERS
    for name in names:
        jar = await asyncio.to_thread(read_browser_cookies, provider, browser_name=name)
        if jar:
            yield name, jar
