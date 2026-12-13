"""Use the production Qt slots and isolated QSettings for the verification exception."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from PySide6.QtCore import QSettings, QUrl

from src.backend.account_diagnostics import make_account_backend
from src.backend.config import SettingsManager

PROXY = "https://127.0.0.1:38443"


class ProxyWarningTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.path = str(Path(root) / "proxy.ini")
        self.settings = SettingsManager(QSettings(self.path, QSettings.IniFormat))
        self.backend = make_account_backend()
        self.addCleanup(self.backend._test_vault_directory.cleanup)
        self.enterContext(patch("src.backend.application.app_settings", self.settings))
        self.test_proxy = self.enterContext(patch("src.backend.application.run_proxy_test", new_callable=AsyncMock))
        self.test_proxy.return_value = Mock(as_qml_map=lambda: {})
        self.clock = self.enterContext(patch("src.shared.proxy_consent.time"))
        self.clock.monotonic.return_value = 10

    def test_proxy_certificate_import_strips_keys_and_rejects_bad_or_large_files(self):
        from src.tests.integration.test_network_routes import local_tls

        root = Path(self.path).parent
        _, cert = local_tls(root)
        path = root / "bundle.pem"
        path.write_bytes(Path(cert).read_bytes() + (root / "key.pem").read_bytes())
        url = QUrl.fromLocalFile(str(path))
        with patch("src.backend.application.shared_data_dir", return_value=root):
            self.assertFalse(self.backend.selectProxyCertificate("http://127.0.0.1:8080", url))
            self.assertTrue(self.backend.selectProxyCertificate(PROXY, url))
            imported = Path(self.backend._proxy_ca(PROXY))
            self.assertEqual(imported.read_bytes(), Path(cert).read_bytes())
            self.assertIsNone(self.backend._proxy_ca("https://127.0.0.1:9443"))
            for data in (b"bad certificate", path.read_bytes() + bytes(256 * 1024)):
                path.write_bytes(data)
                self.assertFalse(self.backend.selectProxyCertificate(PROXY, url))
            self.assertTrue(self.backend.selectProxyCertificate(PROXY, QUrl()))
            self.assertEqual(self.backend._proxy_ca(PROXY), "")

    async def test_wait_cannot_be_skipped_and_requires_a_successful_test_before_saving(self):
        editor = self.backend
        editor.testProxy(PROXY, False)
        editor.applyProxy(PROXY, False)
        self.assertFalse(self.settings.proxy)
        editor.beginProxyWarning(PROXY)
        self.clock.monotonic.return_value = 39.999
        self.assertEqual(editor.proxyWarningSeconds(PROXY), 1)
        editor.testProxy(PROXY, False)
        self.clock.monotonic.return_value = 40
        editor.testProxy(PROXY + "0", False)
        self.assertIsNone(editor._proxy_test_task)
        self.test_proxy.assert_not_called()
        self.test_proxy.side_effect = ValueError("unavailable")
        editor.testProxy(PROXY, False)
        await editor._proxy_test_task
        editor.applyProxy(PROXY, False)
        self.assertFalse(self.settings.proxy)
        self.test_proxy.side_effect = None
        editor.beginProxyWarning(PROXY)
        self.clock.monotonic.return_value = 70
        editor.testProxy(PROXY, False)
        await editor._proxy_test_task
        editor.applyProxy(PROXY, False)
        saved = SettingsManager(QSettings(self.path, QSettings.IniFormat))
        self.assertEqual(saved.proxy, PROXY)
        self.assertFalse(saved.proxy_ssl_verification)
        editor.applyProxy(PROXY, True)
        editor.applyProxy(PROXY, False)
        self.assertTrue(self.settings.proxy_ssl_verification)

    async def test_cancelling_the_editor_or_changing_the_proxy_invalidates_permission(self):
        editor = self.backend
        editor.beginProxyWarning(PROXY)
        self.clock.monotonic.return_value = 40
        editor.closeProxyEditor()
        editor.testProxy(PROXY, False)
        self.test_proxy.assert_not_called()
        editor.beginProxyWarning(PROXY)
        self.clock.monotonic.return_value = 70
        editor.testProxy(PROXY, False)
        await editor._proxy_test_task
        editor.applyProxy(PROXY + "0", False)
        editor.applyProxy(PROXY, False)
        self.assertFalse(self.settings.proxy)
        self.assertTrue(self.settings.proxy_ssl_verification)

    def test_mobile_dialog_requires_acknowledgement_and_a_new_wait_after_cancel(self):
        from PySide6.QtCore import QObject
        from PySide6.QtQml import QQmlApplicationEngine
        from PySide6.QtTest import QTest

        from src.backend.qml_lifecycle import destroy_qml_engine
        from src.tests.integration.settings_support import _app  # noqa: F401

        engine = QQmlApplicationEngine()
        self.addCleanup(destroy_qml_engine, engine)
        engine.rootContext().setContextProperty("backend", self.backend)
        engine.rootContext().setContextProperty("appSettings", self.settings)
        engine.rootContext().setContextProperty("androidLayout", True)
        ui = Path(__file__).resolve().parents[2] / "frontend/UI"
        engine.loadData(b"""
            import QtQuick
            import QtQuick.Controls
            ApplicationWindow {
                visible: true
                width: 360
                height: 640
                ProxyWindow {
                    id: dialog
                    onProxyTestRequested: function(proxy, verify) {
                        if (verify) showSslWarning(proxy, "Certificate verification failed.")
                        else showTestSuccess(proxy, {"sslVerificationEnabled": false})
                    }
                }
                Component.onCompleted: {
                    dialog.openWithProxy("https://127.0.0.1:38443")
                    dialog.startTest(true)
                }
            }
        """, QUrl.fromLocalFile(str(ui / "ProxyFixture.qml")))
        window = engine.rootObjects()[0]
        QTest.qWait(300)
        review = window.findChild(QObject, "reviewCertificateWarning")
        retry = window.findChild(QObject, "retryWithoutVerification")
        risk = window.findChild(QObject, "proxyRiskAcknowledged")
        save = window.findChild(QObject, "useTestedProxy")
        self.assertTrue(review.property("visible"))
        review.clicked.emit()
        QTest.qWait(400)
        risk.setProperty("checked", True)
        self.clock.monotonic.return_value = 39.999
        QTest.qWait(260)
        self.assertFalse(retry.property("enabled") or save.property("enabled"))
        window.findChild(QObject, "keepCertificateChecks").clicked.emit()
        QTest.qWait(300)
        self.clock.monotonic.return_value = 45
        review.clicked.emit()
        QTest.qWait(400)
        self.assertFalse(risk.property("checked") or retry.property("enabled"))
        self.clock.monotonic.return_value = 75
        QTest.qWait(260)
        self.assertFalse(retry.property("enabled"))
        risk.setProperty("checked", True)
        self.assertTrue(retry.property("enabled"))
        retry.clicked.emit()
        self.assertTrue(save.property("enabled"))
