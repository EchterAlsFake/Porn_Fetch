"""GUI application identity, build flags, paths and preference mappings."""

import atexit
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtCore import QStandardPaths

from src.shared.download_options import RESOLUTIONS
from src.shared.version import __version__ as __version__

__license__ = "Porn Fetch Source-Available License 1.0"
__author__ = "Johannes Habel"
__next_release__ = "4.1"
__type__ = "release"
__bundle_id__ = "to.pornfetch.echteralsfake"
__app_id__ = "pornfetch"
__app_name__ = "Porn Fetch"
__org_name__ = "EchterAlsFake"


IS_SOURCE_RUN = True

IS_ANDROID = sys.platform == "android" or hasattr(sys, "getandroidapilevel")

# QSettings(organization, application) can access the user's native preferences
# on macOS even with a disposable HOME and XDG_CONFIG_HOME.
SMOKE_WORKSPACE = TemporaryDirectory(prefix="pornfetch-smoke-") if "--smoke-test" in sys.argv else None
_isolated_state = SMOKE_WORKSPACE
if _isolated_state is None and os.environ.get("PORN_FETCH_TEST_ENV") == "1":
    _isolated_state = TemporaryDirectory(prefix="pornfetch-test-")
if _isolated_state:
    # Direct GUI tests can boot without the packaging launcher's context manager.
    atexit.register(_isolated_state.cleanup)
    TEMP_DIRECTORY = Path(_isolated_state.name) / "cache"
    if SMOKE_WORKSPACE is None and os.environ.get("XDG_CACHE_HOME"):
        # Recovery diagnostics restart in a separate process with the same workspace.
        TEMP_DIRECTORY = Path(os.environ["XDG_CACHE_HOME"]).resolve() / "PornFetch-tests"
elif IS_ANDROID:
    TEMP_DIRECTORY = (
        Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppDataLocation)) / "download-state"
    )
else:
    TEMP_DIRECTORY = (
        Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.GenericCacheLocation)) / "PornFetch"
    )
TEMP_DIRECTORY_STATES = Path(TEMP_DIRECTORY).joinpath("states")
TEMP_DIRECTORY_SEGMENTS = Path(TEMP_DIRECTORY).joinpath("segments")


LOG_LEVELS = dict(enumerate(("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")))
QUALITIES = dict(enumerate(("best", "half", "worst", *RESOLUTIONS)))

DEFAULT_CONTENT_LOCALE = "en-US"
SUPPORTED_CONTENT_LOCALES: dict[str, str] = {
    "cs-CZ": "cs",
    "de-DE": "de",
    "en-US": "en",
    "es-ES": "es",
    "fil-PH": "fil",
    "fr-FR": "fr",
    "it-IT": "it",
    "nl-NL": "nl",
    "ja-JP": "ja",
    "pl-PL": "pl",
    "pt-PT": "pt",
    "ru-RU": "ru",
    "uk-UA": "uk",
    "zh-CN": "zh",
}


_LOCALE_LOOKUP = {
    alias.casefold(): canonical_locale
    for canonical_locale, language_code in SUPPORTED_CONTENT_LOCALES.items()
    for alias in (canonical_locale, language_code)
}


def content_locale(value: str) -> str:
    return _LOCALE_LOOKUP.get(value.strip().replace("_", "-").casefold(), DEFAULT_CONTENT_LOCALE)
