"""Optional system delivery. The in-app session model remains authoritative."""

from __future__ import annotations

import json
import logging
import os
import sys
import uuid
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import Property, QFileSystemWatcher, QObject, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QGuiApplication

from src.backend.app_icon import application_icon

if TYPE_CHECKING:
    from PySide6.QtWidgets import QSystemTrayIcon

    from src.backend.config import SettingsManager

BATCH_WINDOW_MS = 1500
ACK_TIMEOUT_MS = 15_000
MOBILE_STATES = ("allowed", "denied", "pending")
logger = logging.getLogger(__name__)


class SystemNotifications(QObject):
    changed = Signal()
    activated = Signal()

    def __init__(self, settings: SettingsManager, parent: QObject | None = None):
        super().__init__(parent)
        self.settings = settings
        self._closed = False
        self._tray: QSystemTrayIcon | None = None
        self._state = "unavailable"
        self._pending: set[str] = set()
        self._directory: Path | None = None
        self._watcher: QFileSystemWatcher | None = None
        self._ack_timer: QTimer | None = None
        self._version: tuple[int, int, int] | None = None
        self._commands: dict[str, str] = {}
        self._ios_session = ""
        self._request_id = ""
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(BATCH_WINDOW_MS)
        self._timer.timeout.connect(self._deliver)

        try:
            if sys.platform == "ios":
                self._ios_session = uuid.uuid4().hex
                self._setup_mobile(Path.home() / "Library/Caches/PornFetchNotifications")
            elif sys.platform == "android" or hasattr(sys, "getandroidapilevel"):
                if private := os.environ.get("ANDROID_PRIVATE"):
                    self._setup_mobile(Path(private))
            elif sys.platform in {"win32", "linux", "darwin"}:
                self._setup_tray()
        except (ImportError, OSError, RuntimeError):
            # Neither a missing platform plugin nor a broken cache should block startup.
            self._state = "unavailable"

        settings.systemNotificationsChanged.connect(self.set_enabled)
        app = QGuiApplication.instance()
        if app:
            app.applicationStateChanged.connect(self._application_state_changed)
            app.aboutToQuit.connect(self.close)

    def _setup_mobile(self, directory: Path) -> None:
        watcher = QFileSystemWatcher(self)
        if self._ios_session:
            # Only this controller owns the current session. Never replay a
            # previous launch's permission prompt, settings link or notification.
            app = QGuiApplication.instance()
            if app:
                app.setProperty("pfNotificationSession", self._ios_session)
        else:
            directory.mkdir(parents=True, exist_ok=True)
            if not watcher.addPath(str(directory)):
                watcher.deleteLater()
                return
        self._watcher = watcher
        self._directory = directory
        ack_timer = QTimer(self)
        ack_timer.setSingleShot(True)
        ack_timer.setInterval(ACK_TIMEOUT_MS)
        ack_timer.timeout.connect(self._check_reader)
        self._ack_timer = ack_timer
        watcher.directoryChanged.connect(self.refresh)
        self.refresh()
        if self.settings.system_notifications:
            self._command("status")

    def _ensure_ios_watch(self) -> bool:
        if not self._ios_session:
            return True
        assert self._directory is not None and self._watcher is not None
        directory = self._directory
        try:
            directory.mkdir(parents=True, exist_ok=True)
            if str(directory) not in self._watcher.directories():
                if not self._watcher.addPath(str(directory)):
                    raise OSError("watch unavailable")
                self._version = None
                path = directory / "notifications-request.json"
                if path.exists():
                    try:
                        command = json.loads(path.read_bytes())
                    except (ValueError, RecursionError):
                        command = None
                    if not isinstance(command, dict) or command.get("session") != self._ios_session:
                        path.unlink(missing_ok=True)
            return True
        except OSError:
            logger.warning("Could not restore the iOS notification directory")
            self._set_state("unavailable")
            return False

    def _setup_tray(self) -> None:
        from PySide6.QtWidgets import QApplication, QSystemTrayIcon

        if (
            isinstance(QGuiApplication.instance(), QApplication)
            and QSystemTrayIcon.isSystemTrayAvailable()
            and QSystemTrayIcon.supportsMessages()
        ):
            tray = QSystemTrayIcon(application_icon(), self)
            tray.setToolTip(self.tr("Download notifications"))
            tray.messageClicked.connect(self.activated)
            tray.setVisible(self.settings.system_notifications)
            self._tray = tray
            self._state = "available"

    @Property(str, notify=changed)
    def status(self) -> str:
        if not self.settings.system_notifications:
            return self.tr("System notifications are off. Messages remain in Recent activity.")
        return {
            "allowed": self.tr("System notifications are enabled. Content is always private."),
            "quiet": self.tr("Notifications appear quietly in Notification Center."),
            "available": self.tr("System notifications are enabled when supported by your desktop settings."),
            "denied": self.tr("Notifications are blocked in system settings. In-app messages remain available."),
            "pending": self.tr("Waiting for notification permission."),
            "unavailable": self.tr(
                "System notifications are unavailable in this session. In-app messages remain available."
            ),
        }.get(self._state, self.tr("Checking notification permission…"))

    @Slot(bool)
    def set_enabled(self, enabled: bool) -> None:
        if self._closed:
            return
        if not enabled:
            self._cancel_batch()
        if self._tray:
            self._tray.setVisible(enabled)
        previous = self._state
        if self._directory:
            # Only the latest unsent preference matters.
            self._commands.pop("disable" if enabled else "enable", None)
            self._commands.pop("status", None)
            self._command("enable" if enabled else "disable")
        if not enabled or previous == self._state:
            self.changed.emit()

    @Slot()
    def open_settings(self) -> None:
        self._command("settings")

    def _can_notify(self) -> bool:
        app = QGuiApplication.instance()
        return (
            not self._closed
            and self.settings.system_notifications
            and (self._directory is not None or self._tray is not None)
            and app is not None
            and app.applicationState() != Qt.ApplicationState.ApplicationActive
        )

    @Slot(str)
    def request(self, kind: str) -> None:
        if kind not in ("failed", "completed") or not self._can_notify():
            return
        self._pending.add(kind)
        if not self._timer.isActive():
            self._timer.start()

    def _cancel_batch(self) -> None:
        self._timer.stop()
        self._pending.clear()
        self._commands.pop("notify", None)

    @Slot()
    def _deliver(self) -> None:
        kinds, self._pending = self._pending, set()
        if not kinds or not self._can_notify():
            return
        kind = "failed" if "failed" in kinds else "completed"
        if self._directory:
            self._command("notify", kind)
        elif self._tray:
            self._tray.showMessage(self.tr("Downloads"), self._message(kind))

    def _message(self, kind: str) -> str:
        if kind == "failed":
            return self.tr("Some downloads need attention. Open the application to review them.")
        return self.tr("Downloads finished. Files use your configured output folder.")

    def _application_state_changed(self, state: Qt.ApplicationState) -> None:
        if not self._closed and state == Qt.ApplicationState.ApplicationActive:
            self._cancel_batch()
            if self._ios_session:
                self._ensure_ios_watch()
            if self.settings.system_notifications:
                self._command("status")

    def _set_state(self, state: str) -> None:
        if self._state != state:
            self._state = state
            if self.settings.system_notifications:
                self.changed.emit()

    @Slot()
    def refresh(self) -> None:
        if self._closed or self._directory is None:
            return
        if not self._ensure_ios_watch():
            return
        # Android shares this directory with unrelated platform events. Native
        # status writers replace the file atomically, so also compare the inode.
        path = self._directory / "notifications-state.json"
        try:
            info = path.stat()
            version = (info.st_ino, info.st_mtime_ns, info.st_size)
            if self._version == version:
                if self._ios_session and self._request_id and not (self._directory / "notifications-request.json").exists():
                    self._set_state("unavailable")
                self._flush()
                return
            value = json.loads(path.read_bytes())
            self._version = version
            state = value.get("state") if isinstance(value, dict) else None
            if self._ios_session and (not isinstance(value, dict) or value.get("session") != self._ios_session
                                      or value.get("id") != self._request_id):
                state = None
            elif self._ios_session:
                self._request_id = ""
        except (OSError, ValueError, RecursionError):
            self._version = None
            state = None
        valid = state in MOBILE_STATES or (self._ios_session and state == "quiet")
        self._set_state(state if valid else "unavailable")
        self._flush()

    def _command(self, action: str, kind: str = "") -> None:
        if self._closed or self._directory is None:
            return
        # Coalesce repeated requests while the reader is busy. Keep failures
        # visible even when a later batch contains only successes.
        if action != "notify" or self._commands.get(action) != "failed":
            self._commands[action] = kind
        self._flush()

    def _flush(self) -> None:
        if self._directory is None or self._ack_timer is None:
            return
        if not self._commands and not self._ack_timer.isActive():
            return
        if not self._ensure_ios_watch():
            return
        path = self._directory / "notifications-request.json"
        # A native reader acknowledges each command by deleting it. Only this
        # controller writes requests, and directoryChanged drives the next one.
        if path.exists():
            if not self._ack_timer.isActive():
                self._ack_timer.start()
            return
        self._ack_timer.stop()
        if "notify" in self._commands and not self._can_notify():
            self._commands.pop("notify", None)
        if not self._commands:
            return
        action = next(iter(self._commands))
        kind = self._commands.pop(action)
        command = {"action": action, "title": self.tr("Downloads")}
        if self._ios_session:
            self._request_id = uuid.uuid4().hex
            command.update(session=self._ios_session, id=self._request_id)
        if action == "notify":
            command["message"] = self._message(kind)
        temporary = path.with_suffix(".tmp")
        try:
            temporary.write_text(json.dumps(command), encoding="utf-8")
            temporary.replace(path)
            self._ack_timer.start()
        except OSError:
            logger.warning("Could not write a system notification request")
            self._commands.clear()
            self._set_state("unavailable")

    @Slot()
    def _check_reader(self) -> None:
        if self._closed or self._directory is None:
            return
        if (self._directory / "notifications-request.json").exists():
            # A stalled reader may still own this file. Never delete or replay
            # it on timeout, even if an old status file says delivery works.
            self._cancel_batch()
            self._set_state("unavailable")
        else:
            self.refresh()

    @Slot()
    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        app = QGuiApplication.instance()
        if self._ios_session and app and app.property("pfNotificationSession") == self._ios_session:
            app.setProperty("pfNotificationSession", "")
        self._cancel_batch()
        self._commands.clear()
        if self._ack_timer:
            self._ack_timer.stop()
        if self._watcher:
            if paths := self._watcher.directories():
                self._watcher.removePaths(paths)
            self._watcher.deleteLater()
            self._watcher = None
        if self._tray:
            self._tray.hide()
