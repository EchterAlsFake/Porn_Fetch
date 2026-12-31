"""Forward Android's native installer results to the update notification flow."""
import json
import logging
from pathlib import Path

from PySide6.QtCore import QFileSystemWatcher, QObject, QTimer, Signal, Slot

logger = logging.getLogger(__name__)


class AndroidInstallResults(QObject):
    installResult = Signal(str)
    installOutcome = Signal(str, str)

    def __init__(self, directory: Path, parent=None):
        super().__init__(parent)
        self._result = directory / "install-result.json"
        self._claimed = self._result.with_suffix(".processing")
        self._watcher = QFileSystemWatcher(self)
        self._watcher.directoryChanged.connect(self.consume)

    def start(self):
        """Subscribe before the initial scan, once both consumers are connected."""
        if not self._watcher.addPath(str(self._result.parent)):
            logger.warning("Cannot watch Android installer results. Checking periodically.")
            timer = QTimer(self)
            timer.timeout.connect(self.consume)
            timer.start(5000)
        # A previous process may have exited after claiming a result.
        if self._claimed.exists():
            self._read_claimed()
        self.consume()

    @Slot()
    def consume(self):
        # The native writer replaces the same filename. Claim this version so
        # removing it cannot discard a newer result published during the read.
        try:
            self._result.replace(self._claimed)
        except FileNotFoundError:
            return
        except OSError:
            logger.warning("Could not claim Android installer result.")
            return
        self._read_claimed()

    def _read_claimed(self):
        try:
            value = json.loads(self._claimed.read_text(encoding="utf-8"))
            if not isinstance(value, dict) or value.get("state") not in ("permission", "confirmation", "error"):
                raise ValueError
            message = value.get("message")
            if not isinstance(message, str) or not message.strip():
                raise ValueError
        except OSError:
            logger.warning("Could not read Android installer result.")
            return
        except (ValueError, RecursionError):
            logger.warning("Ignoring malformed Android installer result.")
        else:
            self.installResult.emit(message)
            self.installOutcome.emit("error" if value["state"] == "error" else "info", message)
        try:
            self._claimed.unlink(missing_ok=True)
        except OSError:
            logger.warning("Could not remove processed Android installer result.")
