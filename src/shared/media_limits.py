"""Respect a host's long Retry-After without keeping a worker asleep."""
from __future__ import annotations

import math
import time
from contextlib import contextmanager
from contextvars import ContextVar
from urllib.parse import urlsplit

from base_api.modules.errors import DownloadCancelled, DownloadFailed, RateLimitError
from base_api.modules.static_functions import parse_retry_after

# A segment/range worker must stop the pool, not trigger its per-part retries.
# Some native workers turn cancellation into a failed report, so remember the
# original rate limit in the enclosing operation until all workers have joined.
_operation: ContextVar[list[RateLimitError] | None] = ContextVar("media_rate_limit", default=None)


@contextmanager
def report_rate_limit():
    if _operation.get() is not None:
        yield
        return
    errors = []
    token = _operation.set(errors)
    try:
        try:
            yield
        except (DownloadCancelled, DownloadFailed) as exc:
            if errors:
                raise errors[0] from exc
            raise
        if errors:
            raise errors[0]
    finally:
        _operation.reset(token)


def _defer(seconds):
    message = "The website is limiting requests. Please try again later."
    if seconds is not None:
        message = f"The website is limiting requests. Retry in {math.ceil(seconds)} seconds."
    error = RateLimitError(message, url="", retry_after=seconds)
    errors = _operation.get()
    if errors is None:
        raise error
    if not errors:
        errors.append(error)
    raise DownloadCancelled(message)


class HostCooldowns:
    """One public provider core and its redirect, DNS and retry sessions."""

    def __init__(self):
        self._deadlines = {}

    def check(self, url):
        if not self._deadlines:
            return
        host = (urlsplit(url).hostname or "").rstrip(".")
        deadline = self._deadlines.get(host)
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining > 0:
                _defer(remaining)
            del self._deadlines[host]

    def observe(self, url, response, max_delay, logger):
        if getattr(response, "status_code", None) != 429:
            return
        seconds = parse_retry_after(logger, response)
        if seconds is None or seconds <= max_delay:
            return  # Keep the provider's normal short retry policy.
        if not math.isfinite(seconds):
            _defer(None)
        host = (urlsplit(url).hostname or "").rstrip(".")
        now = time.monotonic()
        # A CDN can rotate host names. Retire expired hosts even if never requested again.
        self._deadlines = {name: end for name, end in self._deadlines.items() if end > now}
        deadline = max(now + seconds, self._deadlines.get(host, 0))
        self._deadlines[host] = deadline
        _defer(deadline - now)
