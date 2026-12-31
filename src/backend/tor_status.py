"""Present Tor runtime progress and separate service notices on the Qt thread."""
import time

from PySide6.QtCore import Property, QObject, Signal, Slot

from src.shared import service_transport
from src.shared.tor_runtime import TOR_BINARY_MISSING_MESSAGE, runtime


class TorStatus(QObject):
    _previous_hooks = {}
    changed = Signal()
    received = Signal(str, int)
    failureReceived = Signal(str, object)
    failure = Signal(str)
    noticeCleared = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._state = "idle"
        self._text = self.tr("Tor starts when a routed request needs it.")
        self.resetFailureNotice()
        self.received.connect(self._receive)
        self.failureReceived.connect(self._failure)
        self._listen(runtime, "progress", self.received.emit)
        self._listen(service_transport, "failure_listener", self.failureReceived.emit)
        if runtime.state != "stopped":
            self._receive(runtime.state, runtime.percent)

    def _listen(self, owner, name, callback):
        hooks = self._previous_hooks
        hooks[callback] = getattr(owner, name)
        setattr(owner, name, callback)

        def restore():
            previous = hooks.pop(callback)
            if getattr(owner, name) is callback:
                setattr(owner, name, previous)
            # Overlapping engines can be destroyed in either order. Never
            # restore a dead adapter when its replacement is later closed.
            for other, predecessor in hooks.items():
                if predecessor is callback:
                    hooks[other] = previous

        self.destroyed.connect(restore)

    @Slot(str, int)
    def _receive(self, state, percentage):
        if state == "missing":
            state = "error"
            text = self.tr(TOR_BINARY_MISSING_MESSAGE)
            self._failure(TOR_BINARY_MISSING_MESSAGE, None)
        elif state == "error":
            text = self.tr("Tor is unavailable. No direct connection was attempted.")
        elif state == "ready":
            text = self.tr("Connected through Tor.")
            if self._notice_source is None:
                self._clear_notice()
        elif state == "stopped":
            text = self.tr("Tor is stopped.")
        elif state == "connecting":
            progress = max(0, min(100, percentage))
            text = self.tr("Connecting to Tor… %1%").replace("%1", str(progress))
        else:
            return

        if (state, text) != (self._state, self._text):
            self._state, self._text = state, text
            self.changed.emit()

    @Property(str, notify=changed)
    def state(self):
        return self._state

    @Property(str, notify=changed)
    def text(self):
        return self._text

    @Slot(str, object)
    def _failure(self, message, source):
        if not message:
            if source is self._notice_source:
                self._clear_notice()
            return

        self._notice_source = source
        now = time.monotonic()
        if message != self._last_failure or now - self._last_notice_at >= 60:
            self._last_failure, self._last_notice_at = message, now
            if message == TOR_BINARY_MISSING_MESSAGE:
                self.failure.emit(self.tr(message))
            else:
                self.failure.emit("\n\n".join(self.tr(part) for part in message.split("\n\n")))

    def _clear_notice(self):
        if self._last_failure:
            self.resetFailureNotice()
            self.noticeCleared.emit()

    @Slot()
    def resetFailureNotice(self):
        self._notice_source = None
        self._last_failure = ""
        self._last_notice_at = float("-inf")
