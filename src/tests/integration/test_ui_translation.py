"""Offline GUI language compatibility and live translation contracts."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QFile, QLibraryInfo, QLocale, QObject, QSettings, Qt, QTranslator, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine

from src.backend.config import SettingsManager
from src.backend.creator_storage import CreatorStorage
from src.backend.qml_lifecycle import destroy_qml_engine
from src.backend.ui_languages import RELEASE_LOCALES, catalog_for_locale
from src.backend.ui_translation import UiTranslation
from src.frontend.UI import resources  # noqa: F401


class TranslationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = QSettings(str(Path(self.temp.name) / "settings.ini"), QSettings.Format.IniFormat)
        self.settings = SettingsManager(self.store)
        self.previous_locale = QLocale()
        self.previous_direction = self.app.layoutDirection()
        self.engine = None

    def tearDown(self):
        if self.engine is not None:
            destroy_qml_engine(self.engine)
        QLocale.setDefault(self.previous_locale)
        self.app.setLayoutDirection(self.previous_direction)
        self.temp.cleanup()

    def test_legacy_preferences_migrate_and_locale_survives_restart(self):
        self.store.setValue("UI/language", 2)
        self.settings.refresh()
        self.assertEqual(self.settings.language, 2)
        self.assertFalse(self.store.contains("UI/language"))
        self.assertEqual(self.store.value("UI/language_locale"), "de_DE")
        self.settings.language = 5
        self.assertEqual(SettingsManager(self.store).language, 5)
        self.assertEqual(self.store.value("UI/language_locale"), "it")
        self.assertFalse(self.store.contains("UI/language"))

    def test_region_matching(self):
        self.assertEqual(catalog_for_locale("de_AT"), "de_DE")
        self.assertEqual(catalog_for_locale("es_MX"), "es")
        self.assertEqual(catalog_for_locale("hi"), "hi_IN")
        self.assertEqual(catalog_for_locale("fr_CA"), "fr")
        self.assertEqual(catalog_for_locale("nl_BE"), "nl")
        self.assertEqual(catalog_for_locale("pt-br"), "pt_BR")
        self.assertEqual(catalog_for_locale("bn_BD"), "bn")
        self.assertEqual(catalog_for_locale("zh-hans"), "zh_CN")
        self.assertEqual(catalog_for_locale("zh_Hans_SG"), "zh_CN")
        self.assertIsNone(catalog_for_locale("zh_TW"))
        self.assertIsNone(catalog_for_locale("zh_Hant_HK"))

    def _new_engine(self):
        # A simulated restart must release the previous engine's translators.
        if self.engine is not None:
            destroy_qml_engine(self.engine)
        self.engine = QQmlApplicationEngine()
        return self.engine

    def _load_translated_gui(self):
        engine = self._new_engine()
        translation = UiTranslation(self.settings, engine)
        engine.rootContext().setContextProperty("appSettings", self.settings)
        engine.rootContext().setContextProperty("uiTranslation", translation)
        ui = Path(__file__).resolve().parents[2] / "frontend/UI"
        engine.loadData(b'''import QtQuick
Item {
    GuiLanguageSelector {}
    property string label: qsTranslate("DownloadsPage", "Download")
    property string missing: qsTranslate("DownloadsPage", "Untranslated fixture")
}''', QUrl.fromLocalFile(str(ui / 'TranslationFixture.qml')))
        return engine, translation

    def test_new_release_languages_are_selectable_and_load_after_restart(self):
        labels = {
            "Deutsch": ("de_DE", "Herunterladen"),
            "Español": ("es", "Descargar"),
            "हिन्दी": ("hi_IN", "डाउनलोड करें"),
            "简体中文": ("zh_CN", "下载"),
            "Français": ("fr", "Télécharger"),
            "Nederlands": ("nl", "Downloaden"),
            "Português (Brasil)": ("pt_BR", "Baixar"),
            "বাংলা": ("bn", "ডাউনলোড"),
        }
        with patch.dict(os.environ, {"PORN_FETCH_PREVIEW_TRANSLATIONS": "0"}):
            engine, translation = self._load_translated_gui()
            options = {option["label"]: option["index"] for option in translation.property("languages")}
            for label, (locale, action) in labels.items():
                with self.subTest(locale=locale):
                    self.settings.language = options[label]
                    self.assertEqual(self.store.value("UI/language_locale"), locale)
                    restarted, translated = self._load_translated_gui()
                    self.assertTrue(translated.catalog_loaded)
                    root = restarted.rootObjects()[0]
                    self.assertEqual(root.property("label"), action)
                    picker = root.findChild(QObject, "guiLanguageComboBox")
                    self.assertEqual(picker.property("currentText"), label)

    def test_network_migration_and_check_have_translations_in_shipped_catalogs(self):
        for locale in RELEASE_LOCALES:
            path = f":/translations/{locale}.qm"
            if not QFile.exists(path):
                continue  # Incomplete languages can be excluded from a release.
            with self.subTest(locale=locale):
                catalog = QTranslator()
                self.assertTrue(catalog.load(path))
                self.assertTrue(catalog.translate("NetworkMigration", "Choose your connection"))
                self.assertTrue(catalog.translate("NetworkCheck", "Check connection"))
                self.assertTrue(catalog.translate("NetworkCheck", "The test request used a proxy."))
                self.assertTrue(catalog.translate("TorStatus", "Connected through Tor."))
                self.assertIn("%1", catalog.translate("TorStatus", "Connecting to Tor… %1%"))

    def test_website_guidance_is_translated_without_changing_shared_copy(self):
        from src.backend.application import Backend
        from src.shared.supported_websites import supported_websites

        english = supported_websites()
        for locale in RELEASE_LOCALES:
            with self.subTest(locale=locale):
                catalog = QTranslator()
                self.assertTrue(catalog.load(f":/translations/{locale}.qm"))
                self.assertTrue(self.app.installTranslator(catalog))
                try:
                    sites = Backend.matchingWebsites(None, "")
                    for site, original in zip(sites, english, strict=True):
                        for field in ("details", "notice"):
                            if not original[field]:
                                self.assertEqual(site[field], "")
                                continue
                            expected = catalog.translate("SupportedWebsitesPage", original[field])
                            self.assertTrue(expected, (original["id"], field))
                            self.assertEqual(site[field], expected)
                            self.assertNotEqual(site[field], original[field])
                finally:
                    self.app.removeTranslator(catalog)
        self.assertEqual(supported_websites(), english)

    def test_library_import_warning_uses_the_bridge_context_in_every_release(self):
        downloads = SimpleNamespace(rowCount=lambda: 1)
        storage = CreatorStorage(SimpleNamespace(tracker=None, backend=SimpleNamespace(_downloads_model=downloads)))
        warning = "Clear the Downloads queue before importing a library. Saved completed files are kept."
        for locale in RELEASE_LOCALES:
            with self.subTest(locale=locale):
                catalog = QTranslator()
                self.assertTrue(catalog.load(f":/translations/{locale}.qm"))
                expected = catalog.translate("CreatorBridge", warning)
                self.assertTrue(expected)
                self.assertNotEqual(expected, warning)
                self.assertTrue(self.app.installTranslator(catalog))
                try:
                    with self.assertRaises(ValueError) as raised:
                        storage._require_empty_queue()
                    self.assertEqual(str(raised.exception), expected)
                finally:
                    self.app.removeTranslator(catalog)

    def test_language_change_is_applied_on_restart_with_english_fallback(self):
        language_path = ":/translations/de_DE.qm"
        if not QFile.exists(language_path):
            language_path = ":/translations/drafts/de_DE.qm"
        catalog = QTranslator()
        self.assertTrue(catalog.load(language_path))
        expected = catalog.translate("DownloadsPage", "Download") or "Download"
        self.settings.language = 1
        with patch.dict(os.environ, {"PORN_FETCH_PREVIEW_TRANSLATIONS": "1"}), \
                patch.object(QLocale, "system", return_value=QLocale("en_US")):
            engine, translation = self._load_translated_gui()
            self.assertEqual(engine.rootObjects()[0].property("label"), "Download")
            item = engine.rootObjects()[0]
            picker = item.findChild(QObject, "guiLanguageComboBox")
            self.assertTrue(picker.property("enabled"))
            self.assertEqual(picker.property("currentText"), "English")
            position = next(i for i, option in enumerate(translation.property("languages")) if option["index"] == 2)
            picker.setProperty("currentIndex", position)
            picker.activated.emit(position)
            self.assertEqual(self.settings.language, 2)
            self.assertEqual(translation.startupPreference, 1)
            self.assertEqual(engine.uiLanguage(), "en_US")
            self.assertEqual(engine.rootObjects()[0].property("label"), "Download")

            restarted, translated = self._load_translated_gui()
            self.assertTrue(translated.catalog_loaded)
            self.assertEqual(translated.startupPreference, 2)
            self.assertEqual(restarted.uiLanguage(), "de_DE")
            root = restarted.rootObjects()[0]
            self.assertEqual(root.property("label"), expected)
            self.assertEqual(root.property("missing"), "Untranslated fixture")

    def test_english_keeps_regional_date_formats(self):
        for preference, name in ((0, "en_GB"), (0, "en_AU"), (1, "en_GB")):
            self.settings.language = preference
            region = QLocale(name)
            with self.subTest(region=name, preference=preference), patch.object(QLocale, "system", return_value=region):
                engine, translation = self._load_translated_gui()
                self.assertEqual(engine.uiLanguage(), name)
                self.assertEqual(QLocale().dateFormat(QLocale.FormatType.ShortFormat),
                                 region.dateFormat(QLocale.FormatType.ShortFormat))
                self.assertEqual(translation.startupPreference, preference)
                self.assertEqual(engine.rootObjects()[0].property("label"), "Download")

    def test_qt_catalog_falls_back_to_app_region_without_changing_formatting(self):
        self.settings.language = 0
        for name, catalog in (("pt_PT", "pt_BR"), ("zh_SG", "zh_CN")):
            # Give Qt only the fallback files, independent of the host Qt installation.
            with self.subTest(region=name), patch.object(QLocale, "system", return_value=QLocale(name)), \
                    patch.object(QLibraryInfo, "path", return_value=self.temp.name):
                files = {f"{module}_{catalog}.qm" for module in ("qtbase", "qtdeclarative")}
                for filename in files:
                    self.assertTrue(QFile.copy(f":/translations/{catalog}.qm", str(Path(self.temp.name) / filename)))
                engine, translation = self._load_translated_gui()
                self.assertTrue(translation.catalog_loaded)
                self.assertEqual(engine.uiLanguage(), name)
                self.assertEqual(QLocale().name(), name)
                loaded = {Path(t.filePath()).name for t in translation.findChildren(QTranslator)}
                self.assertTrue(files.issubset(loaded))

    def test_teardown_restores_process_locale_direction_and_translations(self):
        QLocale.setDefault(QLocale("ar_EG"))
        self.app.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        previous = QCoreApplication.translate("DownloadsPage", "Download")
        self.settings.language = 2
        engine, _ = self._load_translated_gui()
        self.assertEqual(QLocale().name(), "de_DE")
        self.assertEqual(self.app.layoutDirection(), Qt.LayoutDirection.LeftToRight)
        destroy_qml_engine(engine)
        self.assertEqual(QLocale().name(), "ar_EG")
        self.assertEqual(self.app.layoutDirection(), Qt.LayoutDirection.RightToLeft)
        self.assertEqual(QCoreApplication.translate("DownloadsPage", "Download"), previous)

    def _catalog_directory(self):
        directory = Path(self.temp.name) / "translations"
        directory.mkdir()
        for code in ("en", *RELEASE_LOCALES):
            resource = QFile(f":/translations/{code}.qm")
            self.assertTrue(resource.open(QFile.OpenModeFlag.ReadOnly))
            # QFile.copy preserves the resource's read-only attribute on Windows.
            (directory / f"{code}.qm").write_bytes(bytes(resource.readAll()))
            resource.close()
        self.enterContext(patch("src.backend.ui_translation._CATALOG_DIR", str(directory)))
        return directory

    def test_invalid_catalog_is_hidden_without_overwriting_the_preference(self):
        directory = self._catalog_directory()
        self.settings.language = 2
        german = directory / "de_DE.qm"
        german.unlink()
        german.write_bytes(b"bad catalog")
        with self.assertLogs("src.backend.ui_translation", level="WARNING") as messages:
            engine, translation = self._load_translated_gui()
        self.assertIn("de_DE", messages.output[0])
        self.assertFalse(translation.catalog_loaded)
        self.assertEqual(translation.startupPreference, 1)
        self.assertNotIn(2, [item["index"] for item in translation.property("languages")])
        root = engine.rootObjects()[0]
        self.assertEqual(root.property("label"), "Download")
        self.assertEqual(root.findChild(QObject, "guiLanguageComboBox").property("currentText"), "English")
        self.assertEqual(self.store.value("UI/language_locale"), "de_DE")
        german.unlink()
        self.assertTrue(QFile.copy(":/translations/de_DE.qm", str(german)))
        _, restored = self._load_translated_gui()
        self.assertTrue(restored.catalog_loaded)
        self.assertEqual(restored.startupPreference, 2)

    def test_failed_install_tries_next_system_language_and_removes_qt_translations(self):
        self.settings.language = 0
        install = QGuiApplication.installTranslator

        def reject_german(translator):
            return translator.filePath() != ":/translations/de_DE.qm" and install(translator)

        original_cancel = QCoreApplication.translate("QPlatformTheme", "Cancel")
        with patch.object(QLocale, "uiLanguages", return_value=["de-AT", "de", "en-GB"]), \
                patch.object(QGuiApplication, "installTranslator", side_effect=reject_german), \
                self.assertLogs("src.backend.ui_translation", level="WARNING"):
            engine, translation = self._load_translated_gui()
        self.assertEqual(engine.uiLanguage(), "en_GB")
        self.assertEqual(translation.startupPreference, 0)
        self.assertNotIn(2, [item["index"] for item in translation.property("languages")])
        self.assertEqual(QCoreApplication.translate("QPlatformTheme", "Cancel"), original_cancel)

    def test_partial_catalog_requires_preview_and_english_plural_is_available(self):
        directory = self._catalog_directory()
        (directory / "drafts").mkdir()
        (directory / "de_DE.qm").rename(directory / "drafts/de_DE.qm")
        self.settings.language = 2
        with patch.dict(os.environ, {"PORN_FETCH_PREVIEW_TRANSLATIONS": "0"}):
            engine, translation = self._load_translated_gui()
            self.assertFalse(translation.catalog_loaded)
            self.assertNotIn(2, [option["index"] for option in translation.property("languages")])
            self.assertEqual(engine.uiLanguage(), "en_US")
            self.assertEqual(QCoreApplication.translate("CreatorsPage", "%n video(s) found", None, 1), "1 video found")
            self.assertEqual(QCoreApplication.translate("CreatorsPage", "%n video(s) found", None, 2), "2 videos found")
        with patch.dict(os.environ, {"PORN_FETCH_PREVIEW_TRANSLATIONS": "1"}):
            engine, translation = self._load_translated_gui()
            self.assertTrue(translation.catalog_loaded)
            self.assertEqual(engine.uiLanguage(), "de_DE")

    def test_accessibility_preferences_persist(self):
        self.settings.reduced_motion = True
        self.settings.high_contrast = True
        reloaded = SettingsManager(self.store)
        self.assertTrue(reloaded.reduced_motion)
        self.assertTrue(reloaded.high_contrast)

    def test_help_button_exposes_action_and_touch_target(self):
        from PySide6.QtCore import QObject
        from PySide6.QtGui import QAccessible, QAccessibleActionInterface

        engine = self._new_engine()
        engine.rootContext().setContextProperty("appSettings", self.settings)
        ui = Path(__file__).resolve().parents[2] / "frontend/UI"
        engine.loadData(b'import QtQuick\nimport QtQuick.Controls\nApplicationWindow { visible: true; width: 640; height: 480; HelpButton { objectName: "help"; helpText: "Accessible help fixture" } }', QUrl.fromLocalFile(str(ui / "AccessibilityFixture.qml")))
        self.app.processEvents()
        window = engine.rootObjects()[0]
        button = window.findChild(QObject, "help")
        self.assertIsNotNone(button)
        self.assertGreaterEqual(button.property("implicitHeight"), 48)
        self.assertGreaterEqual(button.property("implicitWidth"), 48)
        interface = QAccessible.queryAccessibleInterface(button)
        self.assertIsNotNone(interface)
        self.assertEqual(interface.text(QAccessible.Text.Name), "Help")
        action = interface.actionInterface()
        self.assertIn(QAccessibleActionInterface.pressAction(), action.actionNames())
        action.doAction(QAccessibleActionInterface.pressAction())
        self.app.processEvents()
        dialog = button.findChild(QObject, "helpDialog")
        self.assertTrue(dialog.property("visible"))
        window.close()
