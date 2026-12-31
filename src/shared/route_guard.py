"""Revoke live HTTP transfers when the app changes route. No background probes."""
from __future__ import annotations

import asyncio
from contextlib import contextmanager
from contextvars import ContextVar

from curl_cffi import CurlError
from curl_cffi.requests import AsyncSession

from .errors import SNILeak
from .tor_runtime import TorLaunchError, TorUnavailable


class RouteGuard:
    """One generation of connections, including streams and queued curl handles."""

    def __init__(self):
        self.revoked = False
        self._active = set()

    def __deepcopy__(self, _memo):
        return self

    def check(self):
        if self.revoked:
            raise SNILeak("The connection changed. Retry with a fresh session.")

    def watch(self, session):
        self.check()
        if not isinstance(session, AsyncSession) or getattr(session, "_pf_guard", None) is self:
            return
        if isinstance(getattr(session, "_pf_guard", None), RouteGuard):
            raise SNILeak("The connection changed. Retry with a fresh session.")
        # The request coroutine returns at the response headers for streaming
        # calls. Track the real curl future through the final body byte.
        multi = session.acurl
        submit = multi.add_handle

        def guarded_submit(curl):
            self.check()
            future = submit(curl)
            entry = (multi, curl, future)
            self._active.add(entry)
            future.add_done_callback(lambda _: self._active.discard(entry))
            return future

        multi.add_handle = guarded_submit
        session._pf_guard = self

    def revoke(self):
        self.revoked = True
        for multi, curl, future in tuple(self._active):
            if not future.done():
                multi.set_exception(curl, CurlError("Network route changed", 42))
        self._active.clear()


def guard_for(settings):
    guard = getattr(settings, "route_guard", None)
    return guard if isinstance(guard, RouteGuard) else None


# A base downloader can turn network exceptions into a missing-segments
# report. Keep this failure signal task-local, including range and HLS workers.
_current = ContextVar("protected_transfer", default=None)


def interrupted(error):
    attempt = _current.get()
    if attempt is None:
        return
    if isinstance(error, CurlError) and error.code in {5, 6, 7, 16, 18, 28, 45, 52, 55, 56, 92, 97}:
        attempt.offline = True
    if isinstance(error, TorUnavailable) and not isinstance(error, TorLaunchError):
        attempt.offline = True


class ProtectedTransfer:
    """Back off only after transport failures. Cancellation always wins."""

    def __init__(self, stop):
        self.stop = stop
        self.delay = 1
        self.offline = False

    @contextmanager
    def attempt(self):
        self.offline = False
        token = _current.set(self)
        try:
            yield
        finally:
            _current.reset(token)

    async def retry(self):
        try:
            await asyncio.wait_for(self.stop.wait(), timeout=self.delay)
        except TimeoutError:
            self.delay = min(30, self.delay * 2)
        return not self.stop.is_set()
