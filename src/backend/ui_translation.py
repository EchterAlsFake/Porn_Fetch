"""Install the GUI language before creating any user-facing objects."""
import logging
import os

from PySide6.QtCore import Property, QFile, QLibraryInfo, QLocale, QObject, QTranslator
from PySide6.QtGui import QGuiApplication

from src.backend.ui_languages import LANGUAGE_INDEX, LANGUAGES, RELEASE_LOCALES, resolve_locale

logger = logging.getLogger(__name__)
_CATALOG_DIR = ":/translations"


def _load_catalog(code: str, preview: bool) -> QTranslator | None:
    """Only offer catalogs that Qt can read, including opt-in previews."""
    path = f"{_CATALOG_DIR}/{code}.qm"
    if not QFile.exists(path):
        draft = f"{_CATALOG_DIR}/drafts/{code}.qm"
        if not QFile.exists(draft):
            logger.warning("Missing interface translation for %s", code)
            return None
        if not preview:
            return None
        path = draft

    translator = QTranslator()
    if not translator.load(path) or translator.isEmpty() or translator.language() != code:
        logger.warning("Invalid interface translation at %s", path)
        return None
    return translator


def _install_qt_catalog(parent: QObject, module: str, locale: QLocale, catalog: str) -> None:
    # Prefer native regional strings, then try the app's translation region
    # (for example, qtbase_pt_BR when pt_PT is unavailable).
    path = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
    translator = QTranslator(parent)
    for candidate in dict.fromkeys((locale, QLocale(catalog))):
        if translator.load(candidate, module, "_", path) and not translator.isEmpty():
            if QGuiApplication.installTranslator(translator):
                return
            logger.warning("Could not install %s translation for %s", module, candidate.name())
    logger.debug("No %s translation for %s", module, locale.name())


class UiTranslation(QObject):
    def __init__(self, settings, engine):
        super().__init__(engine)
        preview = os.environ.get("PORN_FETCH_PREVIEW_TRANSLATIONS") == "1"
        catalogs = {code: loaded for code in RELEASE_LOCALES if (loaded := _load_catalog(code, preview))}

        # Install English plural forms first. Only the selected translators
        # stay alive as children of this engine's adapter.
        source = _load_catalog("en", False)
        if source is not None:
            source.setParent(self)
            if not QGuiApplication.installTranslator(source):
                logger.warning("Could not install English plural forms")

        self._startup_preference = settings.language
        code = LANGUAGES[self._startup_preference].code
        system = QLocale.system()
        if code == "system":
            preferences = system.uiLanguages()
        elif "_" not in code and system.name().partition("_")[0] == code:
            # An explicit language-only choice such as English should keep
            # the matching system region even when it isn't the first UI language.
            preferences = [system.name()]
        else:
            preferences = [code]
        self.catalog_loaded = False
        while True:
            catalog, candidate = resolve_locale(preferences, catalogs)
            locale = QLocale(candidate)
            if catalog == "en":
                break
            translator = catalogs[catalog]
            for module in ("qtbase", "qtdeclarative"):
                _install_qt_catalog(translator, module, locale, catalog)
            # Install app strings last, so they have priority over Qt's own.
            if QGuiApplication.installTranslator(translator):
                translator.setParent(self)
                self.catalog_loaded = True
                break
            logger.warning("Could not install interface translation for %s", catalog)
            for child in translator.findChildren(QTranslator):
                QGuiApplication.removeTranslator(child)
            del catalogs[catalog]

        self._apply_locale(locale)
        engine.setUiLanguage(locale.name())
        #: Option in Appearance settings. Follow the operating system's preferred UI languages.
        system_label = self.tr("System default")
        self._options = [
            {"index": index, "label": system_label if language.code == "system" else language.label}
            for index, language in enumerate(LANGUAGES)
            if language.code in {"system", "en"} or language.code in catalogs
        ]
        if code not in {"system", "en"} and code not in catalogs:
            self._startup_preference = LANGUAGE_INDEX["en"]

    def _apply_locale(self, locale: QLocale) -> None:
        previous_locale = QLocale()
        previous_direction = QGuiApplication.layoutDirection()

        def restore():
            # Qt unregisters the child translators on destruction. Its
            # process-wide formatting and layout defaults need explicit reset.
            QLocale.setDefault(previous_locale)
            QGuiApplication.setLayoutDirection(previous_direction)

        self.destroyed.connect(restore)
        QLocale.setDefault(locale)
        QGuiApplication.setLayoutDirection(locale.textDirection())

    @Property("QVariantList", constant=True)
    def languages(self):
        return self._options

    @Property(int, constant=True)
    def startupPreference(self):
        return self._startup_preference
