"""Pace live diagnostic requests and stop on provider access restrictions."""
from __future__ import annotations

import asyncio
import logging
import math
import re
from collections.abc import Awaitable, Callable
from contextlib import contextmanager
from contextvars import ContextVar
from functools import partial
from urllib.parse import urlsplit

from base_api.modules.static_functions import parse_retry_after

from src.shared.network_policy import request_wrapper


def extend_timeout_for_wait(timeout: asyncio.Timeout | None, seconds: float) -> None:
    if timeout is not None and not timeout.expired():
        deadline = timeout.when()
        if deadline is not None:
            timeout.reschedule(deadline + seconds)


def access_control_kind(status, html="", *, expected_private_denial=False):
    # A challenge on a 429 must stop immediately, before any rate-limit retry.
    if html:
        if re.search(r"<title[^>]*>\s*(?:captcha|just a moment|security verification|verify you are human)", html, re.I):
            return "interactive-challenge"
        if 'onload="go()"' in html or "onload='go()'" in html:
            return "javascript-challenge"
    if status == 429:
        return "rate-limit"
    if status == 451:
        return "regional-access-control"
    if status in (401, 403) and not expected_private_denial:
        return "access-denied"
    return None


def _native_pornhub_math_challenge(url, response_url, status, html):
    if status != 200 or 'onload="go()"' not in html:
        return False
    for address in (url, response_url or url):
        parsed = urlsplit(str(address))
        host = parsed.hostname or ""
        if parsed.scheme != "https" or not (host == "pornhub.com" or host.endswith(".pornhub.com")):
            return False
    # Recognize the payload accepted by BaseCore; arithmetic, cookies and retries
    # stay entirely in the native handler. Unknown go() pages remain blocked.
    return re.search(r'go\(\).*?{(.*?)n=l.*?KEY.*?s\+":(\d+):', html, re.DOTALL) is not None


class AccountAccessStopped(asyncio.CancelledError):
    """Stop access denials and unsupported/interactive challenges before native retries."""


class AccountAccessGuard:
    def __init__(self, *, initial_delay=0.0, cooldown=30.0, recovery_delay=5.0, max_rate_retries=2,
                 max_rate_wait: float | None = None,
                 on_wait: Callable[[float], None] | None = None,
                 on_rate_limit: Callable[[dict], None] | None = None):
        self.blocked: dict[str, str | int | None] | None = None
        self._private_probe = ContextVar("private_denial_probe", default=False)
        self.request_delay = max(0.0, float(initial_delay))
        self.cooldown = max(30.0, float(cooldown))
        self.recovery_delay = max(5.0, float(recovery_delay))
        self.max_rate_retries = max(0, int(max_rate_retries))
        self.rate_limit_events = []
        self.max_rate_wait = max_rate_wait
        self.native_challenge_events = []
        self.total_wait_seconds = 0.0
        self.on_wait, self.on_rate_limit = on_wait, on_rate_limit
        self._request_lock = asyncio.Lock()
        self._next_request = 0.0
        self._clock = lambda: asyncio.get_running_loop().time()
        self._sleep: Callable[[float], Awaitable[None]] = asyncio.sleep

    @staticmethod
    def may_retry(method, url):
        if method.upper() in {"GET", "HEAD", "OPTIONS"}:
            return True
        # These provider POST endpoints only read account lists. Never replay
        # password submissions or other mutations automatically.
        return method.upper() == "POST" and re.fullmatch(
            r"/(?:history|videos-i-like|watch-later)/\d+/?", urlsplit(str(url)).path,
        ) is not None

    async def wait_for_turn(self):
        delay = max(0.0, self._next_request - self._clock())
        if delay:
            if self.on_wait is not None:
                self.on_wait(delay)
            started = self._clock()
            try:
                await self._sleep(delay)
            finally:
                self.total_wait_seconds += max(0.0, self._clock() - started)

    def raise_if_blocked(self):
        if self.blocked is not None:
            raise AccountAccessStopped("Account diagnostics stopped at an access control")

    @contextmanager
    def monitor(self):
        """Apply the guard to this workflow and its child tasks, including new sessions."""
        with request_wrapper.set(self.wrap_request):
            yield

    @contextmanager
    def private_denial_probe(self):
        with self._private_probe.set(True):
            yield

    def wrap_request(self, send):
        """Accept either the real transport or a protocol fixture."""
        return partial(self._request, send)

    async def _request(self, send, method, url, **kwargs):
        # Serialize actual transfers across cores. Redirects and DNS fallbacks
        # enter separately, after the previous transfer releases this lock.
        async with self._request_lock:
            for attempt in range(self.max_rate_retries + 1):
                self.raise_if_blocked()
                await self.wait_for_turn()
                response = await send(method, url, **kwargs)
                kind = self._classify(url, response)
                if kind is None:
                    self._next_request = self._clock() + self.request_delay
                    return response

                # Release a rejected streamed response before retrying or stopping.
                if kwargs.get("stream"):
                    if stop := getattr(response, "quit_now", None):
                        stop.set()
                    await response.aclose()
                if kind == "rate-limit" and self._retry_after_limit(method, url, response, attempt):
                    continue
                self.blocked = {"kind": kind, "http_status": response.status_code, "host": urlsplit(str(url)).hostname}
                self.raise_if_blocked()

    def _classify(self, url, response):
        content_type = response.headers.get("content-type", "").casefold()
        html = response.text if not content_type or "html" in content_type else ""
        kind = access_control_kind(response.status_code, html, expected_private_denial=self._private_probe.get())
        if kind == "javascript-challenge" and _native_pornhub_math_challenge(
            url, getattr(response, "url", None), response.status_code, html,
        ):
            self.native_challenge_events.append({
                "kind": "pornhub-math-challenge", "http_status": response.status_code,
                "host": urlsplit(str(url)).hostname, "handler": "eaf_base_api",
            })
            return None
        return kind

    def _retry_after_limit(self, method, url, response, attempt):
        retry_after = parse_retry_after(logging.getLogger("account-rate-control"), response)
        if retry_after is None or not math.isfinite(retry_after):
            retry_after = 0.0
        delay = max(self.cooldown, retry_after)
        self.request_delay = max(self.request_delay, self.recovery_delay)
        # Never shorten the server's wait to fit the diagnostic's time budget.
        retry = (self.may_retry(method, url) and attempt < self.max_rate_retries
                 and (self.max_rate_wait is None or delay <= self.max_rate_wait))
        event = {"host": urlsplit(str(url)).hostname, "http_status": 429,
                 "attempt": attempt + 1, "retry": retry,
                 "wait_seconds": delay if retry else 0.0,
                 "retry_after_seconds": retry_after, "request_delay_seconds": self.request_delay}
        self.rate_limit_events.append(event)
        if self.on_rate_limit is not None:
            self.on_rate_limit(event)
        self._next_request = self._clock() + delay
        return retry
