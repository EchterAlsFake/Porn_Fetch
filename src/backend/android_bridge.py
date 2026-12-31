"""Bridge Android window geometry, navigation and vehicle state to QML."""
import json
import math
from pathlib import Path

from PySide6.QtCore import Property, QCoreApplication, QEvent, QFileSystemWatcher, QObject, Qt, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices, QKeyEvent


def _valid_car_state(state):
    # Never infer that a restriction ended from a missing flag.
    if not isinstance(state.get("automotive"), bool) or not isinstance(state.get("restricted"), bool):
        return False
    flags = ("carMode", "systemNavigation", "controllerNavigation", "foreground", "restrictionsKnown")
    if any(key in state and not isinstance(state[key], bool) for key in flags):
        return False
    generation = state.get("pauseGeneration", 0)
    return type(generation) is int and 0 <= generation < 2**31


def _finite_number(value):
    # Native coordinates are Java ints. Exclude booleans and numeric strings.
    return (type(value) is int and -(2**31) <= value < 2**31
            or type(value) is float and math.isfinite(value))


def _valid_outline(geometry):
    for key in ("width", "height"):
        if not _finite_number(geometry.get(key)) or geometry[key] <= 0:
            return False
    for key in ("keyboardNavigation", "television"):
        if key in geometry and not isinstance(geometry[key], bool):
            return False
    corners = geometry.get("corners")
    if not isinstance(corners, list) or len(corners) != 4:
        return False
    for corner in corners:
        if not isinstance(corner, dict) or not all(_finite_number(corner.get(k)) for k in ("x", "y", "radius")):
            return False
        if corner["radius"] < 0:
            return False
    return True


class AndroidDisplay(QObject):
    outlineChanged = Signal()
    keyboardNavigationChanged = Signal()
    televisionChanged = Signal()
    carStateChanged = Signal()
    webLinkRequested = Signal(str)

    def __init__(self, private_directory: str = "", parent=None):
        super().__init__(parent)
        self._outline = {}
        self._directory = Path(private_directory) if private_directory else None
        self._versions = {}
        self._keyboard_navigation = self._directory is None
        self._television = False
        self._car_state = {}
        self._car_controls = False
        self._url_handlers_installed = False
        if self._directory is not None:
            self._watcher = QFileSystemWatcher(self)
            self._watcher.addPath(str(self._directory))
            self._watcher.directoryChanged.connect(self.refresh)
            self.refresh()

    @Property("QVariantMap", notify=outlineChanged)
    def outline(self):
        return self._outline

    @Property(bool, notify=keyboardNavigationChanged)
    def keyboardNavigation(self):
        return self._keyboard_navigation or self._car_state.get("controllerNavigation", False) is True

    @Property(bool, notify=televisionChanged)
    def television(self):
        return self._television

    @Property(bool, notify=carStateChanged)
    def automotive(self):
        return self._car_state.get("automotive", False) is True

    @Property(bool, notify=carStateChanged)
    def carMode(self):
        return self.automotive or self._car_controls or self._car_state.get("carMode", False) is True

    @Property(bool, notify=carStateChanged)
    def systemNavigation(self):
        return self.automotive and self._car_state.get("systemNavigation", False) is True

    @Property(bool, notify=carStateChanged)
    def interactionBlocked(self):
        return self.automotive and self._car_state.get("restricted", False) is True

    @Property(bool, notify=carStateChanged)
    def restrictionsKnown(self):
        return self._car_state.get("restrictionsKnown", False) is True

    @Property(bool, notify=carStateChanged)
    def foreground(self):
        return self._car_state.get("foreground", True) is True

    @Property(int, notify=carStateChanged)
    def pauseGeneration(self):
        return self._car_state.get("pauseGeneration", 0)

    @Slot(bool)
    def setCarControls(self, enabled):
        if enabled != self._car_controls:
            self._car_controls = enabled
            self.carStateChanged.emit()

    @Slot(QObject, int)
    def sendNavigationKey(self, window, key):
        """Let native selectors handle a rotary detent like an ordinary arrow key."""
        for event_type in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
            QCoreApplication.sendEvent(window, QKeyEvent(event_type, key, Qt.KeyboardModifier.NoModifier))

    def install_url_handlers(self):
        """TVs and car screens show addresses without requiring a browser app."""
        for scheme in ("http", "https"):
            QDesktopServices.setUrlHandler(scheme, self, "open_web_link")
        self._url_handlers_installed = True

    @Slot(QUrl)
    def open_web_link(self, url):
        if self.interactionBlocked:
            return
        if self._television or self.carMode:
            self.webLinkRequested.emit(url.toString())
        else:
            # Qt bypasses this handler when openUrl is called from inside it.
            QDesktopServices.openUrl(url)

    def close(self):
        if self._url_handlers_installed:
            for scheme in ("http", "https"):
                QDesktopServices.unsetUrlHandler(scheme)
            self._url_handlers_installed = False

    def _read_changed(self, path: Path) -> dict | None:
        # Android replaces the file atomically. A replacement can have the same
        # size and modification time but a different inode.
        try:
            info = path.stat()
            version = (info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
            if self._versions.get(path) == version:
                return None
            data = path.read_bytes()
        except OSError:
            self._versions.pop(path, None)
            return None
        self._versions[path] = version
        try:
            value = json.loads(data)
        except (ValueError, RecursionError):
            return None
        return value if isinstance(value, dict) else None

    def _refresh_automotive_state(self, path: Path) -> bool:
        state = self._read_changed(path)
        if state is None or not _valid_car_state(state) or state == self._car_state:
            return False
        self._car_state = state
        return True

    def _refresh_display_geometry(self, path: Path) -> bool:
        geometry = self._read_changed(path)
        if geometry is None or not _valid_outline(geometry) or geometry == self._outline:
            return False
        self._outline = geometry
        self._keyboard_navigation = geometry.get("keyboardNavigation", False)
        self._television = geometry.get("television", False)
        return True

    def refresh(self, *_):
        if self._directory is None:
            return
        previous_keyboard, previous_tv = self.keyboardNavigation, self._television
        car_changed = self._refresh_automotive_state(self._directory / "automotive-state.json")
        outline_changed = self._refresh_display_geometry(self._directory / "display-outline.json")
        # QML handlers read both sources synchronously, including combined keyboard navigation.
        if car_changed:
            self.carStateChanged.emit()
        if previous_tv != self._television:
            self.televisionChanged.emit()
        if self.keyboardNavigation != previous_keyboard:
            self.keyboardNavigationChanged.emit()
        if outline_changed:
            self.outlineChanged.emit()
