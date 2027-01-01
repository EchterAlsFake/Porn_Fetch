from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QMetaObject, QObject, QUrl
from PySide6.QtGui import QAccessible
from PySide6.QtQuick import QQuickWindow

from src.tests.integration.settings_support import SettingsGUITestBase


class TestInputMaskingAndValidation(SettingsGUITestBase):
    """Verifies that input masking, regular expression validators, and safe fallbacks operate properly in QML."""

    def test_http_version_validation(self) -> None:
        tf = self.find_control("httpVersionInput")

        # Valid v1
        tf.setProperty("text", "v1")
        self.assertTrue(tf.property("acceptableInput"))
        tf.editingFinished.emit()
        self.assertEqual(self.settings_manager.http_version, "v1")

        # Valid v3
        tf.setProperty("text", "v3")
        self.assertTrue(tf.property("acceptableInput"))
        tf.editingFinished.emit()
        self.assertEqual(self.settings_manager.http_version, "v3")

        # Invalid v9: should fail acceptableInput, reject update, and restore previous setting
        tf.setProperty("text", "v9")
        self.assertFalse(tf.property("acceptableInput"))
        tf.editingFinished.emit()
        self.assertEqual(self.settings_manager.http_version, "v3")
        self.assertEqual(tf.property("text"), "v3")
        self.settings_manager.http_version = "v1"
        self.assertEqual(tf.property("text"), "v1")

    def test_incomplete_network_edit_is_restored_on_focus_loss(self):
        from PySide6.QtCore import QSizeF
        from PySide6.QtTest import QTest

        window = QQuickWindow()
        window.resize(980, 660)
        self.root.setParentItem(window.contentItem())
        self.root.setSize(QSizeF(window.size()))
        self.root.setProperty("section", 3)
        self.addCleanup(window.close)
        window.show()
        QTest.qWait(50)
        version = self.find_control("httpVersionInput")
        version.forceActiveFocus()
        version.setProperty("text", "v")
        self.assertFalse(version.property("acceptableInput"))
        self.find_control("interfaceInput").forceActiveFocus()
        self.assertEqual(version.property("text"), self.settings_manager.http_version)

    def test_dns_inputs_validation(self) -> None:
        primary = self.find_control("dnsPrimaryInput")
        fallback = self.find_control("dnsFallbackInput")

        # Valid DoH URLs
        primary.setProperty("text", "https://security.cloudflare-dns.com/dns-query")
        self.assertTrue(primary.property("acceptableInput"))
        primary.editingFinished.emit()
        self.assertEqual(self.settings_manager.dns_server, "https://security.cloudflare-dns.com/dns-query")

        fallback.setProperty("text", "https://dns.quad9.net/dns-query")
        self.assertTrue(fallback.property("acceptableInput"))
        fallback.editingFinished.emit()
        self.assertEqual(self.settings_manager.fallback_dns, "https://dns.quad9.net/dns-query")

        # Invalid strings containing spaces
        primary.setProperty("text", "https://invalid url with spaces")
        self.assertFalse(primary.property("acceptableInput"))
        primary.editingFinished.emit()
        self.assertEqual(self.settings_manager.dns_server, "https://security.cloudflare-dns.com/dns-query")
        self.assertEqual(primary.property("text"), "https://security.cloudflare-dns.com/dns-query")

        fallback.setProperty("text", "not a valid dns address")
        self.assertFalse(fallback.property("acceptableInput"))
        fallback.editingFinished.emit()
        self.assertEqual(self.settings_manager.fallback_dns, "https://dns.quad9.net/dns-query")
        self.assertEqual(fallback.property("text"), "https://dns.quad9.net/dns-query")

    def test_custom_ja3_validation(self) -> None:
        tf = self.find_control("customJA3Input")

        # Valid JA3 format
        valid_ja3 = "771,4865-4866-4867,0-23-65281,29-23,0"
        tf.setProperty("text", valid_ja3)
        self.assertTrue(tf.property("acceptableInput"))
        tf.editingFinished.emit()
        self.assertEqual(self.settings_manager.custom_ja3, valid_ja3)

        # Invalid JA3 containing letters
        tf.setProperty("text", "invalid_letters_here")
        self.assertFalse(tf.property("acceptableInput"))
        tf.editingFinished.emit()
        self.assertEqual(self.settings_manager.custom_ja3, valid_ja3)
        self.assertEqual(tf.property("text"), valid_ja3)

    def test_interface_validation(self) -> None:
        tf = self.find_control("interfaceInput")

        # Valid interface
        tf.setProperty("text", "wlan0")
        self.assertTrue(tf.property("acceptableInput"))
        tf.editingFinished.emit()
        self.assertEqual(self.settings_manager.interface, "wlan0")

        # Invalid interface containing space
        tf.setProperty("text", "wlan 0 invalid")
        self.assertFalse(tf.property("acceptableInput"))
        tf.editingFinished.emit()
        self.assertEqual(self.settings_manager.interface, "wlan0")
        self.assertEqual(tf.property("text"), "wlan0")

    def test_impersonation_validation(self) -> None:
        tf = self.find_control("impersonationInput")

        # Valid impersonation
        tf.setProperty("text", "safari_15_5")
        self.assertTrue(tf.property("acceptableInput"))
        tf.editingFinished.emit()
        self.assertEqual(self.settings_manager.impersonation, "safari_15_5")

        # Invalid impersonation with special characters
        tf.setProperty("text", "chrome@#$%")
        self.assertFalse(tf.property("acceptableInput"))
        tf.editingFinished.emit()
        self.assertEqual(self.settings_manager.impersonation, "safari_15_5")
        self.assertEqual(tf.property("text"), "safari_15_5")

    def test_path_sanitization_and_empty_protection(self) -> None:
        out_tf = self.find_control("outputPathInput")
        db_tf = self.find_control("databasePathInput")

        # Path with surrounding spaces gets trimmed
        videos = str(self.ini_path.parent / "custom videos")
        database = str(self.ini_path.parent / "custom database")
        out_tf.setProperty("text", f"   {videos}   ")
        out_tf.editingFinished.emit()
        self.assertEqual(self.settings_manager.output_path, videos)

        db_tf.setProperty("text", f"   {database}   ")
        db_tf.editingFinished.emit()
        self.assertEqual(self.settings_manager.pocketbase_data_path, database)

        # Empty or whitespace-only path is rejected and restored to previous valid path
        out_tf.setProperty("text", "   ")
        out_tf.editingFinished.emit()
        self.assertEqual(self.settings_manager.output_path, videos)
        self.assertEqual(out_tf.property("text"), videos)

        db_tf.setProperty("text", "   ")
        db_tf.editingFinished.emit()
        self.assertEqual(self.settings_manager.pocketbase_data_path, database)
        self.assertEqual(db_tf.property("text"), database)


class TestVideoPicker(SettingsGUITestBase):
    def test_folder_pickers_reject_a_different_parent_and_accept_the_shown_folder(self):
        root = Path(self.temp_dir.name)
        shown = root / "shown #1 %20"
        intended = shown / "chosen ü"
        other = root / "other"
        intended.mkdir(parents=True)
        other.mkdir()
        window = QQuickWindow()
        window.show()
        self.addCleanup(window.close)
        for name, setting in (("outputFolderDialog", "output_path"),
                              ("pocketbaseFolderDialog", "pocketbase_data_path")):
            with self.subTest(picker=name):
                picker = self.find_control(name)
                picker.setProperty("parentWindow", window)
                previous = getattr(self.settings_manager, setting)

                def choose(path):
                    picker.setProperty("currentFolder", QUrl.fromLocalFile(str(shown)))
                    picker.submitFolder(QUrl.fromLocalFile(str(path)))

                choose(other)
                self.assertEqual(getattr(self.settings_manager, setting), previous)
                warning = picker.findChild(QObject, "folderMismatchWarning")
                self.assertIsNotNone(warning)
                self.assertTrue(warning.property("visible"))
                QMetaObject.invokeMethod(warning, "close")
                for path in (intended, shown):
                    choose(path)
                    self.assertEqual(getattr(self.settings_manager, setting), str(path))

    def test_video_picker_rejects_files_outside_a_misread_folder(self):
        picker = self.find_control("metadataVideoPicker")
        editor = self.find_control("metadataVideoFile")
        window = QQuickWindow()
        window.show()
        self.addCleanup(window.close)
        picker.setProperty("parentWindow", window)
        root = Path(self.temp_dir.name)
        other = root / "other.mp4"
        other.touch()
        folders = ["folder #1", "folder %20", "folder %23"]
        if os.name != "nt":  # A question mark is not a valid Windows filename.
            folders.append("folder ?")
        for name in folders:
            with self.subTest(folder=name):
                folder = root / name
                folder.mkdir()
                expected = folder / "clip #1 %20+ ü.mp4"
                expected.touch()
                picker.setProperty("selectedFile", QUrl.fromLocalFile(str(other)))
                picker.setProperty("currentFolder", QUrl.fromLocalFile(str(folder)))
                editor.setProperty("text", "previous")
                picker.accepted.emit()
                self.assertEqual(editor.property("text"), "previous")
                warning = picker.findChild(QObject, "folderMismatchWarning")
                self.assertIsNotNone(warning)
                self.assertTrue(warning.property("visible"))
                QMetaObject.invokeMethod(warning, "close")
                picker.setProperty("selectedFile", QUrl.fromLocalFile(str(expected)))
                picker.accepted.emit()
                self.assertEqual(editor.property("text"), str(expected))


class TestSettingsAccessibility(SettingsGUITestBase):
    """Verifies that all GUI controls expose correct Accessible properties for screen readers."""

    def test_folder_actions_and_help_buttons_identify_their_target(self) -> None:
        def accessible_name(button):
            interface = QAccessible.queryAccessibleInterface(button)
            self.assertIsNotNone(interface)
            self.assertEqual(interface.role(), QAccessible.Role.Button)
            return interface.text(QAccessible.Text.Name)

        self.addCleanup(QAccessible.setActive, QAccessible.isActive())
        QAccessible.setActive(True)
        self.settings_manager.anonymous_mode = True
        self.settings_manager.output_path = "/private/synthetic-output"
        self.settings_manager.pocketbase_data_path = "/private/synthetic-history"
        self.assertEqual(accessible_name(self.find_control("openOutputFolderButton")), "Open (Output Path)")
        self.assertEqual(accessible_name(self.find_control("openPocketBaseFolderButton")), "Open (PocketBase Data Folder)")
        help_names = [accessible_name(item) for item in self.root.findChildren(QObject, "preferenceHelp")
                      if item.property("helpText")]
        self.assertIn("Help: Default quality", help_names)
        self.assertIn("Help: Skip existing files", help_names)
        self.assertIn("Help: Interface language", help_names)
        self.assertNotIn("Help", help_names)
        self.assertNotIn("Help: ", help_names)
        self.assertEqual(len(help_names), len(set(help_names)))

        # A language refresh re-evaluates the button names while the editors are masked.
        for button, label in (("openOutputFolderButton", "Output Path"),
                              ("openPocketBaseFolderButton", "PocketBase Data Folder")):
            control = self.find_control(button)
            control.setProperty("text", "Öffnen")
            self.assertEqual(accessible_name(control), f"Öffnen ({label})")

    def test_accessible_properties_on_controls(self) -> None:
        controls_to_check = [
            ("defaultQualityCombo", "Quality"),
            ("modelVideosCombo", "Model Videos"),
            ("contentLanguageComboBox", "Content Language"),
            ("strictEnforcementCheckBox", "Strict Enforcement for content language"),
            ("resultLimitSpinBox", "Max Result Limit"),
            ("outputPathInput", "Output Path"),
            ("writeMetadataCheckBox", "Write metadata"),
            ("skipExistingFilesCheckBox", "Skip existing files"),
            ("trackVideosCheckBox", "Save download history on this device"),
            ("databasePathInput", "PocketBase Data Folder"),
            ("downloadWorkersSpinBox", "Download workers"),
            ("networkDelaySpinBox", "Network delay"),
            ("parallelDownloadsSpinBox", "Parallel Downloads"),
            ("retriesSpinBox", "Maximum retries"),
            ("timeoutSpinBox", "Maximum timeout (seconds)"),
            ("processingDelaySpinBox", "Processing Delay"),
            ("speedLimitSpinBox", "Speed Limit"),
            ("videosConcurrencySpinBox", "Videos Concurrency"),
            ("pagesConcurrencySpinBox", "Pages Concurrency"),
            ("updateChecksCheckBox", "Check for updates at startup"),
            ("supressErrorsCheckBox", "Reduce repeated error announcements"),
            ("reportingModeCombo", "Error reporting"),
            ("trustEnvironmentCheckBox", "Trust Environment"),
            ("openLogFolderButton", "Open log folder"),
            ("debugModeCheckBox", "Enable Debug Mode"),
            ("logLevelComboBox", "Log Level"),
            ("httpVersionInput", "HTTP Version"),
            ("impersonationInput", "Browser Impersonation Target"),
            ("customJA3Input", "Custom JA3 String"),
            ("interfaceInput", "Network Interface or IP"),
            ("anonymousModeCheckBox", "Hide sensitive details on screen"),
            ("encryptedCHCheckBox", "Encrypted Client Hello"),
            ("dnsOverHTTPSCheckBox", "DNS over HTTPS"),
            ("requireEchCheckBox", "Require ECH for media"),
            ("torRoutingComboBox", "Tor routing"),
            ("pqModeCombo", "Post-quantum key exchange"),
            ("dnsProviderCombo", "Primary DNS server"),
            ("dnsFallbackCombo", "Fallback DNS server"),
            ("dnsPrimaryInput", "Primary DNS over HTTPS Server"),
            ("dnsFallbackInput", "Fallback DNS over HTTPS Server"),
            ("guiLanguageComboBox", "Interface language"),
            ("fontSizeSpinBox", "Font Size"),
            ("coreStyleComboBox", "Application Style"),
            ("darkModeSwitch", "Dark Mode"),
            ("accentColorComboBox", "Application Accent Color"),
            ("resetSettingsButton", "Reset Porn Fetch to default settings"),
        ]

        for obj_name, expected_name in controls_to_check:
            ctrl = self.find_control(obj_name)
            self.assertIsNotNone(ctrl, f"Control {obj_name} not found in QML hierarchy")
            iface = QAccessible.queryAccessibleInterface(ctrl)
            if iface is not None:
                acc_name = iface.text(QAccessible.Text.Name)
                self.assertEqual(acc_name, expected_name, f"Accessible name mismatch for {obj_name}")

