"""Automatic offers and manual guest checks must require separate consent."""
import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from PySide6.QtCore import QObject, QSettings, Qt, QUrl
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickItem
from PySide6.QtTest import QTest

from src.backend.license_bridge import LicenseBridge
from src.backend.qml_lifecycle import destroy_qml_engine
from src.licensing import LicenseStatus
from src.licensing.service import LicenseService
from src.tests.integration.settings_support import SettingsManager, _app


class GuestLicenseUiTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.settings = SettingsManager(QSettings(str(Path(folder.name) / "settings.ini"), QSettings.IniFormat))
        self.clock = Mock(return_value=1000)
        service = LicenseService(SimpleNamespace(clock=self.clock, close=AsyncMock()))
        self.check = AsyncMock(return_value=None)
        service.check_as_guest = self.check
        self.bridge = LicenseBridge(service)
        self.engine = QQmlApplicationEngine()
        self.addCleanup(destroy_qml_engine, self.engine)
        self.addAsyncCleanup(self.bridge.close)
        self.engine.rootContext().setContextProperty("appSettings", self.settings)
        self.engine.rootContext().setContextProperty("bridge", self.bridge)

    def load(self, *, automatic=True, blocked=False, managing=False):
        self.settings.font_size = 12 if automatic else 14
        context = self.engine.rootContext()
        context.setContextProperty("autoOffer", automatic)
        context.setContextProperty("initiallyBlocked", blocked)
        context.setContextProperty("inSettings", managing)
        ui = Path(__file__).resolve().parents[2] / "frontend/UI"
        self.engine.loadData(b"""
            import QtQuick
            import QtQuick.Controls
            ApplicationWindow {
                visible: true
                width: autoOffer ? 720 : 350
                height: autoOffer ? 640 : 320
                id: window
                property bool blocked: initiallyBlocked
                property bool managing: inSettings
                GuestLicenseCheck {
                    anchors.centerIn: parent
                    width: 310
                    automatic: autoOffer
                    presentationBlocked: window.blocked
                    managingLicense: window.managing
                }
            }
        """, QUrl.fromLocalFile(str(ui / "GuestTest.qml")))
        self.assertTrue(self.engine.rootObjects())
        self.window = self.engine.rootObjects()[0]
        self.dialog = self.window.findChild(QObject, "guestLicensePrompt" if automatic else "guestConsent")
        self.assertIsNotNone(self.dialog)
        QTest.qWait(240)

    def control(self, name) -> QQuickItem:
        queue = [self.window.contentItem()]
        while queue:
            item = queue.pop()
            if item.objectName() == name:
                return item
            queue.extend(item.childItems())
        self.fail(f"Missing control {name}")

    def click(self, name, *, wait=240):
        item = self.control(name)
        self.assertTrue(item.isVisible() and item.isEnabled(), name)
        point = item.mapToScene(item.boundingRect().center()).toPoint()
        QTest.mouseClick(self.window, Qt.LeftButton, Qt.NoModifier, point)
        QTest.qWait(wait)

    async def test_cancel_read_more_and_confirm_are_distinct(self):
        self.load(automatic=False)
        self.assertFalse(self.control("guestCheckButton").isVisible())
        self.bridge._set_status(LicenseStatus("network_unavailable", False))
        QTest.qWait(50)
        self.click("guestCheckButton")
        self.click("cancelGuestCheck")
        self.click("guestCheckButton")
        self.assertTrue(self.control("confirmGuestCheck").property("more"))
        for _ in range(8):
            if not self.control("confirmGuestCheck").property("more"):
                break
            self.click("confirmGuestCheck")
        self.assertFalse(self.control("confirmGuestCheck").property("more"))
        self.check.assert_not_called()
        QTest.qWait(_app.styleHints().mouseDoubleClickInterval())
        self.click("confirmGuestCheck")
        await asyncio.sleep(0)
        self.check.assert_awaited_once_with(consent=True)
        self.assertEqual(self.bridge.guestCheckState, "failed")

    async def test_offer_waits_for_foreground_and_only_repeats_on_expiry_or_new_outage(self):
        self.bridge._set_status(LicenseStatus("offline_grace", True, expires_at=1100, failure="network_unavailable"))
        self.load(blocked=True)
        self.assertFalse(self.dialog.property("visible"))
        self.window.setProperty("blocked", False)
        QTest.qWait(240)
        self.assertTrue(self.dialog.property("visible"))
        self.assertIn(self.bridge.permitExpiresAt, self.control("guestDetails").property("text"))
        self.assertTrue(self.control("cancelGuestCheck").hasActiveFocus())
        self.click("cancelGuestCheck")
        for _ in range(3):
            self.bridge.statusChanged.emit()
            _app.processEvents()
        self.assertFalse(self.dialog.property("visible"))
        self.clock.return_value = 1101
        self.bridge.statusChanged.emit()
        QTest.qWait(240)
        self.assertIn("needs online verification", self.control("guestDetails").property("text"))
        self.click("cancelGuestCheck")
        self.bridge._set_status(LicenseStatus("server_unavailable", False))
        QTest.qWait(50)
        self.assertFalse(self.dialog.property("visible"))
        self.bridge._set_status(LicenseStatus("valid", True))
        self.bridge._set_status(LicenseStatus("server_unavailable", False))
        QTest.qWait(240)
        self.assertTrue(self.dialog.property("visible"))
        self.bridge._set_status(LicenseStatus("valid", True))
        QTest.qWait(240)
        self.assertFalse(self.dialog.property("visible"))
        self.check.assert_not_called()

    async def test_no_offer_for_rejection_or_user_already_managing_license(self):
        self.load(managing=True)
        self.bridge._set_status(LicenseStatus("network_unavailable", False))
        QTest.qWait(60)
        self.window.setProperty("managing", False)
        QTest.qWait(60)
        self.assertFalse(self.dialog.property("visible"))
        for state in ("unlicensed", "invalid_signature", "revoked"):
            self.bridge._set_status(LicenseStatus(state, False, server_rejected=state == "revoked"))
            QTest.qWait(60)
            self.assertFalse(self.dialog.property("visible"))
        self.check.assert_not_called()

    async def test_review_is_not_consent_and_can_be_cancelled(self):
        self.load()
        self.bridge._set_status(LicenseStatus("network_unavailable", False))
        QTest.qWait(240)
        self.click("confirmGuestCheck", wait=10)
        self.assertFalse(self.control("confirmGuestCheck").isEnabled())
        self.assertEqual(self.control("guestDetails").property("text"), self.bridge.guestNotice)
        self.assertTrue(self.control("cancelGuestCheck").hasActiveFocus())
        self.click("cancelGuestCheck")
        self.bridge.statusChanged.emit()
        QTest.qWait(60)
        self.assertFalse(self.dialog.property("visible"))
        self.check.assert_not_called()

    async def test_automatic_offer_shows_outcome_after_explicit_confirmation(self):
        self.bridge._set_status(LicenseStatus("network_unavailable", False))
        self.load()
        for result, expected in ((None, "No new signed permit"), (LicenseStatus("valid", True), "Premium verified")):
            with self.subTest(expected=expected):
                self.check.return_value = result
                self.click("confirmGuestCheck", wait=_app.styleHints().mouseDoubleClickInterval() + 100)
                self.check.assert_not_called()
                self.assertEqual(self.control("confirmGuestCheck").property("text"), "Verify once")
                self.click("confirmGuestCheck")
                await asyncio.sleep(0)
                QTest.qWait(50)
                self.check.assert_awaited_once_with(consent=True)
                self.assertIn(expected, self.control("guestDetails").property("text"))
                self.click("cancelGuestCheck")
                if result is None:
                    self.bridge.statusChanged.emit()
                    QTest.qWait(60)
                    self.assertFalse(self.dialog.property("visible"))
                    self.check.reset_mock()
                    self.bridge._set_status(LicenseStatus("valid", True))
                    self.bridge._set_status(LicenseStatus("network_unavailable", False))
                    QTest.qWait(240)
