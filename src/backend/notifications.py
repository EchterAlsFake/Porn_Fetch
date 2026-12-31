"""GUI-owned, bounded session feedback. Publishing never enters a local event loop."""

from __future__ import annotations

import hashlib
from datetime import datetime
from time import monotonic

from PySide6.QtCore import Property, QObject, Qt, Signal, Slot
from PySide6.QtGui import QGuiApplication

from src.shared.access import FREE_COLLECTION_PREVIEW
from src.shared.error_reporting import redact_log_text

HISTORY_LIMIT = 50
ANNOUNCEMENT_WINDOW_MS = 650


def public_message(value: object) -> str:
    """Messages and clipboard support must not expose URLs, credentials or tracebacks."""
    text = str(value or "").split("Traceback (most recent call last):", 1)[0]
    text = text.split("Debug for GitHub", 1)[0]
    return redact_log_text(text, hide_urls=True).strip()[:3000]


class NotificationCenter(QObject):
    entriesChanged = Signal()
    entryCountChanged = Signal()
    latestChanged = Signal()
    restartRequiredChanged = Signal()
    shuttingDownChanged = Signal()
    pendingDecisionChanged = Signal()
    announced = Signal(str, bool)
    systemRequested = Signal(str)
    decisionAccepted = Signal(str)
    decisionRejected = Signal(str)
    directRequested = Signal(str, str)
    restartPrompt = Signal()
    networkRuntimeError = Signal()

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.settings = settings
        self._entries: dict[tuple, dict] = {}
        self._displayed: dict[str, dict] = {}
        self._next_id = 0
        self._latest = None
        self._urgent_until = 0.0
        self._completed = 0
        self._restart = False
        self._shutting_down = False
        self._decisions = []
        settings.anonymousModeChanged.connect(self._privacy_changed)
        # Python's unraisable hook can run on a worker or during garbage collection.
        self.networkRuntimeError.connect(self._network_runtime_error, Qt.ConnectionType.QueuedConnection)

    @Slot()
    def _network_runtime_error(self):
        if not self._shutting_down:
            self.publish(
                self.tr("An asynchronous network operation is unsupported by QtAsyncio. "
                        "Check whether scripts/patch_qtasyncio.py was applied to the virtual environment."),
                severity="error", key="network-runtime",
            )

    @Property(int, constant=True)
    def announcementWindow(self):
        return ANNOUNCEMENT_WINDOW_MS

    @Property(int, notify=entryCountChanged)
    def entryCount(self):
        return len(self._entries)

    def _history(self):
        return [dict(entry) for entry in reversed(self._entries.values())]

    entries = Property("QVariantList", _history, notify=entriesChanged)

    @Slot(result="QVariantList")
    def activity_snapshot(self):
        """Pin the sanitized revisions for copying while Activity is open."""
        entries = self._history()
        self._displayed = {entry["id"]: entry for entry in entries}
        return entries

    @Slot()
    def release_snapshot(self):
        self._displayed.clear()

    @Slot()
    def clear_displayed(self):
        """Clear only the occurrences in the open Activity view."""
        displayed, self._displayed = self._displayed, {}
        matches = [(group, entry) for group, entry in self._entries.items() if entry["id"] in displayed]
        if not matches:
            return
        previous_count = len(self._entries)
        for group, entry in matches:
            entry["count"] -= displayed[entry["id"]]["count"]
            if not entry["count"]:
                del self._entries[group]
        if self._latest and self._latest["id"] in displayed:
            if self._latest["count"]:
                self.latestChanged.emit()
            else:
                self.dismiss()
        self.entriesChanged.emit()
        if previous_count != len(self._entries):
            self.entryCountChanged.emit()

    @Property("QVariantMap", notify=latestChanged)
    def latest(self):
        return dict(self._latest) if self._latest else {}

    @Property(bool, notify=restartRequiredChanged)
    def restartRequired(self):
        return self._restart

    @Property(bool, notify=shuttingDownChanged)
    def shuttingDown(self):
        return self._shutting_down

    @Property("QVariantMap", notify=pendingDecisionChanged)
    def pendingDecision(self):
        return dict(self._decisions[0]) if self._decisions else {}

    def request_decision(self, action, title, message):
        if not any(item["action"] == action for item in self._decisions):
            self._decisions.append({"action": action, "title": title, "message": message})
            if len(self._decisions) == 1:
                self.pendingDecisionChanged.emit()

    @Slot(str, bool)
    def resolve_decision(self, action, accepted):
        if self._decisions and self._decisions[0]["action"] == action:
            self._decisions.pop(0)
            self.pendingDecisionChanged.emit()
            if accepted:
                self.decisionAccepted.emit(action)
            else:
                self.decisionRejected.emit(action)

    def _group(self, key, severity, action, message):
        if not key:
            return (self._next_id,)
        cause = None
        if severity in {"error", "warning"}:
            # The report ID changes on every attempt. Keep the cause out of
            # the public key and retain no caller text in anonymous mode.
            for marker in ("Error ID:", self.tr("Error ID: %s").partition("%s")[0].strip()):
                if marker:
                    message = message.partition(marker)[0]
            cause = hashlib.sha256(message.rstrip().encode()).digest()
        return key, severity, action, cause

    def publish(
        self,
        message: str,
        title: str = "",
        severity: str = "info",
        *,
        key: str = "",
        action: str = "",
        details: str = "",
        quiet: bool = False,
        direct: bool = False,
    ):
        severity = severity if severity in {"info", "success", "warning", "error"} else "info"
        message, title, details = map(public_message, (message, title, details))
        if not message and key == "download-completed":
            # Format this trusted counter after redaction. The label "session:"
            # also occurs in credentials, where its value must stay hidden.
            message = self.tr(
                "Downloads completed this session: %s. Files are saved to your configured output folder."
            ) % self._completed
        elif not message:
            message = self.tr("The operation could not be completed. Please try again.")
        if not title or title == "Notice":
            title = {
                "error": self.tr("Action needed"),
                "warning": self.tr("Please check"),
                "success": self.tr("Completed"),
                "info": self.tr("Information"),
            }[severity]
        group = self._group(key, severity, action, message)
        if self.settings.anonymous_mode:
            title, message, details = self._private_text(severity, key)
        previous_count = len(self._entries)
        entry = self._entries.pop(group, None)
        if entry is None:
            self._next_id += 1
            entry = {"id": str(self._next_id), "count": 0, "key": key}
        entry.update(
            title=title,
            message=message,
            details=details,
            severity=severity,
            action=action,
            count=entry["count"] + 1,
            time=datetime.now().strftime("%H:%M"),
        )
        self._entries[group] = entry
        latest_changed = self._latest is entry
        if len(self._entries) > HISTORY_LIMIT:
            oldest = self._entries.pop(next(iter(self._entries)))
            if oldest is self._latest:
                self._latest = None
                latest_changed = True

        # Give an error one announcement window, independent of how long
        # the user keeps its history entry.
        now = monotonic()
        urgent = severity == "error"
        announce = not quiet and (urgent or now >= self._urgent_until)
        if announce:
            self._latest = entry
            latest_changed = True
            if urgent:
                self._urgent_until = now + ANNOUNCEMENT_WINDOW_MS / 1000
        self.entriesChanged.emit()
        if previous_count != len(self._entries):
            self.entryCountChanged.emit()
        if latest_changed:
            self.latestChanged.emit()
        if announce:
            self.announced.emit(f"{title}. {message}", urgent)
        if direct and not quiet:
            self.directRequested.emit(title, message)
        return entry["id"]

    @Slot(str, str, str)
    def show(self, message: str, title: str, severity: str):
        self.publish(message, title, severity)

    @Slot(str, result=str)
    def safe_text(self, message):
        return self._private_text("info")[1] if self.settings.anonymous_mode else public_message(message)

    def collection_preview(self):
        self.publish(
            self.tr("Free preview: only the first %s videos from this model, channel or playlist can be loaded. "
                    "Activate a premium license for bulk downloading. Account collections are not limited by this preview.")
            % FREE_COLLECTION_PREVIEW,
            self.tr("Bulk downloading"), key="bulk-preview",
        )

    def download_completed(self):
        self._completed += 1
        self.publish(
            "",
            self.tr("Download complete"),
            "success",
            key="download-completed",
            action="output",
        )
        self.systemRequested.emit("completed")

    def download_failed(self, report_id: str, message: str = ""):
        self.publish(
            message
            or self.tr("A download failed. Check your connection and output folder, then retry the failed rows."),
            self.tr("Download failed"),
            "error",
            key="download-failed",
            action="retry",
            details=self.tr("Error ID: %s") % report_id if report_id else "",
            quiet=self.settings.supress_errors,
        )
        self.systemRequested.emit("failed")

    def clear_restart(self):
        if self._restart:
            self._restart = False
            self.restartRequiredChanged.emit()

    def require_restart(self):
        if self._restart or self._shutting_down:
            return
        self._restart = True
        self.restartRequiredChanged.emit()
        self.announced.emit(self.tr("Restart required. Your settings will take effect after restarting."), False)
        self.restartPrompt.emit()

    def begin_shutdown(self):
        if self._shutting_down:
            return
        self._shutting_down = True
        self.shuttingDownChanged.emit()
        self.announced.emit(self.tr("Closing. Stopping downloads and saving application state."), False)

    @Slot()
    def dismiss(self):
        self._urgent_until = 0.0
        if self._latest is not None:
            self._latest = None
            self.latestChanged.emit()

    @Slot()
    def clear(self):
        self.dismiss()
        self.release_snapshot()
        if self._entries:
            self._entries.clear()
            self.entriesChanged.emit()
            self.entryCountChanged.emit()

    @Slot(str, result=bool)
    def copy(self, identifier: str) -> bool:
        """Copy the revision being read, even after history updates or eviction."""
        entry = self._displayed.get(identifier)
        if entry is None:
            entry = next((e for e in self._entries.values() if e["id"] == identifier), None)
        if not entry:
            return False
        if self.settings.anonymous_mode:
            fields = self._private_text(entry["severity"], entry["key"])
        else:
            fields = (entry["title"], entry["message"], entry["details"])
        text = "\n\n".join(filter(None, fields))
        clipboard = QGuiApplication.clipboard()
        if not text or clipboard is None:
            return False
        clipboard.setText(text)
        if clipboard.text() != text:
            return False
        self.announced.emit(self.tr("Copied to clipboard."), False)
        return True

    def _private_text(self, severity, key=""):
        # Translate just the selected category, never arbitrary caller text.
        if key == "lookup-failed":
            return self.tr("Lookup failed"), self.tr("Edit the link or retry in Queue."), ""
        if key == "preparation":
            return self.tr("Link lookup"), self.tr("Check the queue for results."), ""
        if key == "download-completed":
            return self.tr("Download finished"), self.tr("Open Transfers to locate the file."), ""
        if key == "download-failed":
            return self.tr("Download failed"), self.tr("Check the queue and retry."), ""
        if key == "download-skipped":
            return self.tr("Download skipped"), self.tr("An existing file was kept."), ""
        if key == "bulk-preview":
            return self.tr("Free preview"), self.tr("Up to %s items per link.") % FREE_COLLECTION_PREVIEW, ""
        return (
            self.tr("Application update"),
            self.tr("An operation needs attention. Check the task status.")
            if severity in {"error", "warning"}
            else self.tr("The operation finished. Check the task status."),
            "",
        )

    def _privacy_changed(self, anonymous):
        self.release_snapshot()
        self._urgent_until = 0.0
        if anonymous and self._entries:
            for entry in self._entries.values():
                entry["title"], entry["message"], entry["details"] = self._private_text(entry["severity"], entry["key"])
            self.entriesChanged.emit()
            if self._latest is not None:
                self.latestChanged.emit()
