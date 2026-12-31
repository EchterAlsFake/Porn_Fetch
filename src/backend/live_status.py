"""Privacy-preserving desktop status. Counters live only for the active operation."""
from __future__ import annotations

import time
from asyncio import Task
from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING

from PySide6.QtCore import Property, QObject, QTimer, Signal

from src.shared.encrypted_dns import resolver_endpoint
from src.shared.errors import SNILeak
from src.shared.media_routing import media_connection, require_network_choice
from src.shared.post_quantum import mode_for, require_backend
from src.shared.route_guard import guard_for
from src.shared.transfer_activity import Activity, observe

if TYPE_CHECKING:
    from base_api.modules.config import RuntimeConfig

    from src.backend.application import Backend

LOGIN_INTERVAL_MS = 200
DOWNLOAD_INTERVAL_MS = 1000
FAILURE_DISPLAY_MS = 6000
# Allow a slightly early Qt timer tick without halving the sampling frequency.
MIN_SAMPLE_SECONDS = 0.9


def media_route(config: RuntimeConfig) -> str:
    """Report the applied route. A configured proxy isn't a connectivity check."""
    try:
        if guard := guard_for(config):
            guard.check()
        if config.service_transport == "tor_all":
            # All-traffic Tor replaces the proxy and DNS settings at request time.
            require_network_choice(config)
            if mode_for(config) == "strict":
                require_backend()
            return "tor"
        route = media_connection(config)
        if route.resolver:
            resolver_endpoint(route.resolver)
    except (SNILeak, ValueError):
        return "unavailable"
    if getattr(config, "require_ech", False):
        return "ech_required"
    return "proxy" if config.proxy else "default"


class LiveStatus(QObject):
    changed = Signal()

    def __init__(self, backend: Backend, config: RuntimeConfig) -> None:
        super().__init__(backend)
        self._backend = backend
        self._config = config
        self._transfers = Activity()
        self._downloads = 0
        self._speed = 0
        self._sample_at = time.monotonic()
        self._logins: dict[Task, tuple[str, Activity]] = {}
        self._failed: set[str] = set()
        self._connected = sum(backend.accountLoginStatus.values())
        self._media = media_route(config)
        self._snapshot: dict[str, int | str] = {}
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.refresh)
        self._clear = QTimer(self, singleShot=True, interval=FAILURE_DISPLAY_MS)
        self._clear.timeout.connect(self._clear_result)
        backend.accountStateChanged.connect(self._refresh_accounts)
        self.refresh()

    @Property("QVariantMap", notify=changed)
    def snapshot(self) -> dict[str, int | str]:
        return self._snapshot

    def refresh_route(self) -> None:
        self._media = media_route(self._config)
        self.refresh()

    def _refresh_accounts(self) -> None:
        self._connected = sum(self._backend.accountLoginStatus.values())
        self.refresh()

    def _clear_result(self) -> None:
        self._failed.clear()
        self.refresh()

    def watch_login(self, task: Task, key: str, phase: str, activity: Activity) -> None:
        # Show failures for a full interval after all overlapping operations finish.
        self._clear.stop()
        self._logins[task] = (phase, activity)

        def done(completed: Task) -> None:
            self._logins.pop(completed)
            if not completed.cancelled():
                if self._backend.account_operation_succeeded(key):
                    self._failed.discard(key)
                else:
                    self._failed.add(key)
            if self._failed and not self._logins:
                self._clear.start()
            self._refresh_accounts()

        task.add_done_callback(done)
        self.refresh()

    @contextmanager
    def download(self) -> Iterator[None]:
        if not self._downloads:
            self._sample_at = time.monotonic()
            self._transfers = Activity()
        self._downloads += 1
        self.refresh()
        try:
            with observe(self._transfers):
                yield
        finally:
            self._downloads -= 1
            if not self._downloads:
                self._speed = 0
            self.refresh()

    def refresh(self) -> None:
        now = time.monotonic()
        elapsed = now - self._sample_at
        if self._downloads and elapsed >= MIN_SAMPLE_SECONDS:
            self._speed = round(self._transfers.received / elapsed)
            self._transfers.received = 0
            self._sample_at = now

        phase = "failed" if self._failed else ""
        if self._logins:
            phase = next(reversed(self._logins.values()))[0]
        snapshot = {
            "phase": phase,
            "started": sum(activity.started for _, activity in self._logins.values()),
            "finished": sum(activity.finished for _, activity in self._logins.values()),
            "connected": self._connected,
            "speed": self._speed,
            "media": self._media,
        }
        if snapshot != self._snapshot:
            self._snapshot = snapshot
            self.changed.emit()
        interval = LOGIN_INTERVAL_MS if self._logins else DOWNLOAD_INTERVAL_MS
        if not self._logins and not self._downloads:
            self._timer.stop()
        elif not self._timer.isActive() or self._timer.interval() != interval:
            self._timer.start(interval)
