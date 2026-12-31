"""Use the production Qt slots and isolated QSettings for the verification exception."""
import asyncio
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from curl_cffi.const import CurlECode, CurlInfo
from curl_cffi.requests.exceptions import CertificateVerifyError, SSLError
from PySide6.QtCore import QSettings, QUrl

from src.backend import proxy_tester
from src.backend.config import SettingsManager
from src.shared.proxy_probe import PROXY_TEST_BYTES
from src.tests.support.backend import make_account_backend

PROXY = "https://127.0.0.1:38443"


class ProxyWarningTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.path = str(Path(root) / "proxy.ini")
        self.settings = SettingsManager(QSettings(self.path, QSettings.IniFormat))
        self.backend = make_account_backend(root)
        self.enterContext(patch("src.backend.application.app_settings", self.settings))
        self.test_proxy = self.enterContext(patch("src.backend.network_controller.run_proxy_test", new_callable=AsyncMock))
        self.test_proxy.return_value = Mock(as_qml_map=lambda: {})
        self.clock = self.enterContext(patch("src.shared.proxy_consent.time"))
        self.clock.monotonic.return_value = 10

    async def test_only_certificate_verification_opens_the_warning(self):
        failures, warnings = [], []
        self.backend.proxyTestFailed.connect(lambda url, message: failures.append(message))
        self.backend.proxySslError.connect(lambda url, message: warnings.append(message))
        for error, detail in (
            (SSLError("secret", CurlECode.SSL_CONNECT_ERROR), "protocol and port"),
            (SSLError("secret", CurlECode.SSL_CACERT_BADFILE), "PEM"),
            (SSLError("secret", CurlECode.SSL_CIPHER), "unsupported"),
            (ValueError("secret"), "credentials"),
        ):
            with self.subTest(error=type(error)):
                self.test_proxy.side_effect = error
                self.backend.testProxy(PROXY, True)
                await self.backend._proxy_test_task
                self.assertIn(detail, failures[-1])
                self.assertNotIn("secret", failures[-1])
                self.assertFalse(warnings)
        self.test_proxy.side_effect = CertificateVerifyError("secret", CurlECode.PEER_FAILED_VERIFICATION)
        self.backend.testProxy(PROXY, True)
        await self.backend._proxy_test_task
        self.assertEqual(len(warnings), 1)
        self.assertNotIn("secret", warnings[0])

    async def test_superseded_request_cannot_publish_late_errors_or_success(self):
        events = []
        for signal in (self.backend.proxyTestSucceeded, self.backend.proxyTestFailed, self.backend.proxySslError):
            signal.connect(lambda url, result: events.append(url))
        for fail in (True, False):
            started = asyncio.Event()

            async def late(*args, **kwargs):
                started.set()
                try:
                    await asyncio.Event().wait()
                except asyncio.CancelledError:
                    if fail:
                        raise CertificateVerifyError("late", CurlECode.PEER_FAILED_VERIFICATION) from None
                    return self.test_proxy.return_value

            self.test_proxy.side_effect = late
            self.backend.testProxy(PROXY, True)
            old = self.backend._proxy_test_task
            await asyncio.wait_for(started.wait(), 2)
            self.test_proxy.side_effect = None
            self.backend.testProxy(PROXY, True)
            await asyncio.gather(old, self.backend._proxy_test_task)
            self.assertEqual(events, [PROXY])
            self.assertIsNone(self.backend._proxy_test_task)
            events.clear()

    async def test_failed_retry_invalidates_earlier_consent(self):
        self.backend.beginProxyWarning(PROXY)
        self.clock.monotonic.return_value = 40
        self.backend.testProxy(PROXY, False)
        await self.backend._proxy_test_task
        self.test_proxy.side_effect = TimeoutError()
        self.backend.testProxy(PROXY, False)
        await self.backend._proxy_test_task
        self.backend.applyProxy(PROXY, False)
        self.assertFalse(self.settings.proxy)

    async def test_speed_excludes_time_to_first_byte_and_does_not_invent_zero_duration(self):
        response = SimpleNamespace(
            content=bytes(PROXY_TEST_BYTES), status_code=200, primary_ip="127.0.0.1",
            elapsed=timedelta(seconds=1), infos={CurlInfo.CONNECT_TIME: .1, CurlInfo.STARTTRANSFER_TIME: .75,
                                                 CurlInfo.SSL_VERIFYRESULT: 0, CurlInfo.PROXY_SSL_VERIFYRESULT: 0})
        with patch.object(proxy_tester, "probe_proxy", return_value=response) as probe:
            result = await proxy_tester.test_proxy(self.settings, PROXY, 3)
            self.assertIs(probe.await_args.args[0], self.settings)
            self.assertEqual((result.connection_time_ms, result.response_time_ms), (100, 750))
            self.assertEqual(result.connection_speed_mbps, 8.39)
            self.assertTrue(result.as_qml_map()["sslVerified"])
            response.infos[CurlInfo.STARTTRANSFER_TIME] = 1
            self.assertIsNone((await proxy_tester.test_proxy(self.settings, PROXY, 3)).connection_speed_mbps)

    def test_proxy_certificate_import_strips_keys_and_rejects_bad_or_large_files(self):
        from src.tests.integration.test_network_routes import local_tls

        root = Path(self.path).parent
        _, cert = local_tls(root)
        path = root / "bundle.pem"
        path.write_bytes(Path(cert).read_bytes() + (root / "key.pem").read_bytes())
        url = QUrl.fromLocalFile(str(path))
        with patch("src.backend.network_controller.shared_data_dir", return_value=root):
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
        result = window.findChild(QObject, "viewProxyResult")
        self.assertTrue(result.property("visible"))
        result.clicked.emit()
        self.settings.reloadClients.emit("route changed")
        self.assertFalse(save.property("enabled") or result.property("visible"))
        self.backend.applyProxy(PROXY, False)
        self.assertFalse(self.settings.proxy)
