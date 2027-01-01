"""Qt settings facade shared by the GUI, runtime services and diagnostics."""

import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from PySide6.QtCore import Property, QObject, QSettings, QStandardPaths, QUrl, Signal, Slot
from PySide6.QtGui import QColor, QGuiApplication

from src.backend.android_storage import SHARED_DOWNLOADS, picker_folder
from src.backend.app_constants import (
    DEFAULT_CONTENT_LOCALE,
    IS_ANDROID,
    LOG_LEVELS,
    QUALITIES,
    __app_name__,
    __org_name__,
    _isolated_state,
    content_locale,
)
from src.backend.app_constants import IS_SOURCE_RUN as IS_SOURCE_RUN
from src.backend.app_constants import TEMP_DIRECTORY as TEMP_DIRECTORY
from src.backend.app_constants import TEMP_DIRECTORY_SEGMENTS as TEMP_DIRECTORY_SEGMENTS
from src.backend.app_constants import TEMP_DIRECTORY_STATES as TEMP_DIRECTORY_STATES
from src.backend.app_constants import __app_id__ as __app_id__
from src.backend.app_constants import __author__ as __author__
from src.backend.app_constants import __bundle_id__ as __bundle_id__
from src.backend.app_constants import __license__ as __license__
from src.backend.app_constants import __next_release__ as __next_release__
from src.backend.app_constants import __type__ as __type__
from src.backend.app_constants import __version__ as __version__
from src.backend.profile_migrations import initialize_profile
from src.backend.settings_properties import setting
from src.backend.settings_storage import SettingsStorage, coerce
from src.backend.ui_languages import LANGUAGE_INDEX, LANGUAGES
from src.shared.access import FREE_COLLECTION_PREVIEW, MAX_CONCURRENCY, download_parallelism
from src.shared.dns_providers import DEFAULT_DOH_ENDPOINT, DOH_PROVIDERS
from src.shared.error_reporting import ERROR_REPORT_CONSENT_VERSION, reporting_decided
from src.shared.media import FREE_MAXIMUM_QUALITY, quality_requires_premium
from src.shared.proxy_consent import proxy_scope

_HTTP_VERSIONS = {"", "v1", "v2", "v3"}
_STYLES = {"Basic", "Fusion", "Material", "Universal", "Windows"}
_DEFAULT_ACCENT = "#6366f1"
_PERFORMANCE_LIMITS = {
    "concurrency": MAX_CONCURRENCY,
    "network_delay": 120,
    "retries": 100,
    "timeout": 600,
    "processing_delay": 100,
    "speed_limit": 100,
}


def _accent(value: str) -> str:
    # Selection contrast requires an opaque background. Preserve custom RGB colors.
    color = QColor.fromString(value)
    return color.name() if color.isValid() and color.alphaF() == 1 else _DEFAULT_ACCENT


class SettingsManager(QObject, SettingsStorage):
    log_level_map = LOG_LEVELS
    mappings_quality = QUALITIES

    saveFailed = Signal(str)
    qualityChanged = Signal(int)
    anonymousModeChanged = Signal(bool)
    updateChecksChanged = Signal(bool)
    updatePromptsChanged = Signal(bool)
    updateChannelChanged = Signal(str)
    languageChanged = Signal(int)
    accessibilityChanged = Signal()
    networkChoiceChanged = Signal()
    fontSizeChanged = Signal(int)
    reloadClients = Signal(object)
    mediaRouteChanged = Signal()
    restartRequired = Signal()
    pocketbaseDataPathChanged = Signal(str)
    movePocketBaseData = Signal(str, str)

    coreStyleChanged = Signal(str)
    darkModeChanged = Signal(bool)
    lightThemeBrightnessChanged = Signal(int)
    accentColorChanged = Signal(str)
    activityGlowEnabledChanged = Signal(bool)
    systemNotificationsChanged = Signal(bool)

    networkLoggingChanged = Signal(bool)
    errorReportingDecisionChanged = Signal(bool)
    ukraineMessageSeenChanged = Signal()
    accountNoticeSeenChanged = Signal()
    licenseOfferSeenChanged = Signal()
    setupChanged = Signal()
    errorReportingTracebackChanged = Signal(bool)

    logLevelChanged = Signal(int)
    supressErrorsChanged = Signal(bool)
    pagesConcurrencyChanged = Signal(int)
    videosConcurrencyChanged = Signal(int)
    processingDelayChanged = Signal(int)
    timeoutChanged = Signal(int)
    retriesChanged = Signal(int)
    parallelDownloadsChanged = Signal(int)
    networkDelayChanged = Signal(int)
    downloadWorkersChanged = Signal(int)
    outputPathChanged = Signal(str)
    androidOutputFolderChanged = Signal(str)
    skipExistingFilesChanged = Signal(bool)
    writeMetadataChanged = Signal(bool)
    librarySettingsChanged = Signal()
    resultLimitChanged = Signal(int)
    strictEnforcementChanged = Signal(bool)
    modelVideosChanged = Signal(int)
    localeChanged = Signal(str)
    trackVideosChanged = Signal(bool)
    speedLimitChanged = Signal(float)
    responseCacheSizeChanged = Signal(int)
    responseCacheTTLChanged = Signal(int)
    segmentCacheSizeChanged = Signal(int)
    segmentCacheTTLChanged = Signal(int)
    requestInitialRetryDelayChanged = Signal(float)
    requestRetryMaxDelayChanged = Signal(float)
    requestRetryMultiplierChanged = Signal(float)
    requestRetryJitterChanged = Signal(float)
    trustEnvironmentChanged = Signal(bool)
    debugModeChanged = Signal(bool)
    httpVersionChanged = Signal(str)
    impersonationChanged = Signal(str)
    customJA3Changed = Signal(str)
    interfaceChanged = Signal(str)
    encryptedCHChanged = Signal(bool)
    requireEchChanged = Signal(bool)
    pqModeChanged = Signal(str)
    dnsOverHTTPSChanged = Signal(bool)
    dnsServerChanged = Signal(str)
    fallbackDNSChanged = Signal(str)
    proxyChanged = Signal(str)
    proxySSLVerificationChanged = Signal(bool)
    proxyCAChanged = Signal()
    requireProtectedConnectionChanged = Signal(bool)
    serviceTransportChanged = Signal(str)

    def __init__(self, settings: QSettings | None = None):
        super().__init__()
        from src.shared.route_guard import RouteGuard

        self.route_guard = RouteGuard()
        self._premium_quality_available = True
        self._premium_parallel_available = True
        self._custom_settings = settings
        self.refresh()

    def set_settings_storage(self, settings: QSettings) -> None:
        self._custom_settings = settings
        self.refresh()

    def refresh(self):
        if self._custom_settings is not None:
            self._settings = self._custom_settings
        else:
            self._settings = QSettings(__org_name__, __app_name__)
        self._load_profile()

    @Property("QStringList", constant=True)
    def selection_qualities(self):
        from src.shared.video_selection import QUALITIES as labels

        return list(labels)

    @Slot(result="QVariantMap")
    def video_selection(self):
        from src.shared.video_selection import restore_selection

        stored = self._settings.value("VideoSelection/v1", "{}")
        try:
            rows = json.loads(stored) if isinstance(stored, str) else stored
            return restore_selection(rows)
        except ValueError, TypeError, OverflowError, RecursionError:
            return {}

    @Slot("QVariantMap", result="QVariantMap")
    @Slot("QVariantMap", bool, result="QVariantMap")
    def edit_video_selection(self, rows, commit=True):
        from src.shared.video_selection import compile_selection

        result = compile_selection(rows)
        if commit and not result["errors"]:
            encoded = json.dumps(rows, ensure_ascii=False)
            if encoded != self._settings.value("VideoSelection/v1", "{}"):
                self._settings.setValue("VideoSelection/v1", encoded)
        return result

    def _save(self, values: dict, *, remove=()) -> bool:
        try:
            self._commit(values, remove=remove)
        except OSError:
            self.saveFailed.emit(self.tr("Could not save settings. Check folder permissions and try again."))
            return False
        return True

    @property
    def account_provider(self) -> str:
        return self.get_str("Accounts/selectedProvider")

    @account_provider.setter
    def account_provider(self, key: str) -> None:
        if key != self.account_provider:
            self._settings.setValue("Accounts/selectedProvider", key)

    def apply_premium_quality_default(self):
        """Select Best on Premium only when there is no saved preference."""
        if not self._settings.contains("Video/quality"):
            previous = self.quality
            if self._save({"Video/quality": 0}) and self.quality != previous:
                self.qualityChanged.emit(self.quality)

    def reset(self) -> bool:
        keep = {
            "Misc/error_reporting_decided",
            "Misc/error_reporting_consent_version",
            "Misc/network_logging",
            "Misc/error_reporting_full_traceback",
            "Video/android_output_folder",
        }
        pending = {"Privacy/network_choice_pending": True} if self.network_choice_pending else {}
        remove = [
            key
            for key in self._settings.allKeys()
            if not key.startswith("Onboarding/") and key not in keep and key not in pending
        ]
        return self._save(pending, remove=remove)

    def _load_profile(self):
        initialize_profile(self._settings)
        pending = "Privacy/network_choice_pending"
        self._network_choice_pending = self._settings.contains(pending) and self.get_bool(pending, True)
        if not self.get_bool("Privacy/proxy_ssl_verification", True) and (
            not self.proxy or self.get_str("Privacy/tls_consent") != proxy_scope(self.proxy)
        ):
            # Older versions had no informed consent. Keep the route, restore TLS.
            self._settings.setValue("Privacy/proxy_ssl_verification", True)
            self._settings.remove("Privacy/tls_consent")

    @Property(bool, notify=networkChoiceChanged)
    def network_choice_pending(self):
        return self._network_choice_pending

    @Slot(str, str, result=str)
    def choose_network_route(self, choice, proxy_url=""):
        """Unlock startup only after the user has saved a replacement route."""
        if not self.network_choice_pending:
            return ""
        if choice not in {"keep", "tor_all", "ech", "https"}:
            return self.tr("Select a connection to continue.")
        if choice == "https":
            from src.shared.proxy_probe import validate_proxy_url

            try:
                proxy_url = validate_proxy_url(proxy_url)
                if not proxy_url.lower().startswith("https://"):
                    raise ValueError
            except ValueError:
                return self.tr("Enter an HTTPS proxy address with a host and port.")
        if choice == "ech" and self.proxy:
            return self.tr("A saved proxy cannot be combined with required ECH.")
        if choice == "keep" and self.proxy and self.require_ech and self.service_transport != "tor_all":
            return self.tr("Required ECH conflicts with your saved proxy. Choose Tor or an HTTPS proxy.")

        changes = {}
        if choice == "tor_all":
            changes["Privacy/service_transport"] = "tor_all"
        elif choice in {"ech", "https"}:
            if self.service_transport == "tor_all":
                changes["Privacy/service_transport"] = "tor"
            changes["Privacy/require_ech"] = choice == "ech"
            if choice == "https":
                changes.update(self._proxy_values(proxy_url, True))

        if not self._save_route(changes, choice, unlock=True):
            return self.tr("Could not save your connection. Check that the settings folder is writable.")
        return ""

    @staticmethod
    def _absolute_path(path: str) -> Path:
        return Path(path).expanduser().resolve()

    @Slot(str, result=str)
    def resolved_path(self, path: str) -> str:
        try:
            return str(self._absolute_path(path))
        except ValueError, OSError, RuntimeError:
            return path

    @Slot(str, result=QUrl)
    def path_to_file_url(self, path: str) -> QUrl:
        """Convert a persisted local path into a URL accepted by Qt dialogs."""
        return QUrl.fromLocalFile(str(self._absolute_path(path)))

    @Slot(str, result=QUrl)
    def parent_directory_url(self, path: str) -> QUrl:
        """Return the containing folder URL for a persisted file path."""
        return QUrl.fromLocalFile(str(self._absolute_path(path).parent))

    @Slot(QUrl, result=str)
    def local_path_from_url(self, file_url: QUrl) -> str:
        """Convert a URL selected by a Qt dialog back into a local path."""
        local_path = file_url.toLocalFile()
        return str(Path(local_path)) if local_path else ""

    # Video and library
    @Property(int, constant=True)
    def free_collection_preview(self) -> int:
        return FREE_COLLECTION_PREVIEW

    @Property(int, constant=True)
    def free_maximum_quality(self) -> int:
        return FREE_MAXIMUM_QUALITY

    @Property("QVariantList", constant=True)
    def quality_options(self):
        return [
            {"quality": quality, "premium": quality_requires_premium(quality)}
            for quality in self.mappings_quality.values()
        ]

    def _get_quality(self) -> int:
        preferred = self.get_int("Video/quality", 5)
        if preferred not in QUALITIES:
            preferred = 5
        if not self._premium_quality_available and quality_requires_premium(
            self.mappings_quality.get(preferred, "best")
        ):
            return 6  # 720p
        return preferred

    def _set_quality(self, val: int) -> None:
        if val not in QUALITIES:
            return
        if self._settings.contains("Video/quality") and val == self.get_int("Video/quality", -1):
            return
        previous = self.quality
        self._settings.setValue("Video/quality", val)
        current = self.quality
        if current != previous:
            self.qualityChanged.emit(current)

    quality = Property(int, _get_quality, _set_quality, notify=qualityChanged)

    def set_premium_quality_available(self, available: bool) -> bool:
        """Apply the runtime quality limit and report whether the effective quality changed."""
        if available == self._premium_quality_available:
            return False
        previous = self.quality
        self._premium_quality_available = available
        current = self.quality
        if current == previous:
            return False
        self.qualityChanged.emit(current)
        return True

    model_videos = setting("Video/model_videos", 0, modelVideosChanged, choices=range(3))

    def _get_locale(self) -> str:
        return content_locale(self.get_str("Video/locale", DEFAULT_CONTENT_LOCALE))

    def _set_locale(self, val: str):
        val = content_locale(val)
        if val != self.locale:
            self._settings.setValue("Video/locale", val)
            self.localeChanged.emit(val)
            self.reloadClients.emit(val)

    locale = Property(str, _get_locale, _set_locale, notify=localeChanged)

    strict_enforcement = setting("Video/strict_enforcement", False, strictEnforcementChanged)
    result_limit = setting("Video/result_limit", 50, resultLimitChanged, bounds=(0, 5000))
    system_notifications = setting("UI/system_notifications", False, systemNotificationsChanged)

    def _get_output_path(self) -> str:
        if sys.platform == "ios":
            # An update can change the app container. Older profiles saved its absolute path.
            saved = self.get_str("Video/output_path")
            if not saved or ("/Containers/Data/Application/" in saved and saved.endswith("/Documents/Downloads")):
                return QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation) or "./"
            return saved
        default = (
            str(Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppDataLocation)) / "downloads")
            if IS_ANDROID
            else "./"
        )
        return self.get_str("Video/output_path", default)

    def _set_output_path(self, val):
        if val != self.output_path:
            self._settings.setValue("Video/output_path", val)
            self.outputPathChanged.emit(val)

    output_path = Property(str, _get_output_path, _set_output_path, notify=outputPathChanged)

    def _get_android_output_folder(self) -> str:
        value = self.get_str("Video/android_output_folder")
        return SHARED_DOWNLOADS if value == SHARED_DOWNLOADS else picker_folder(value)

    def _set_android_output_folder(self, value: str) -> None:
        if value and value != SHARED_DOWNLOADS:
            value = picker_folder(value)
            if not value:
                return
        if value != self.android_output_folder and self._save({"Video/android_output_folder": value}):
            self.androidOutputFolderChanged.emit(value)

    android_output_folder = Property(
        str, _get_android_output_folder, _set_android_output_folder, notify=androidOutputFolderChanged
    )

    write_metadata = setting("Video/write_metadata", True, writeMetadataChanged)

    @Property(bool, constant=True)
    def library_export_supported(self) -> bool:
        return not IS_ANDROID and sys.platform != "ios"

    def _get_metadata_export(self) -> str:
        value = self.get_str("Library/metadata_export", "off")
        return value if value in ("off", "jellyfin") else "off"

    def _set_metadata_export(self, value: str) -> None:
        if value not in ("off", "jellyfin"):
            raise ValueError("Invalid library export setting")
        if value != self.metadata_export:
            self._settings.setValue("Library/metadata_export", value)
            self.librarySettingsChanged.emit()

    metadata_export = Property(str, _get_metadata_export, _set_metadata_export, notify=librarySettingsChanged)

    def _get_metadata_layout(self) -> str:
        value = self.get_str("Library/metadata_layout", "alongside")
        return value if value in ("alongside", "scene-folder") else "alongside"

    def _set_metadata_layout(self, value: str) -> None:
        if value not in ("alongside", "scene-folder"):
            raise ValueError("Invalid library export setting")
        if value != self.metadata_layout:
            self._settings.setValue("Library/metadata_layout", value)
            self.librarySettingsChanged.emit()

    metadata_layout = Property(str, _get_metadata_layout, _set_metadata_layout, notify=librarySettingsChanged)

    metadata_genres = setting("Library/metadata_genres", False, librarySettingsChanged, shared=True)
    metadata_studio_fallback = setting("Library/metadata_studio_fallback", False, librarySettingsChanged, shared=True)
    jellyfin_url = setting("Library/jellyfin_url", "", librarySettingsChanged, shared=True)
    jellyfin_local_root = setting("Library/jellyfin_local_root", "", librarySettingsChanged, shared=True)
    jellyfin_server_root = setting("Library/jellyfin_server_root", "", librarySettingsChanged, shared=True)
    skip_existing_files = setting("Video/skip_existing_files", True, skipExistingFilesChanged)

    def _get_track_videos(self) -> bool:
        return not IS_ANDROID and self.get_bool("Video/track_videos", False)

    def _set_track_videos(self, val):
        if IS_ANDROID:
            return
        if val != self.track_videos:
            self._settings.setValue("Video/track_videos", val)
            self.trackVideosChanged.emit(val)
            self.restartRequired.emit()

    track_videos = Property(bool, _get_track_videos, _set_track_videos, notify=trackVideosChanged)

    def _get_pocketbase_data_path(self) -> str:
        default = (
            str(
                Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppDataLocation))
                / "pocketbase_data"
            )
            if IS_ANDROID
            else "./pocketbase_data"
        )
        return self.get_str("Video/pocketbase_data_path", default)

    def _set_pocketbase_data_path(self, val):
        if val != self.pocketbase_data_path:
            current_path = self.pocketbase_data_path
            self._settings.setValue("Video/pocketbase_data_path", val)
            self.pocketbaseDataPathChanged.emit(val)
            self.restartRequired.emit()
            self.movePocketBaseData.emit(current_path, val)

    pocketbase_data_path = Property(
        str, _get_pocketbase_data_path, _set_pocketbase_data_path, notify=pocketbaseDataPathChanged
    )

    @property
    def legacy_database_path(self) -> str:
        """Previous Peewee/SQLite path, retained only for the one-time import."""
        return self.get_str("Video/database_path", "./downloads.db")

    # Performance
    @Property("QVariantMap", constant=True)
    def performance_limits(self):
        return _PERFORMANCE_LIMITS.copy()

    def _get_parallel_downloads(self) -> int:
        return download_parallelism(self.get_int("Performance/semaphore", 1), self._premium_parallel_available)

    def _set_parallel_downloads(self, value: int) -> None:
        limit = download_parallelism(coerce(value, 1), self._premium_parallel_available)
        if self._premium_parallel_available and self.parallel_downloads != limit:
            self._settings.setValue("Performance/semaphore", limit)
            self.parallelDownloadsChanged.emit(limit)

    parallel_downloads = Property(
        int, _get_parallel_downloads, _set_parallel_downloads, notify=parallelDownloadsChanged
    )

    def set_premium_parallel_available(self, available: bool) -> None:
        """Limit concurrency during startup or loss of access without rewriting the profile."""
        previous = self.parallel_downloads
        self._premium_parallel_available = available
        if self.parallel_downloads != previous:
            self.parallelDownloadsChanged.emit(self.parallel_downloads)

    download_workers = setting(
        "Performance/download_workers", 3 if sys.platform == "ios" else 20, downloadWorkersChanged,
        bounds=(1, MAX_CONCURRENCY), reload_clients=True,
    )
    network_delay = setting(
        "Performance/network_delay", 0, networkDelayChanged, bounds=(0, _PERFORMANCE_LIMITS["network_delay"]), reload_clients=True
    )
    retries = setting(
        "Performance/retries", 4, retriesChanged, bounds=(0, _PERFORMANCE_LIMITS["retries"]), reload_clients=True
    )
    timeout = setting(
        "Performance/timeout", 10, timeoutChanged, bounds=(1, _PERFORMANCE_LIMITS["timeout"]), reload_clients=True
    )
    processing_delay = setting(
        "Performance/processing_delay", 0, processingDelayChanged, bounds=(0, _PERFORMANCE_LIMITS["processing_delay"])
    )
    speed_limit = setting(
        "Performance/speed_limit", 0.0, speedLimitChanged, bounds=(0, _PERFORMANCE_LIMITS["speed_limit"]), reload_clients=True
    )
    videos_concurrency = setting(
        "Performance/videos_concurrency", 10, videosConcurrencyChanged, bounds=(1, MAX_CONCURRENCY), reload_clients=True
    )
    pages_concurrency = setting(
        "Performance/pages_concurrency", 2, pagesConcurrencyChanged, bounds=(1, MAX_CONCURRENCY), reload_clients=True
    )
    response_cache_size = setting(
        "Performance/response_cache_size", 32, responseCacheSizeChanged, bounds=(0, 2000), reload_clients=True
    )
    response_cache_ttl = setting(
        "Performance/response_cache_ttl", 300, responseCacheTTLChanged, bounds=(0, 20000), reload_clients=True
    )
    segment_cache_size = setting(
        "Performance/segment_cache_size", 8, segmentCacheSizeChanged, bounds=(0, 2000), reload_clients=True
    )
    segment_cache_ttl = setting(
        "Performance/segment_cache_ttl", 300, segmentCacheTTLChanged, bounds=(0, 20000), reload_clients=True
    )
    request_initial_retry_delay = setting(
        "Performance/request_initial_retry_delay",
        0.5,
        requestInitialRetryDelayChanged,
        bounds=(0, 20000),
        reload_clients=True,
    )
    request_retry_max_delay = setting(
        "Performance/request_retry_max_delay", 30.0, requestRetryMaxDelayChanged, bounds=(0, 20000), reload_clients=True
    )
    request_retry_multiplier = setting(
        "Performance/request_retry_multiplier",
        2.0,
        requestRetryMultiplierChanged,
        bounds=(0, 20000),
        reload_clients=True,
    )
    request_retry_jitter = setting(
        "Performance/request_retry_jitter", 0.5, requestRetryJitterChanged, bounds=(0, 20000), reload_clients=True
    )

    # First-run setup, updates and reporting
    @Property(bool, constant=True)
    def smoke_test(self) -> bool:
        return "--smoke-test" in sys.argv

    def _get_license_accepted(self) -> bool:
        return bool(self.get_str("Onboarding/license_accepted_sha256"))

    license_accepted = Property(bool, _get_license_accepted, notify=setupChanged)

    @Property(bool, notify=setupChanged)
    def setup_completed(self) -> bool:
        return self.get_bool("Onboarding/setup_completed", False) and self._get_license_accepted()

    @Slot(str, result=bool)
    def accept_application_license(self, text: str) -> bool:
        if not text.strip() or self.smoke_test:
            return False
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        if self.get_str("Onboarding/license_accepted_sha256") == digest:
            return True
        if not self._save(
            {
                "Onboarding/license_accepted_sha256": digest,
                "Onboarding/license_accepted_text": text,
                "Onboarding/license_accepted_at": datetime.now(timezone.utc).isoformat(),
            }
        ):
            return False
        self.setupChanged.emit()
        return True

    @Slot(bool, result=bool)
    def finish_setup(self, require_output_folder: bool) -> bool:
        if (
            self.smoke_test
            or self.network_choice_pending
            or not self.license_accepted
            or not self.license_offer_seen
            or not self.error_reporting_decided
            or (require_output_folder and not self.ukraine_message_seen)
            or (require_output_folder and not self.android_output_folder)
        ):
            return False
        if self.setup_completed:
            return True
        changes: dict[str, bool | str] = {"Onboarding/setup_completed": True}
        if not IS_ANDROID and sys.platform != "ios" and not self._settings.contains("Video/output_path"):
            downloads = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation)
            if downloads:
                changes["Video/output_path"] = downloads
        if not self._save(changes):
            return False
        if "Video/output_path" in changes:
            self.outputPathChanged.emit(self.output_path)
        self.setupChanged.emit()
        return True

    @Property(bool, notify=accountNoticeSeenChanged)
    def account_notice_seen(self) -> bool:
        return self.get_bool("Accounts/notice_seen", False)

    @Slot(result=bool)
    def dismiss_account_notice(self) -> bool:
        if self.account_notice_seen:
            return True
        if not self._save({"Accounts/notice_seen": True}):
            return False
        self.accountNoticeSeenChanged.emit()
        return True

    @Property(bool, notify=licenseOfferSeenChanged)
    def license_offer_seen(self) -> bool:
        return self.get_bool("Onboarding/license_offer_seen", False)

    @Slot(result=bool)
    def mark_license_offer_seen(self) -> bool:
        if self.license_offer_seen:
            return True
        if not self._save({"Onboarding/license_offer_seen": True}):
            return False
        self.licenseOfferSeenChanged.emit()
        return True

    @Property(bool, notify=ukraineMessageSeenChanged)
    def ukraine_message_seen(self) -> bool:
        # Deliberately independent of the app version: updates must not replay it.
        return self.get_bool("Onboarding/ukraine_message_seen", False)

    @Slot(result=bool)
    def mark_ukraine_message_seen(self) -> bool:
        if self.ukraine_message_seen:
            return True
        if not self._save({"Onboarding/ukraine_message_seen": True}):
            return False
        self.ukraineMessageSeenChanged.emit()
        return True

    update_checks = setting("Misc/update_checks", True, updateChecksChanged)

    def _get_update_channel(self) -> str:
        from src.shared.version import BUILD_CHANNEL

        value = self.get_str("Misc/update_channel", BUILD_CHANNEL)
        return value if value in {"stable", "beta"} else "stable"

    def _set_update_channel(self, value):
        from src.shared.update_channels import validate_channel

        validate_channel(value)
        if value != self.update_channel and self._save({"Misc/update_channel": value}):
            self.updateChannelChanged.emit(value)

    update_channel = Property(str, _get_update_channel, _set_update_channel, notify=updateChannelChanged)

    update_prompts = setting("Misc/update_prompts", True, updatePromptsChanged)
    supress_errors = setting("Misc/supress_errors", False, supressErrorsChanged)

    def _get_enable_logging(self) -> bool:
        return self.error_reporting_decided and self.get_bool("Misc/network_logging", False)

    def _set_enable_logging(self, val):
        self.set_error_reporting_consent(bool(val))

    enable_logging = Property(bool, _get_enable_logging, _set_enable_logging, notify=networkLoggingChanged)

    @Property(bool, notify=errorReportingDecisionChanged)
    def error_reporting_decided(self) -> bool:
        return reporting_decided(
            decided=self.get_bool("Misc/error_reporting_decided", False),
            enabled=self.get_bool("Misc/network_logging", False),
            version=self.get_int("Misc/error_reporting_consent_version", 0),
        )

    @Slot(bool)
    def set_error_reporting_consent(self, enabled: bool) -> None:
        self.set_error_reporting_options(enabled, self.error_reporting_full_traceback)

    def _get_error_reporting_full_traceback(self) -> bool:
        return self.get_bool("Misc/error_reporting_full_traceback", False)

    def _set_error_reporting_full_traceback(self, enabled: bool) -> None:
        self.set_error_reporting_options(self.enable_logging, bool(enabled))

    error_reporting_full_traceback = Property(
        bool,
        _get_error_reporting_full_traceback,
        _set_error_reporting_full_traceback,
        notify=errorReportingTracebackChanged,
    )

    @Slot(bool, bool, result=bool)
    def set_error_reporting_options(self, enabled: bool, full_traceback: bool) -> bool:
        """Save the consent version and both user choices together."""
        old_decided = self.error_reporting_decided
        old_enabled = self.enable_logging
        old_traceback = self.error_reporting_full_traceback
        if old_decided and old_enabled == enabled and old_traceback == full_traceback:
            return True
        if not self._save(
            {
                "Misc/error_reporting_decided": True,
                "Misc/error_reporting_consent_version": ERROR_REPORT_CONSENT_VERSION,
                "Misc/network_logging": bool(enabled),
                "Misc/error_reporting_full_traceback": bool(full_traceback),
            }
        ):
            return False
        if not old_decided:
            self.errorReportingDecisionChanged.emit(True)
        if old_enabled != bool(enabled):
            self.networkLoggingChanged.emit(bool(enabled))
        if old_traceback != bool(full_traceback):
            self.errorReportingTracebackChanged.emit(bool(full_traceback))
        return True

    trust_environment = setting("Misc/trust_environment", False, trustEnvironmentChanged, reload_clients=True)
    debug_mode = setting("Misc/debug_mode", False, debugModeChanged)
    log_level = setting("Misc/log_level", 0, logLevelChanged, choices=LOG_LEVELS)

    def _get_http_version(self) -> str:
        version = self.get_str("Misc/http_version", "v2").lower()
        return version if version in _HTTP_VERSIONS else "v2"

    def _set_http_version(self, val):
        val = val.lower()
        if val in _HTTP_VERSIONS and val != self.http_version:
            self._settings.setValue("Misc/http_version", val)
            self.httpVersionChanged.emit(val)
            self.reloadClients.emit(val)

    http_version = Property(str, _get_http_version, _set_http_version, notify=httpVersionChanged)

    impersonation = setting("Misc/impersonation", "chrome", impersonationChanged, reload_clients=True)
    custom_ja3 = setting("Misc/custom_ja3", "", customJA3Changed, reload_clients=True)
    interface = setting("Misc/interface", "", interfaceChanged, reload_clients=True)

    # Privacy

    anonymous_mode = setting("Privacy/anonymous_mode", False, anonymousModeChanged)
    encrypted_ch = setting("Privacy/encrypted_ch", True, encryptedCHChanged, reload_clients=True, immediate=True)

    def _get_pq_mode(self) -> str:
        from src.shared.post_quantum import PQ_MODES

        mode = self.get_str("Privacy/pq_mode", "prefer")
        return mode if mode in PQ_MODES else "strict"

    def _set_pq_mode(self, mode):
        from src.shared.post_quantum import PQ_MODES

        if mode not in PQ_MODES:
            raise ValueError("Invalid post-quantum mode")
        if mode != self.pq_mode and self._save({"Privacy/pq_mode": mode}):
            self.pqModeChanged.emit(mode)
            self.reloadClients.emit(mode)

    pq_mode = Property(str, _get_pq_mode, _set_pq_mode, notify=pqModeChanged)

    @Property(bool, constant=True)
    def can_require_pq_dns(self):
        from src.shared.encrypted_dns import uses_cares
        from src.shared.post_quantum import native_doh_guard

        return uses_cares() or native_doh_guard()

    require_ech = setting("Privacy/require_ech", False, requireEchChanged, reload_clients=True, immediate=True)
    dns_over_https = setting("Privacy/dns_over_https", True, dnsOverHTTPSChanged, reload_clients=True, immediate=True)

    def _get_service_transport(self) -> str:
        value = self.get_str("Privacy/service_transport", "direct")
        return value if value in {"direct", "tor", "tor_all"} else "direct"

    def _set_service_transport(self, value):
        if value not in {"direct", "tor", "tor_all"}:
            raise ValueError("Tor routing must be direct, tor, or tor_all")
        if value != self.service_transport and self._save({"Privacy/service_transport": value}):
            self.serviceTransportChanged.emit(value)
            self.reloadClients.emit(value)

    service_transport = Property(str, _get_service_transport, _set_service_transport, notify=serviceTransportChanged)

    @Property("QVariantList", constant=True)
    def dns_providers(self):
        return [{"name": name, "url": url} for name, url in DOH_PROVIDERS.items()]

    dns_server = setting("Privacy/dns_server", DEFAULT_DOH_ENDPOINT, dnsServerChanged, reload_clients=True)
    fallback_dns = setting("Privacy/fallback_dns", "", fallbackDNSChanged, reload_clients=True)
    require_protected_connection = setting(
        "Privacy/require_protected_connection",
        False,
        requireProtectedConnectionChanged,
        reload_clients=True,
        immediate=True,
    )

    def _get_proxy(self) -> str:
        return self.get_str("Privacy/proxy", "")

    def _set_proxy(self, val):
        if val != self.proxy and not self.apply_proxy_settings(val, True):
            self.saveFailed.emit(self.tr("Could not save your connection. Check that the settings folder is writable."))

    proxy = Property(str, _get_proxy, _set_proxy, notify=proxyChanged)

    @Property(bool, notify=proxyChanged)
    def proxy_resolves_dns(self):
        from src.shared.network_policy import remote_dns

        return remote_dns(self.proxy)

    @Property(bool, notify=reloadClients)
    def protected_route_paused(self):
        """Report the same configuration block that applies before a request is sent."""
        from src.shared.network_policy import SNILeak, require_protected_route

        try:
            require_protected_route(self, self.proxy.strip() or None)
        except SNILeak:
            return True
        return False

    @Property(str, notify=proxyCAChanged)
    def proxy_ca_file(self):
        return self.get_str("Privacy/proxy_ca_file", "")

    @Property(bool, notify=proxySSLVerificationChanged)
    def proxy_ssl_verification(self) -> bool:
        # A concurrent settings edit must never transfer an exception to a
        # different proxy, even if the application has not restarted yet.
        return (
            self.get_bool("Privacy/proxy_ssl_verification", True)
            or not self.proxy
            or self.get_str("Privacy/tls_consent") != proxy_scope(self.proxy)
        )

    def _proxy_values(self, url: str, verify_ssl: bool, ca_file=None) -> dict:
        if ca_file is None:
            ca_file = self.proxy_ca_file if url == self.proxy else ""
        verify = bool(verify_ssl or not url)
        return {
            "Privacy/proxy": url,
            "Privacy/proxy_ca_file": ca_file,
            "Privacy/proxy_ssl_verification": verify,
            "Privacy/tls_consent": None if verify else proxy_scope(url),
        }

    def apply_proxy_settings(self, proxy_url: str, verify_ssl: bool, ca_file=None) -> bool:
        values = self._proxy_values(proxy_url, verify_ssl, ca_file)
        if (
            proxy_url == self.proxy
            and values["Privacy/proxy_ca_file"] == self.proxy_ca_file
            and values["Privacy/proxy_ssl_verification"] == self.proxy_ssl_verification
        ):
            return True
        return self._save_route(values, proxy_url)

    def _save_route(self, values: dict, reason: str, *, unlock: bool = False) -> bool:
        """Publish only a complete persisted route, even when several controls change."""
        transport, ech = self.service_transport, self.require_ech
        proxy, ca, verify = self.proxy, self.proxy_ca_file, self.proxy_ssl_verification
        try:
            self._commit(
                {k: v for k, v in values.items() if v is not None},
                remove=[k for k, v in values.items() if v is None],
                clear_after_sync="Privacy/network_choice_pending" if unlock else None,
            )
        except OSError:
            return False
        if unlock:
            self._network_choice_pending = False
        if transport != self.service_transport:
            self.serviceTransportChanged.emit(self.service_transport)
        if ech != self.require_ech:
            self.requireEchChanged.emit(self.require_ech)
        if proxy != self.proxy:
            self.proxyChanged.emit(self.proxy)
        if ca != self.proxy_ca_file:
            self.proxyCAChanged.emit()
        if verify != self.proxy_ssl_verification:
            self.proxySSLVerificationChanged.emit(self.proxy_ssl_verification)
        if unlock:
            self.networkChoiceChanged.emit()
        self.reloadClients.emit(reason)
        return True

    # UI settings
    @Property(str, constant=True)
    def translation_help_url(self):
        from src.backend.ui_languages import TRANSLATION_HELP_URL

        return TRANSLATION_HELP_URL

    def _get_language(self) -> int:
        code = self.get_str("UI/language_locale", "system")
        return LANGUAGE_INDEX.get(code, 0)

    def _set_language(self, val):
        if not 0 <= val < len(LANGUAGES):
            return
        if val != self.language:
            self._settings.setValue("UI/language_locale", LANGUAGES[val].code)
            self.languageChanged.emit(val)
            self.restartRequired.emit()

    language = Property(int, _get_language, _set_language, notify=languageChanged)

    car_controls = setting("UI/car_controls", False, accessibilityChanged, shared=True)
    reduced_motion = setting("UI/reduced_motion", False, accessibilityChanged, shared=True)
    high_contrast = setting("UI/high_contrast", False, accessibilityChanged, shared=True)

    def _get_font_size(self) -> int:
        return max(5, min(72, self.get_int("UI/font_size", 12)))

    def _set_font_size(self, val):
        val = max(5, min(72, coerce(val, 12)))
        if val != self.font_size:
            self._settings.setValue("UI/font_size", val)

            self.fontSizeChanged.emit(val)
            self._apply_global_font(val)

    font_size = Property(int, _get_font_size, _set_font_size, notify=fontSizeChanged)

    def _apply_global_font(self, size: int):
        app = QGuiApplication.instance()
        if isinstance(app, QGuiApplication):
            font = app.font()
            font.setPointSize(size)
            app.setFont(font)

    def _get_core_style(self) -> str:
        style = self.get_str("UI/core_style", "Material")
        return style if style in _STYLES else "Material"

    def _set_core_style(self, val: str):
        if val in _STYLES and val != self.core_style:
            self._settings.setValue("UI/core_style", val)
            self.coreStyleChanged.emit(val)
            self.restartRequired.emit()

    core_style = Property(str, _get_core_style, _set_core_style, notify=coreStyleChanged)

    dark_mode = setting("UI/dark_mode", True, darkModeChanged)
    light_theme_brightness = setting("UI/light_theme_brightness", 100, lightThemeBrightnessChanged, bounds=(75, 100))
    activity_glow_enabled = setting("UI/activity_glow_enabled", True, activityGlowEnabledChanged)

    def _get_accent_color(self) -> str:
        return _accent(self.get_str("UI/accent_color", _DEFAULT_ACCENT))

    def _set_accent_color(self, value: str) -> None:
        color = _accent(coerce(value, _DEFAULT_ACCENT))
        if color != self.accent_color:
            self._settings.setValue("UI/accent_color", color)
            self.accentColorChanged.emit(color)

    accent_color = Property(str, _get_accent_color, _set_accent_color, notify=accentColorChanged)


app_settings = SettingsManager(
    QSettings(str(Path(_isolated_state.name) / "settings.ini"), QSettings.IniFormat) if _isolated_state else None
)
