"""Minimal Qt Quick smoke app: no providers, accounts or external network."""
import sys
from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickWindow  # noqa: F401 - Include/register Quick bindings in the static launcher.

app = QGuiApplication(sys.argv)
engine = QQmlApplicationEngine()
engine.load(QUrl.fromLocalFile(str(Path(__file__).with_name("Main.qml"))))
if not engine.rootObjects():
    raise SystemExit("QML window creation failed")
raise SystemExit(app.exec())
