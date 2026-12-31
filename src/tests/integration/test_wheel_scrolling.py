"""Wheel updates move the viewport while a stream of input is still arriving."""
import unittest
from pathlib import Path

from PySide6.QtCore import QPoint, Qt, QUrl
from PySide6.QtGui import QInputDevice, QPointingDevice, QWheelEvent
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtTest import QTest

from src.backend.qml_lifecycle import destroy_qml_engine
from src.tests.integration.settings_support import _app


class WheelScrollingTests(unittest.TestCase):
    def test_pixel_and_angle_updates_move_immediately(self):
        engine = QQmlApplicationEngine()
        self.addCleanup(destroy_qml_engine, engine)
        ui = Path(__file__).resolve().parents[2] / "frontend/UI"
        engine.loadData(b"""
            import QtQuick
            import QtQuick.Controls
            ApplicationWindow {
                visible: true
                width: 320
                height: 240
                readonly property real offset: view.contentItem.contentY
                SmoothScrollView {
                    id: view
                    anchors.fill: parent
                    contentHeight: 1600
                    Rectangle { width: view.availableWidth; height: 1600 }
                }
            }
        """, QUrl.fromLocalFile(str(ui / "WheelTest.qml")))
        self.assertTrue(engine.rootObjects())
        window = engine.rootObjects()[0]
        self.assertTrue(QTest.qWaitForWindowExposed(window))
        touchpad = QTest.createTouchDevice(QInputDevice.DeviceType.TouchPad)
        pos = QPoint(100, 100)

        def scroll(pixels, angle, phase):
            device = QPointingDevice.primaryPointingDevice() if phase == Qt.NoScrollPhase else touchpad
            event = QWheelEvent(pos, window.mapToGlobal(pos), QPoint(0, pixels), QPoint(0, angle),
                                Qt.NoButton, Qt.NoModifier, phase, False, Qt.MouseEventNotSynthesized, device)
            _app.sendEvent(window, event)

        scroll(0, 0, Qt.ScrollBegin)
        for i in range(1, 33):
            scroll(-4, -1, Qt.ScrollUpdate)
            self.assertEqual(window.property("offset"), 6 * i)
        scroll(0, 0, Qt.ScrollEnd)
        scroll(0, 1, Qt.NoScrollPhase)
        self.assertEqual(window.property("offset"), 189)
        scroll(0, -120, Qt.NoScrollPhase)
        self.assertEqual(window.property("offset"), 549)
