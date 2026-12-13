"""Privacy-preserving desktop status. Counters live only for the active operation."""
import time
from contextlib import contextmanager

from PySide6.QtCore import Property, QObject, QTimer, Signal

from src.shared.errors import SNILeak
from src.shared.network_policy import Connection, FAIL_CLOSED_PROXY
from src.shared.transfer_activity import Activity, observe


def media_route(config):
    """Report the applied route. A configured proxy isn't a connectivity check."""
    if config.service_transport == "tor_all":
        return "tor"
    if config.proxy == FAIL_CLOSED_PROXY or (config.proxy and getattr(config, "require_ech", False)):
        return "unavailable"
    if getattr(config, "require_protected_connection", False) or getattr(config, "pq_mode", "") == "strict":
        try:
            Connection.from_settings(config)
        except SNILeak:
            return "unavailable"
    if getattr(config, "require_ech", False):
        return "ech_required"
    return "proxy" if config.proxy else "default"


class LiveStatus(QObject):
    changed = Signal()

    def __init__(self, backend, config):
        super().__init__(backend)
        self._backend = backend
        self._config = config
        self._transfers = Activity()
        self._downloads = 0
        self._speed = 0
        self._sample_at = time.monotonic()
        self._logins = {}
        self._result = ""
        self._snapshot = {}
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.refresh)
        self._clear = QTimer(self, singleShot=True, interval=6000)
        self._clear.timeout.connect(self._clear_result)
        backend.accountStateChanged.connect(self.refresh)
        self.refresh()

    @Property("QVariantMap", notify=changed)
    def snapshot(self):
        return self._snapshot

    def _clear_result(self):
        self._result = ""
        self.refresh()

    def watch_login(self, task, key, phase, activity):
        self._logins[task] = (phase, activity)

        def done(completed):
            self._logins.pop(completed)
            state = self._backend._account_states.get(key, {})
            if not completed.cancelled():
                ok = state.get("phase") == "connected" and not state.get("error")
                self._result = "" if ok else "failed"
                if not ok:
                    self._clear.start()
            self.refresh()

        task.add_done_callback(done)
        self.refresh()

    @contextmanager
    def download(self):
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

    def refresh(self):
        now = time.monotonic()
        elapsed = now - self._sample_at
        if self._downloads and elapsed >= 0.9:
            self._speed = round(self._transfers.received / elapsed)
            self._transfers.received = 0
            self._sample_at = now

        phase, activity = next(reversed(self._logins.values()), (self._result, None))
        snapshot = {
            "phase": phase,
            "started": activity.started if activity else 0,
            "finished": activity.finished if activity else 0,
            "connected": sum(state.get("phase") == "connected" for state in self._backend._account_states.values()),
            "speed": self._speed,
            "media": media_route(self._config),
        }
        if snapshot != self._snapshot:
            self._snapshot = snapshot
            self.changed.emit()
        interval = 200 if self._logins else 1000
        if not self._logins and not self._downloads:
            self._timer.stop()
        elif not self._timer.isActive() or self._timer.interval() != interval:
            self._timer.start(interval)
