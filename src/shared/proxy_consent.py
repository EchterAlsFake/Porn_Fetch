"""One deliberate decision for one proxy. Never use wall time for the wait."""
from __future__ import annotations

import hashlib
import math
import time

WAIT_SECONDS = 30


def proxy_scope(proxy: str, auth: str = "") -> str:
    """Bind persisted consent to one exact configuration without duplicating secrets."""
    return hashlib.sha256(f"v1\0{proxy}\0{auth}".encode()).hexdigest() if proxy else ""


class ProxyConsent:
    def __init__(self):
        self.reset()

    def reset(self):
        self._scope = ""
        self._deadline = None
        self._tested = False

    def begin(self, proxy: str):
        self.reset()
        self._scope = proxy_scope(proxy)
        self._deadline = time.monotonic() + WAIT_SECONDS

    def remaining(self, proxy: str) -> int:
        if not self._scope or self._scope != proxy_scope(proxy) or self._deadline is None:
            return WAIT_SECONDS
        return max(0, math.ceil(self._deadline - time.monotonic()))

    def start_retry(self, proxy: str) -> bool:
        """Only the latest retry can authorize saving an exception."""
        self._tested = False
        return self.remaining(proxy) == 0

    def tested(self, proxy: str):
        self._tested = self.remaining(proxy) == 0

    def consume(self, proxy: str) -> bool:
        accepted = self._tested and self.remaining(proxy) == 0
        self.reset()
        return accepted
