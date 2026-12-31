"""Desktop startup window, separate from Nuitka's Windows unpacking splash."""

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Slot
from PySide6.QtGui import QCursor, QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickWindow
from shiboken6 import isValid

HANDOFF_TIMEOUT_MS = 2000


class SplashController(QObject):
    def __init__(self, engine: QQmlApplicationEngine, qml_path: str):
        existing = engine.rootObjects()
        engine.load(QUrl.fromLocalFile(qml_path))
        roots = [root for root in engine.rootObjects() if root not in existing]
        if len(roots) != 1 or not isinstance(roots[0], QQuickWindow):
            raise RuntimeError(f"Expected one new Qt Quick splash window from {qml_path}")

        window = roots[0]
        meta = window.metaObject()
        if not meta.property(meta.indexOfProperty("message")).isWritable():
            raise RuntimeError(f"Splash window needs a writable message property in {qml_path}")

        # Deleting the splash disconnects the frame signal and cancels the fallback.
        super().__init__(window)
        self.engine = engine
        self.splash_window: QQuickWindow | None = window
        self._position(window)
        window.show()

    @staticmethod
    def _position(window: QQuickWindow) -> None:
        wayland = QGuiApplication.platformName().startswith("wayland")
        screen = window.screen() if wayland else QGuiApplication.screenAt(QCursor.pos())
        screen = screen or QGuiApplication.primaryScreen()
        if screen is None:
            return

        area = screen.availableGeometry()
        width = min(window.width(), max(1, area.width() - 32))
        height = min(window.height(), max(1, area.height() - 32))
        window.resize(width, height)
        if not wayland:
            window.setScreen(screen)
            window.setPosition(area.x() + (area.width() - width) // 2,
                               area.y() + (area.height() - height) // 2)

    def showMessage(self, message: str) -> None:
        window = self.splash_window
        if window is not None and isValid(window):
            window.setProperty("message", message)
            QGuiApplication.processEvents()

    def finish_after_first_frame(self, main_window: QQuickWindow) -> None:
        """Keep the splash visible until the GUI thread receives the first frame notification."""
        if self.splash_window is None:
            return
        main_window.frameSwapped.connect(self.finish, Qt.ConnectionType.QueuedConnection)
        # A minimized or obscured window may never swap a frame.
        QTimer.singleShot(HANDOFF_TIMEOUT_MS, self, self.finish)
        main_window.update()

    @Slot()
    def finish(self) -> None:
        window, self.splash_window = self.splash_window, None
        if window is not None and isValid(window):
            window.close()
            window.deleteLater()
