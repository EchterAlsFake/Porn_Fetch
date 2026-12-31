from __future__ import annotations

from unittest.mock import patch

from PySide6.QtCore import QObject

from src.shared.dns_providers import DOH_PROVIDERS
from src.tests.integration.settings_support import SettingsGUITestBase


class TestSystemTabGUI(SettingsGUITestBase):
    """Verifies that every change made on the System settings tab modifies the actual settings file."""

    def test_update_channel_selection_persists_and_checks_again(self):
        self.simulate_combobox("updateChannelSelector", 1)
        self.assertEqual(self.settings_manager.update_channel, "beta")
        self.assert_file_value("Misc/update_channel", "beta")
        self.assertEqual(self.backend.update_checks, 1)
        self.simulate_combobox("updateChannelSelector", 0)
        self.assert_file_value("Misc/update_channel", "stable")
        self.assertEqual(self.backend.update_checks, 2)

    def test_update_channel_keyboard_and_remote_activation(self):
        from pathlib import Path

        from PySide6.QtCore import Qt, QUrl
        from PySide6.QtQml import QQmlProperty
        from PySide6.QtQuick import QQuickItem
        from PySide6.QtTest import QTest

        from src.tests.integration.settings_support import _app

        self.engine.loadData(b'''
            import QtQuick
            import QtQuick.Controls
            import QtQuick.Layouts
            ApplicationWindow {
                id: channelWindow
                width: 600; height: 400; visible: true
                property int backCount: 0
                ColumnLayout {
                    anchors.fill: parent
                    Keys.onReleased: function(event) {
                        if (event.key === Qt.Key_Back || event.key === Qt.Key_Escape) channelWindow.backCount += 1
                    }
                    AppButton { text: "Before" }
                    UpdateChannelSelector {}
                    AppButton { objectName: "afterChannel"; text: "After" }
                }
            }
        ''', QUrl.fromLocalFile(str(Path("src/frontend/UI/ChannelKeyboardHarness.qml").resolve())))
        window = self.engine.rootObjects()[-1]
        selector = window.findChild(QQuickItem, "updateChannelSelector")
        after = window.findChild(QQuickItem, "afterChannel")
        _app.processEvents()
        selector.forceActiveFocus()
        QTest.keyClick(window, Qt.Key_Return)
        self.assertTrue(QQmlProperty(selector, "popup.visible").read())
        QTest.keyClick(window, Qt.Key_Down)
        self.assertEqual(self.settings_manager.update_channel, "stable")
        QTest.keyClick(window, Qt.Key_Select)
        self.assertEqual(self.settings_manager.update_channel, "beta")
        self.assertEqual(self.backend.update_checks, 1)
        QTest.qWait(250)  # Let the popup exit transition finish before reopening.
        QTest.keyClick(window, Qt.Key_Select)
        self.assertTrue(QQmlProperty(selector, "popup.visible").read())
        QTest.keyClick(window, Qt.Key_Back)
        QTest.qWait(250)
        self.assertFalse(QQmlProperty(selector, "popup.visible").read())
        self.assertEqual(window.property("backCount"), 0)
        self.assertTrue(selector.hasActiveFocus())
        QTest.keyClick(window, Qt.Key_Return)
        QTest.keyClick(window, Qt.Key_Escape)
        QTest.qWait(250)
        self.assertFalse(QQmlProperty(selector, "popup.visible").read())
        self.assertEqual(window.property("backCount"), 0)
        QTest.keyClick(window, Qt.Key_Down)
        self.assertTrue(after.hasActiveFocus())
        QTest.keyClick(window, Qt.Key_Back)
        self.assertEqual(window.property("backCount"), 1)
        window.close()

    def test_update_checks_checkbox(self) -> None:
        self.simulate_checkbox("updateChecksCheckBox", False)
        self.assertFalse(self.settings_manager.update_checks)
        self.assert_file_value("Misc/update_checks", False)

        self.simulate_checkbox("updateChecksCheckBox", True)
        self.assertTrue(self.settings_manager.update_checks)
        self.assert_file_value("Misc/update_checks", True)

    def test_supress_errors_checkbox(self) -> None:
        self.simulate_checkbox("supressErrorsCheckBox", True)
        self.assertTrue(self.settings_manager.supress_errors)
        self.assert_file_value("Misc/supress_errors", True)

        self.simulate_checkbox("supressErrorsCheckBox", False)
        self.assertFalse(self.settings_manager.supress_errors)
        self.assert_file_value("Misc/supress_errors", False)

    def test_reporting_mode(self) -> None:
        self.simulate_combobox("reportingModeCombo", 1)
        self.assertFalse(self.settings_manager.error_reporting_full_traceback)
        self.assertTrue(self.settings_manager.enable_logging)
        self.assertTrue(self.settings_manager.error_reporting_decided)
        self.assert_file_value("Misc/network_logging", True)
        self.assert_file_value("Misc/error_reporting_decided", True)

        self.simulate_combobox("reportingModeCombo", 2)
        self.assertTrue(self.settings_manager.error_reporting_full_traceback)
        self.simulate_combobox("reportingModeCombo", 0)
        self.assertFalse(self.settings_manager.error_reporting_full_traceback)
        self.assertFalse(self.settings_manager.enable_logging)
        self.assert_file_value("Misc/network_logging", False)

    def test_trust_environment_checkbox(self) -> None:
        self.simulate_checkbox("trustEnvironmentCheckBox", True)
        self.assertTrue(self.settings_manager.trust_environment)
        self.assert_file_value("Misc/trust_environment", True)

        self.simulate_checkbox("trustEnvironmentCheckBox", False)
        self.assertFalse(self.settings_manager.trust_environment)
        self.assert_file_value("Misc/trust_environment", False)

    def test_debug_mode_checkbox(self) -> None:
        self.simulate_checkbox("debugModeCheckBox", True)
        self.assertTrue(self.settings_manager.debug_mode)
        self.assert_file_value("Misc/debug_mode", True)

        self.simulate_checkbox("debugModeCheckBox", False)
        self.assertFalse(self.settings_manager.debug_mode)
        self.assert_file_value("Misc/debug_mode", False)

    def test_log_level_combobox(self) -> None:
        # Index 2 is "WARNING"
        self.simulate_combobox("logLevelComboBox", 2)
        self.assertEqual(self.settings_manager.log_level, 2)
        self.assert_file_value("Misc/log_level", 2)

        # Index 4 is "CRITICAL"
        self.simulate_combobox("logLevelComboBox", 4)
        self.assertEqual(self.settings_manager.log_level, 4)
        self.assert_file_value("Misc/log_level", 4)

    def test_http_version_textfield(self) -> None:
        self.simulate_textfield("httpVersionInput", "v3")
        self.assertEqual(self.settings_manager.http_version, "v3")
        self.assert_file_value("Misc/http_version", "v3")

    def test_impersonation_textfield(self) -> None:
        self.simulate_textfield("impersonationInput", "safari")
        self.assertEqual(self.settings_manager.impersonation, "safari")
        self.assert_file_value("Misc/impersonation", "safari")

    def test_custom_ja3_textfield(self) -> None:
        ja3_val = "771,4865-4866-4867,0-23-65281-10-11,29-23-24,0"
        self.simulate_textfield("customJA3Input", ja3_val)
        self.assertEqual(self.settings_manager.custom_ja3, ja3_val)
        self.assert_file_value("Misc/custom_ja3", ja3_val)

    def test_interface_textfield(self) -> None:
        self.simulate_textfield("interfaceInput", "tun0")
        self.assertEqual(self.settings_manager.interface, "tun0")
        self.assert_file_value("Misc/interface", "tun0")


class TestPrivacyTabGUI(SettingsGUITestBase):
    """Verifies that every change made on the Privacy settings tab modifies the actual settings file."""

    def test_protected_route_warning_follows_proxy_dns_requirements(self):
        self.root.setProperty("section", 3)
        settings = self.settings_manager
        warning = next(item for item in self.root.findChildren(QObject)
                       if str(item.property("text")).startswith("Connection paused."))
        settings.dns_over_https = False
        settings.require_protected_connection = True
        for proxy, remote, paused in (
            ("https://proxy.invalid:443", True, True),
            ("socks5://127.0.0.1:1080", False, True),
            ("socks5h://127.0.0.1:1080", True, False),
            ("", False, True),
        ):
            with self.subTest(proxy=proxy):
                settings.proxy = proxy
                self.assertEqual(self.root.property("remoteDns"), remote)
                self.assertEqual(warning.property("visible"), paused)
        settings.interface = "eth0"
        self.assertTrue(warning.property("visible"))
        settings.dns_over_https = True
        self.assertFalse(warning.property("visible"))

    def test_failed_privacy_writes_restore_the_visible_selection(self):
        with patch.object(self.settings_manager, "_commit", side_effect=OSError):
            for name in ("requireProtectedConnection", "requireEchCheckBox",
                         "encryptedCHCheckBox", "dnsOverHTTPSCheckBox"):
                check = self.find_control(name)
                old = check.property("checked")
                self.simulate_checkbox(name, not old)
                self.assertEqual(check.property("checked"), old, name)
            for name in ("pqModeCombo", "reportingModeCombo"):
                combo = self.find_control(name)
                old = combo.property("currentIndex")
                self.simulate_combobox(name, 2)
                self.assertEqual(combo.property("currentIndex"), old, name)
        self.settings_manager.require_ech = True
        self.assertTrue(self.find_control("requireEchCheckBox").property("checked"))

    def test_anonymous_mode_checkbox(self) -> None:
        self.simulate_checkbox("anonymousModeCheckBox", True)
        self.assertTrue(self.settings_manager.anonymous_mode)
        self.assert_file_value("Privacy/anonymous_mode", True)

        self.simulate_checkbox("anonymousModeCheckBox", False)
        self.assertFalse(self.settings_manager.anonymous_mode)
        self.assert_file_value("Privacy/anonymous_mode", False)

    def test_encrypted_ch_checkbox(self) -> None:
        self.simulate_checkbox("encryptedCHCheckBox", False)
        self.assertFalse(self.settings_manager.encrypted_ch)
        self.assert_file_value("Privacy/encrypted_ch", False)

        self.simulate_checkbox("encryptedCHCheckBox", True)
        self.assertTrue(self.settings_manager.encrypted_ch)
        self.assert_file_value("Privacy/encrypted_ch", True)

    def test_require_ech_temporarily_overrides_optional_settings(self) -> None:
        self.settings_manager.encrypted_ch = False
        self.settings_manager.dns_over_https = False
        self.simulate_checkbox("requireEchCheckBox", True)
        self.assert_file_value("Privacy/require_ech", True)
        for name in ("encryptedCHCheckBox", "dnsOverHTTPSCheckBox"):
            self.assertTrue(self.find_control(name).property("checked"))
            self.assertFalse(self.find_control(name).property("enabled"))
        self.settings_manager.service_transport = "tor_all"
        self.assertFalse(self.find_control("requireEchCheckBox").property("enabled"))
        self.assertTrue(self.settings_manager.require_ech)
        self.settings_manager.service_transport = "direct"
        self.simulate_checkbox("requireEchCheckBox", False)
        self.assert_file_value("Privacy/require_ech", False)
        self.assertFalse(self.settings_manager.encrypted_ch)
        self.assertFalse(self.settings_manager.dns_over_https)

    def test_key_exchange_and_resolver_presets(self) -> None:
        primary = self.find_control("dnsProviderCombo")
        fallback = self.find_control("dnsFallbackCombo")
        self.assertEqual(primary.property("currentText"), "Applied Privacy")
        self.assertEqual(fallback.property("currentText"), "Off")
        custom = primary.property("count") - 1
        adguard = list(DOH_PROVIDERS).index("AdGuard (unfiltered)")
        self.settings_manager.dns_over_https = False
        self.settings_manager.dns_server = "https://resolver.invalid/custom#127.0.0.1"
        self.assertEqual(primary.property("currentIndex"), custom)
        self.simulate_combobox("pqModeCombo", 2)
        self.assert_file_value("Privacy/pq_mode", "strict")
        toggle = self.find_control("dnsOverHTTPSCheckBox")
        self.assertTrue(toggle.property("checked"))
        self.assertFalse(toggle.property("enabled"))
        self.assertEqual(self.settings_manager.dns_server, "https://resolver.invalid/custom#127.0.0.1")
        self.simulate_combobox("dnsProviderCombo", adguard)
        resolver = "https://unfiltered.adguard-dns.com/dns-query"
        self.assert_file_value("Privacy/dns_server", resolver)
        self.assertEqual(self.find_control("dnsPrimaryInput").property("text"), resolver)
        self.simulate_combobox("dnsFallbackCombo", 0)
        self.assert_file_value("Privacy/fallback_dns", "https://doh.applied-privacy.net/query")
        self.simulate_combobox("dnsFallbackCombo", fallback.property("count") - 1)
        self.assertEqual(self.settings_manager.fallback_dns, "")
        self.simulate_combobox("dnsProviderCombo", custom)
        self.simulate_textfield("dnsPrimaryInput", "https://example.invalid/dns#127.0.0.1")
        self.assertEqual(self.settings_manager.dns_server, "https://example.invalid/dns#127.0.0.1")
        self.simulate_combobox("dnsProviderCombo", 0)
        self.assert_file_value("Privacy/dns_server", "https://doh.applied-privacy.net/query")
        self.simulate_combobox("dnsProviderCombo", adguard)
        for index, value in ((0, "auto"), (1, "prefer")):
            self.simulate_combobox("pqModeCombo", index)
            self.assert_file_value("Privacy/pq_mode", value)
            self.assertFalse(toggle.property("checked"))
            self.assertTrue(toggle.property("enabled"))
            self.assertEqual(self.settings_manager.dns_server, resolver)

    def test_dns_over_https_checkbox(self) -> None:
        self.simulate_checkbox("dnsOverHTTPSCheckBox", False)
        self.assertFalse(self.settings_manager.dns_over_https)
        self.assert_file_value("Privacy/dns_over_https", False)

        self.simulate_checkbox("dnsOverHTTPSCheckBox", True)
        self.assertTrue(self.settings_manager.dns_over_https)
        self.assert_file_value("Privacy/dns_over_https", True)

    def test_service_tor_scope(self) -> None:
        self.simulate_combobox("torRoutingComboBox", 1)
        self.assertEqual(self.settings_manager.service_transport, "tor")
        self.assert_file_value("Privacy/service_transport", "tor")

        self.simulate_combobox("torRoutingComboBox", 0)
        self.assertEqual(self.settings_manager.service_transport, "direct")
        self.assert_file_value("Privacy/service_transport", "direct")

    def test_service_tor_off_by_default(self) -> None:
        self.assertEqual(self.settings_manager.service_transport, "direct")
        self.assertEqual(self.find_control("torRoutingComboBox").property("currentIndex"), 0)

    def test_all_traffic_requires_accepting_notice(self) -> None:
        from PySide6.QtCore import QSizeF
        from PySide6.QtQuick import QQuickWindow
        from PySide6.QtTest import QTest

        # Keep the overlay alive until the settings page and its dialogs are gone.
        self.window = QQuickWindow()
        self.window.resize(900, 700)
        self.root.setParentItem(self.window.contentItem())
        self.root.setSize(QSizeF(900, 700))
        self.window.show()
        self.addCleanup(self.window.close)
        self.simulate_combobox("torRoutingComboBox", 1)
        self.simulate_combobox("torRoutingComboBox", 2)
        warning = self.find_control("torAllTrafficWarning")
        self.assertTrue(warning.property("visible"))
        self.assertEqual(self.settings_manager.service_transport, "tor")
        warning.reject()
        QTest.qWait(250)
        self.assertEqual(self.settings_manager.service_transport, "tor")
        self.assertEqual(self.find_control("torRoutingComboBox").property("currentIndex"), 1)
        self.simulate_combobox("torRoutingComboBox", 2)
        warning.accept()
        self.assertEqual(self.settings_manager.service_transport, "tor_all")
        self.assert_file_value("Privacy/service_transport", "tor_all")
        self.assertEqual(self.find_control("torRoutingComboBox").property("currentIndex"), 2)

    def test_primary_dns_textfield(self) -> None:
        test_dns = "https://1.1.1.1/dns-query"
        self.simulate_textfield("dnsPrimaryInput", test_dns)
        self.assertEqual(self.settings_manager.dns_server, test_dns)
        self.assert_file_value("Privacy/dns_server", test_dns)

    def test_fallback_dns_textfield(self) -> None:
        test_dns = "https://8.8.8.8/dns-query"
        self.simulate_textfield("dnsFallbackInput", test_dns)
        self.assertEqual(self.settings_manager.fallback_dns, test_dns)
        self.assert_file_value("Privacy/fallback_dns", test_dns)

    def test_proxy_window_configuration(self) -> None:
        # Applying proxy through ProxyWindow accepted signal
        self.simulate_proxy_acceptance("socks5://127.0.0.1:1080", False)
        self.assertEqual(self.settings_manager.proxy, "socks5://127.0.0.1:1080")
        self.assertFalse(self.settings_manager.proxy_ssl_verification)
        self.assert_file_value("Privacy/proxy", "socks5://127.0.0.1:1080")
        self.assert_file_value("Privacy/proxy_ssl_verification", False)

        # Disabling proxy
        self.simulate_proxy_acceptance("", True)
        self.assertEqual(self.settings_manager.proxy, "")
        self.assertTrue(self.settings_manager.proxy_ssl_verification)
        self.assert_file_value("Privacy/proxy", "")
        self.assert_file_value("Privacy/proxy_ssl_verification", True)

