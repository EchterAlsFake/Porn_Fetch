"""
This file stores the main instance of Porn Fetch's configuration file,
so that only one instance is active, preventing memory errors and disk
overwriting when different classes hold their own instances and overwrite
each other.
"""
# config.py
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtCore import Property, QObject, QSettings, QStandardPaths, QUrl, Signal, Slot
from PySide6.QtGui import QGuiApplication

from src.shared.dns_providers import DEFAULT_DOH_ENDPOINT, DOH_PROVIDERS
from src.shared.error_reporting import ERROR_REPORT_CONSENT_VERSION
from src.shared.media import quality_requires_premium
from src.shared.proxy_consent import proxy_scope
from src.shared.version import __version__ as __version__

__license__ = "Porn Fetch Source-Available License 1.0"
__author__ = "Johannes Habel"
__next_release__ = "4.0"
__type__ = "release"
__bundle_id__ = "to.pornfetch.echteralsfake"
__app_id__ = "pornfetch"
__app_name__ = "Porn Fetch"
__org_name__ = "EchterAlsFake"


IS_SOURCE_RUN = True

IS_ANDROID = sys.platform == "android" or hasattr(sys, "getandroidapilevel")

_smoke_state = TemporaryDirectory(prefix="pornfetch-smoke-") if "--smoke-test" in sys.argv else None
TEMP_DIRECTORY = (Path(_smoke_state.name) / "cache" if _smoke_state else
                  Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppDataLocation)) / "download-state" if IS_ANDROID else
                  Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.GenericCacheLocation)) / "PornFetch")
TEMP_DIRECTORY_STATES = Path(TEMP_DIRECTORY).joinpath("states")
TEMP_DIRECTORY_SEGMENTS = Path(TEMP_DIRECTORY).joinpath("segments")


class SettingsManager(QObject):
    qualityChanged = Signal(int)
    anonymousModeChanged = Signal(bool)
    updateChecksChanged = Signal(bool)
    updatePromptsChanged = Signal(bool)
    updateChannelChanged = Signal(str)
    languageChanged = Signal(int)
    accessibilityChanged = Signal()
    networkChoiceChanged = Signal()
    fontSizeChanged = Signal(int)
    themeChanged = Signal(int)
    reloadClients = Signal(object)
    restartRequired = Signal()
    pocketbaseDataPathChanged = Signal(str)
    movePocketBaseData = Signal(str, str)

    # For Theming
    coreStyleChanged = Signal(str)
    darkModeChanged = Signal(bool)
    lightThemeBrightnessChanged = Signal(int)
    accentColorChanged = Signal(str)
    activityGlowEnabledChanged = Signal(bool)
    systemNotificationsChanged = Signal(bool)

    # Missing Signals
    networkLoggingChanged = Signal(bool)
    errorReportingDecisionChanged = Signal(bool)
    ukraineMessageSeenChanged = Signal()
    accountNoticeSeenChanged = Signal()
    licenseOfferSeenChanged = Signal()
    setupChanged = Signal()
    errorReportingTracebackChanged = Signal(bool)

    # These Signals are not needed yet, but who knows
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
    enableTorChanged = Signal(bool)
    enableTorServerRoutingChanged = Signal(bool)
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
        self._custom_settings = settings
        self._settings = settings if settings is not None else QSettings(__org_name__, __app_name__)
        if not self._settings.contains("Misc/update_channel"):
            from src.shared.version import BUILD_CHANNEL
            # Existing settings migrate to Stable; a fresh Beta install follows its build.
            fresh = not self._settings.allKeys()
            self._settings.setValue("Misc/update_channel", BUILD_CHANNEL if fresh else "stable")
            if fresh:
                # Preserve even implicit Mullvad/Quad9 defaults for returning users.
                self._set_default_dns()
            self._settings.sync()
        self._read_legacy_route()
        self._premium_quality_available = True
        self.log_level_map: dict[int, str] = {
            0: "DEBUG",
            1: "INFO",
            2: "WARNING",
            3: "ERROR",
            4: "CRITICAL"
        }
        self.mappings_quality: dict[int, str | int] = {
            0: "best",
            1: "half",
            2: "worst",
            3: 2160,
            4: 1440,
            5: 1080,
            6: 720,
            7: 540,
            8: 480,
            9: 360,
            10: 250,
            11: 240,
            12: 144
        }
        from src.backend.ui_languages import LANGUAGES
        self.mappings_ui_language = {index: code for index, (code, _, _) in enumerate(LANGUAGES)}

    def set_settings_storage(self, settings: QSettings) -> None:
        self._custom_settings = settings
        self._settings = settings
        self._read_legacy_route()

    def refresh(self):
        if self._custom_settings is not None:
            self._settings = self._custom_settings
        else:
            self._settings = QSettings(__org_name__, __app_name__)
        self._read_legacy_route()

    @Slot(result="QVariantMap")
    def video_selection(self):
        from src.shared.video_selection import BOUNDS, TEXT_FIELDS, from_filters
        stored = self._settings.value("VideoSelection/v1", "{}")
        rows = json.loads(stored) if isinstance(stored, str) else stored
        # Accept the backend wire shape as well as operator-aware editor rows.
        wire_keys = set(TEXT_FIELDS.values()).union(*BOUNDS.values())
        return from_filters(rows) if rows.keys() & wire_keys else rows

    @Slot("QVariantMap", result="QVariantMap")
    @Slot("QVariantMap", bool, result="QVariantMap")
    def edit_video_selection(self, rows, commit=True):
        from src.shared.video_selection import compile_selection
        result = compile_selection(rows)
        if commit and not result["errors"] and rows != self.video_selection():
            self._settings.setValue("VideoSelection/v1", json.dumps(rows, ensure_ascii=False))
        return result

    def sync(self):
        self._settings.sync()

    def apply_premium_quality_default(self):
        """Choose the highest offered quality once when Premium first unlocks."""
        key = "Onboarding/premium_quality_initialized"
        if self.get_bool(key):
            return
        self._settings.setValue(key, True)
        self.quality = 0  # Best available, including 4K when offered.
        self.sync()

    def _set_default_dns(self) -> None:
        self._settings.setValue("Privacy/dns_server", DEFAULT_DOH_ENDPOINT)
        self._settings.setValue("Privacy/fallback_dns", "")

    def reset(self):
        preserved = {key: self._settings.value(key) for key in self._settings.allKeys()
                     if key.startswith("Onboarding/") or key in {
                         "Misc/error_reporting_decided", "Misc/error_reporting_consent_version",
                         "Misc/network_logging", "Misc/error_reporting_full_traceback", "Video/android_output_folder"}}
        if self.network_choice_pending:
            preserved["Privacy/sni_obfuscation"] = True
        self._settings.clear()
        self._set_default_dns()
        for key, value in preserved.items():
            self._settings.setValue(key, value)
        self._settings.sync()

    def get_bool(self, key: str, default: bool = False) -> bool:
        val = self._settings.value(key, defaultValue=default)
        if isinstance(val, bool):
            return val
        if isinstance(val, str):
            return val.lower() == 'true'
        return bool(val)

    def get_int(self, key: str, default: int = 0) -> int:
        val = self._settings.value(key, defaultValue=default)
        if isinstance(val, (int, float, str)):
            try:
                return int(val)
            except (ValueError, TypeError):
                pass
        return default

    def get_float(self, key: str, default: float = 0.0) -> float:
        val = self._settings.value(key, defaultValue=default)
        if isinstance(val, (int, float, str)):
            try:
                return float(val)
            except (ValueError, TypeError):
                pass
        return default

    def get_str(self, key: str, default: str = "") -> str:
        val = self._settings.value(key, defaultValue=default)
        if val is None:
            return default
        return str(val)

    _legacy_route_keys = (
        "Privacy/sni_obfuscation", "Privacy/sni_obfuscation_lite",
        "Privacy/sni_obfuscation_strict", "Privacy/sni_obfuscation_strict_profile",
    )

    def _read_legacy_route(self):
        if not self.get_bool("Privacy/proxy_ssl_verification", True) and (
            not self.proxy or self.get_str("Privacy/tls_consent") != proxy_scope(self.proxy)
        ):
            # Older versions had no informed consent. Keep the route, restore TLS.
            self._settings.setValue("Privacy/proxy_ssl_verification", True)
            self._settings.remove("Privacy/tls_consent")
        # Only the main switch activated fragmentation. Older profiles often
        # retained a mode selection even when the feature had been turned off.
        switch = self._settings.value(self._legacy_route_keys[0], False)
        self._network_choice_pending = str(switch).strip().lower() in {"true", "1", "yes", "on"}
        if not self._network_choice_pending:
            for key in self._legacy_route_keys:
                if self._settings.contains(key):
                    self._settings.remove(key)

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
            from src.backend.proxy_tester import validate_proxy_url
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

        if choice == "tor_all":
            self.service_transport = "tor_all"
        elif choice in {"ech", "https"}:
            if self.service_transport == "tor_all":
                self.service_transport = "tor"
            self.require_ech = choice == "ech"
            if choice == "https":
                self.apply_proxy_settings(proxy_url, True)

        # The old switch stays set until the replacement is safely on disk.
        self.sync()
        if self._settings.status() == QSettings.Status.NoError:
            for key in self._legacy_route_keys:
                self._settings.remove(key)
            self.sync()
        if self._settings.status() != QSettings.Status.NoError:
            self._settings.setValue(self._legacy_route_keys[0], True)
            return self.tr("Could not save your connection. Check that the settings folder is writable.")
        self._network_choice_pending = False
        self.networkChoiceChanged.emit()
        self.reloadClients.emit(choice)
        return ""

    @staticmethod
    def _absolute_path(path: str) -> Path:
        return Path(path).expanduser().resolve()

    @Slot(str, result=str)
    def resolved_path(self, path: str) -> str:
        try:
            return str(self._absolute_path(path))
        except (ValueError, OSError, RuntimeError):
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


    # Video related
    @Property(int, notify=qualityChanged)
    def quality(self) -> int:
        preferred = self.get_int("Video/quality", 5)
        if not self._premium_quality_available and quality_requires_premium(self.mappings_quality.get(preferred, "best")):
            return 6  # 720p
        return preferred

    @quality.setter
    def quality(self, val: int) -> None:
        if val == self.get_int("Video/quality", 5):
            return
        previous = self.quality
        self._settings.setValue("Video/quality", val)
        current = self.quality
        if current != previous:
            self.qualityChanged.emit(current)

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

    @Property(int, notify=modelVideosChanged)
    def model_videos(self) -> int:
        return self.get_int("Video/model_videos", 0)

    @model_videos.setter
    def model_videos(self, val):
        if val != self.model_videos:
            self._settings.setValue("Video/model_videos", val)
            self.modelVideosChanged.emit(val)

    @Property(str, notify=localeChanged)
    def locale(self) -> str:
        return self.get_str("Video/locale", "en-US")

    @locale.setter
    def locale(self, val: str):
        if val != self.locale:
            self._settings.setValue("Video/locale", val)
            self.localeChanged.emit(val)
            self.reloadClients.emit(val)

    @Property(bool, notify=strictEnforcementChanged)
    def strict_enforcement(self) -> bool:
        return self.get_bool("Video/strict_enforcement", False)

    @strict_enforcement.setter
    def strict_enforcement(self, val: bool):
        if val != self.strict_enforcement: # type: ignore
            self._settings.setValue("Video/strict_enforcement", val)
            self.strictEnforcementChanged.emit(val)

    @Property(int, notify=resultLimitChanged)
    def result_limit(self) -> int:
        return self.get_int("Video/result_limit", 50)

    @result_limit.setter
    def result_limit(self, val):
        if val != self.result_limit:
            self._settings.setValue("Video/result_limit", val)
            self.resultLimitChanged.emit(val)

    @Property(bool, notify=systemNotificationsChanged)
    def system_notifications(self) -> bool:
        return self.get_bool("UI/system_notifications", False)

    @system_notifications.setter
    def system_notifications(self, enabled: bool):
        if bool(enabled) != self.system_notifications:
            self._settings.setValue("UI/system_notifications", bool(enabled))
            self.systemNotificationsChanged.emit(bool(enabled))

    @Property(str, notify=outputPathChanged)
    def output_path(self) -> str:
        default = str(Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppDataLocation)) / "downloads") \
            if IS_ANDROID else "./"
        return self.get_str("Video/output_path", default)

    @output_path.setter
    def output_path(self, val):
        if val != self.output_path:
            self._settings.setValue("Video/output_path", val)
            self.outputPathChanged.emit(val)

    @Property(str, notify=androidOutputFolderChanged)
    def android_output_folder(self) -> str:
        return self.get_str("Video/android_output_folder", "")

    @android_output_folder.setter
    def android_output_folder(self, folder: str) -> None:
        if folder != self.android_output_folder:
            self._settings.setValue("Video/android_output_folder", folder)
            self._settings.sync()
            self.androidOutputFolderChanged.emit(folder)

    @Property(bool, notify=writeMetadataChanged)
    def write_metadata(self) -> bool:
        return self.get_bool("Video/write_metadata", True)

    @write_metadata.setter
    def write_metadata(self, val):
        if val != self.write_metadata:
            self._settings.setValue("Video/write_metadata", val)
            self.writeMetadataChanged.emit(val)

    @Property(bool, constant=True)
    def library_export_supported(self) -> bool:
        return not IS_ANDROID and sys.platform != "ios"

    @Property(str, notify=librarySettingsChanged)
    def metadata_export(self) -> str:
        return self.get_str("Library/metadata_export", 'off')

    @metadata_export.setter
    def metadata_export(self, value: str) -> None:
        if value not in ('off', 'jellyfin'):
            raise ValueError("Invalid library export setting")
        if value != self.metadata_export:
            self._settings.setValue("Library/metadata_export", value)
            self.librarySettingsChanged.emit()

    @Property(str, notify=librarySettingsChanged)
    def metadata_layout(self) -> str:
        return self.get_str("Library/metadata_layout", 'alongside')

    @metadata_layout.setter
    def metadata_layout(self, value: str) -> None:
        if value not in ('alongside', 'scene-folder'):
            raise ValueError("Invalid library export setting")
        if value != self.metadata_layout:
            self._settings.setValue("Library/metadata_layout", value)
            self.librarySettingsChanged.emit()

    @Property(bool, notify=librarySettingsChanged)
    def metadata_genres(self) -> bool:
        return self.get_bool("Library/metadata_genres", False)

    @metadata_genres.setter
    def metadata_genres(self, value: bool) -> None:
        if value != self.metadata_genres:
            self._settings.setValue("Library/metadata_genres", value)
            self.librarySettingsChanged.emit()

    @Property(bool, notify=librarySettingsChanged)
    def metadata_studio_fallback(self) -> bool:
        return self.get_bool("Library/metadata_studio_fallback", False)

    @metadata_studio_fallback.setter
    def metadata_studio_fallback(self, value: bool) -> None:
        if value != self.metadata_studio_fallback:
            self._settings.setValue("Library/metadata_studio_fallback", value)
            self.librarySettingsChanged.emit()

    @Property(str, notify=librarySettingsChanged)
    def jellyfin_url(self) -> str:
        return self.get_str("Library/jellyfin_url", '')

    @jellyfin_url.setter
    def jellyfin_url(self, value: str) -> None:
        if value != self.jellyfin_url:
            self._settings.setValue("Library/jellyfin_url", value)
            self.librarySettingsChanged.emit()

    @Property(str, notify=librarySettingsChanged)
    def jellyfin_local_root(self) -> str:
        return self.get_str("Library/jellyfin_local_root", '')

    @jellyfin_local_root.setter
    def jellyfin_local_root(self, value: str) -> None:
        if value != self.jellyfin_local_root:
            self._settings.setValue("Library/jellyfin_local_root", value)
            self.librarySettingsChanged.emit()

    @Property(str, notify=librarySettingsChanged)
    def jellyfin_server_root(self) -> str:
        return self.get_str("Library/jellyfin_server_root", '')

    @jellyfin_server_root.setter
    def jellyfin_server_root(self, value: str) -> None:
        if value != self.jellyfin_server_root:
            self._settings.setValue("Library/jellyfin_server_root", value)
            self.librarySettingsChanged.emit()

    @Property(bool, notify=skipExistingFilesChanged)
    def skip_existing_files(self) -> bool:
        return self.get_bool("Video/skip_existing_files", True)

    @skip_existing_files.setter
    def skip_existing_files(self, val):
        if val != self.skip_existing_files:
            self._settings.setValue("Video/skip_existing_files", val)
            self.skipExistingFilesChanged.emit(val)

    @Property(bool, notify=trackVideosChanged)
    def track_videos(self) -> bool:
        return not IS_ANDROID and self.get_bool("Video/track_videos", False)

    @track_videos.setter
    def track_videos(self, val):
        if IS_ANDROID:
            return
        if val != self.track_videos:
            self._settings.setValue("Video/track_videos", val)
            self.trackVideosChanged.emit(val)
            self.restartRequired.emit()

    @Property(str, notify=pocketbaseDataPathChanged)
    def pocketbase_data_path(self) -> str:
        default = str(Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppDataLocation))
                      / "pocketbase_data") if IS_ANDROID else "./pocketbase_data"
        return self.get_str("Video/pocketbase_data_path", default)

    @pocketbase_data_path.setter
    def pocketbase_data_path(self, val):
        if val != self.pocketbase_data_path:
            current_path = self.pocketbase_data_path
            self._settings.setValue("Video/pocketbase_data_path", val)
            self.pocketbaseDataPathChanged.emit(val)
            self.restartRequired.emit()
            self.movePocketBaseData.emit(current_path, val)

    @property
    def legacy_database_path(self) -> str:
        """Previous Peewee/SQLite path, retained only for the one-time import."""
        return self.get_str("Video/database_path", "./downloads.db")

    # Performance related
    @Property(int, notify=downloadWorkersChanged)
    def download_workers(self) -> int:
        return self.get_int("Performance/download_workers", 20)

    @download_workers.setter
    def download_workers(self, val):
        if val != self.download_workers:
            self._settings.setValue("Performance/download_workers", val)
            self.downloadWorkersChanged.emit(val)
            self.reloadClients.emit(val)

    @Property(int, notify=networkDelayChanged)
    def network_delay(self) -> int:
        return self.get_int("Performance/network_delay", 0)

    @network_delay.setter
    def network_delay(self, val):
        if val != self.network_delay:
            self._settings.setValue("Performance/network_delay", val)
            self.networkDelayChanged.emit(val)
            self.reloadClients.emit(val)

    @Property(int, notify=parallelDownloadsChanged)
    def parallel_downloads(self) -> int:
        return self.get_int("Performance/semaphore", 1)

    @parallel_downloads.setter
    def parallel_downloads(self, val):
        if val != self.parallel_downloads:
            self._settings.setValue("Performance/semaphore", val)
            self.parallelDownloadsChanged.emit(val)

    @Property(int, notify=retriesChanged)
    def retries(self) -> int:
        return self.get_int("Performance/retries", 4)

    @retries.setter
    def retries(self, val):
        if val != self.retries:
            self._settings.setValue("Performance/retries", val)
            self.retriesChanged.emit(val)
            self.reloadClients.emit(val)

    @Property(int, notify=timeoutChanged)
    def timeout(self) -> int:
        return self.get_int("Performance/timeout", 10)

    @timeout.setter
    def timeout(self, val):
        if val != self.timeout:
            self._settings.setValue("Performance/timeout", val)
            self.timeoutChanged.emit(val)
            self.reloadClients.emit(val)

    @Property(int, notify=processingDelayChanged)
    def processing_delay(self) -> int:
        return self.get_int("Performance/processing_delay", 0)

    @processing_delay.setter
    def processing_delay(self, val):
        if val != self.processing_delay:
            self._settings.setValue("Performance/processing_delay", val)
            self.processingDelayChanged.emit(val)
            self.reloadClients.emit(val)

    @Property(float, notify=speedLimitChanged)
    def speed_limit(self) -> float:
        return self.get_float("Performance/speed_limit", 0.0)

    @speed_limit.setter
    def speed_limit(self, val):
        if val != self.speed_limit:
            self._settings.setValue("Performance/speed_limit", val)
            self.speedLimitChanged.emit(val)
            self.reloadClients.emit(val)

    @Property(int, notify=videosConcurrencyChanged)
    def videos_concurrency(self) -> int:
        return self.get_int("Performance/videos_concurrency", 10)

    @videos_concurrency.setter
    def videos_concurrency(self, val):
        if val != self.videos_concurrency:
            self._settings.setValue("Performance/videos_concurrency", val)
            self.videosConcurrencyChanged.emit(val)
            self.reloadClients.emit(val)

    @Property(int, notify=pagesConcurrencyChanged)
    def pages_concurrency(self) -> int:
        return self.get_int("Performance/pages_concurrency", 2)

    @pages_concurrency.setter
    def pages_concurrency(self, val):
        if val != self.pages_concurrency:
            self._settings.setValue("Performance/pages_concurrency", val)
            self.pagesConcurrencyChanged.emit(val)
            self.reloadClients.emit(val)

    @Property(int, notify=responseCacheSizeChanged)
    def response_cache_size(self) -> int:
        return self.get_int("Performance/response_cache_size", 32)

    @response_cache_size.setter
    def response_cache_size(self, val):
        if val != self.response_cache_size:
            self._settings.setValue("Performance/response_cache_size", val)
            self.responseCacheSizeChanged.emit(val)
            self.reloadClients.emit(val)

    @Property(int, notify=responseCacheTTLChanged)
    def response_cache_ttl(self) -> int:
        return self.get_int("Performance/response_cache_ttl", 300)

    @response_cache_ttl.setter
    def response_cache_ttl(self, val):
        if val != self.response_cache_ttl:
            self._settings.setValue("Performance/response_cache_ttl", val)
            self.responseCacheTTLChanged.emit(val)
            self.reloadClients.emit(val)

    @Property(int, notify=segmentCacheSizeChanged)
    def segment_cache_size(self) -> int:
        return self.get_int("Performance/segment_cache_size", 8)

    @segment_cache_size.setter
    def segment_cache_size(self, val):
        if val != self.segment_cache_size:
            self._settings.setValue("Performance/segment_cache_size", val)
            self.segmentCacheSizeChanged.emit(val)
            self.reloadClients.emit(val)

    @Property(int, notify=segmentCacheTTLChanged)
    def segment_cache_ttl(self) -> int:
        return self.get_int("Performance/segment_cache_ttl", 300)

    @segment_cache_ttl.setter
    def segment_cache_ttl(self, val):
        if val != self.segment_cache_ttl:
            self._settings.setValue("Performance/segment_cache_ttl", val)
            self.segmentCacheTTLChanged.emit(val)
            self.reloadClients.emit(val)

    @Property(float, notify=requestInitialRetryDelayChanged)
    def request_initial_retry_delay(self) -> float:
        return self.get_float("Performance/request_initial_retry_delay", 0.5)

    @request_initial_retry_delay.setter
    def request_initial_retry_delay(self, val):
        if val != self.request_initial_retry_delay:
            self._settings.setValue("Performance/request_initial_retry_delay", val)
            self.requestInitialRetryDelayChanged.emit(val)
            self.reloadClients.emit(val)

    @Property(float, notify=requestRetryMaxDelayChanged)
    def request_retry_max_delay(self) -> float:
        return self.get_float("Performance/request_retry_max_delay", 30)

    @request_retry_max_delay.setter
    def request_retry_max_delay(self, val):
        if val != self.request_retry_max_delay:
            self._settings.setValue("Performance/request_retry_max_delay", val)
            self.requestRetryMaxDelayChanged.emit(val)
            self.reloadClients.emit(val)

    @Property(float, notify=requestRetryMultiplierChanged)
    def request_retry_multiplier(self) -> float:
        return self.get_float("Performance/request_retry_multiplier", 2)

    @request_retry_multiplier.setter
    def request_retry_multiplier(self, val):
        if val != self.request_retry_multiplier:
            self._settings.setValue("Performance/request_retry_multiplier", val)
            self.requestRetryMultiplierChanged.emit(val)
            self.reloadClients.emit(val)

    @Property(float, notify=requestRetryJitterChanged)
    def request_retry_jitter(self) -> float:
        return self.get_float("Performance/request_retry_jitter", 0.5)

    @request_retry_jitter.setter
    def request_retry_jitter(self, val):
        if val != self.request_retry_jitter:
            self._settings.setValue("Performance/request_retry_jitter", val)
            self.requestRetryJitterChanged.emit(val)
            self.reloadClients.emit(val)

    # System / Misc related
    @Property(bool, constant=True)
    def smoke_test(self) -> bool:
        return "--smoke-test" in sys.argv

    @Property(bool, notify=setupChanged)
    def license_accepted(self) -> bool:
        return bool(self.get_str("Onboarding/license_accepted_sha256"))

    @Property(bool, notify=setupChanged)
    def setup_completed(self) -> bool:
        return self.get_bool("Onboarding/setup_completed", False) and self.license_accepted

    @Slot(str)
    def accept_application_license(self, text: str) -> None:
        if not text.strip() or self.smoke_test:
            return
        self._settings.setValue("Onboarding/license_accepted_sha256", hashlib.sha256(text.encode("utf-8")).hexdigest())
        self._settings.setValue("Onboarding/license_accepted_text", text)
        self._settings.setValue("Onboarding/license_accepted_at", datetime.now(timezone.utc).isoformat())
        self._settings.sync()
        self.setupChanged.emit()

    @Slot(bool, result=bool)
    def finish_setup(self, require_output_folder: bool) -> bool:
        if (self.smoke_test or not self.license_accepted or not self.license_offer_seen
                or not self.error_reporting_decided
                or (require_output_folder and not self.ukraine_message_seen)
                or (require_output_folder and not self.android_output_folder)):
            return False
        if not IS_ANDROID and not self._settings.contains("Video/output_path"):
            downloads = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation)
            if downloads:
                self.output_path = downloads
        self._settings.setValue("Onboarding/setup_completed", True)
        self._settings.sync()
        self.setupChanged.emit()
        return True

    @Property(bool, notify=accountNoticeSeenChanged)
    def account_notice_seen(self) -> bool:
        return self.get_bool("Accounts/notice_seen", False)

    @Slot()
    def dismiss_account_notice(self) -> None:
        if not self.account_notice_seen:
            self._settings.setValue("Accounts/notice_seen", True)
            self._settings.sync()
            self.accountNoticeSeenChanged.emit()

    @Property(bool, notify=licenseOfferSeenChanged)
    def license_offer_seen(self) -> bool:
        return self.get_bool("Onboarding/license_offer_seen", False)

    @Slot()
    def mark_license_offer_seen(self) -> None:
        if not self.license_offer_seen:
            self._settings.setValue("Onboarding/license_offer_seen", True)
            self._settings.sync()
            self.licenseOfferSeenChanged.emit()

    @Property(bool, notify=ukraineMessageSeenChanged)
    def ukraine_message_seen(self) -> bool:
        # Deliberately independent of the app version: updates must not replay it.
        return self.get_bool("Onboarding/ukraine_message_seen", False)

    @Slot()
    def mark_ukraine_message_seen(self) -> None:
        if not self.ukraine_message_seen:
            self._settings.setValue("Onboarding/ukraine_message_seen", True)
            self._settings.sync()
            self.ukraineMessageSeenChanged.emit()

    @Property(bool, notify=updateChecksChanged)
    def update_checks(self) -> bool:
        return self.get_bool("Misc/update_checks", True)

    @Property(str, notify=updateChannelChanged)
    def update_channel(self) -> str:
        value = self.get_str("Misc/update_channel", "stable")
        return value if value in {"stable", "beta"} else "stable"

    @update_channel.setter
    def update_channel(self, value):
        from src.shared.update_channels import validate_channel
        validate_channel(value)
        if value != self.update_channel:
            self._settings.setValue("Misc/update_channel", value)
            self._settings.sync()
            self.updateChannelChanged.emit(value)

    @update_checks.setter
    def update_checks(self, val):
        if val != self.update_checks:
            self._settings.setValue("Misc/update_checks", val)
            self.updateChecksChanged.emit(val)

    @Property(bool, notify=updatePromptsChanged)
    def update_prompts(self) -> bool:
        return self.get_bool("Misc/update_prompts", True)

    @update_prompts.setter
    def update_prompts(self, val):
        if val != self.update_prompts:
            self._settings.setValue("Misc/update_prompts", val)
            self._settings.sync()
            self.updatePromptsChanged.emit(val)

    @Property(bool, notify=supressErrorsChanged)
    def supress_errors(self) -> bool:
        return self.get_bool("Misc/supress_errors", False)

    @supress_errors.setter
    def supress_errors(self, val):
        if val != self.supress_errors:
            self._settings.setValue("Misc/supress_errors", val)
            self.supressErrorsChanged.emit(val)

    @Property(bool, notify=networkLoggingChanged)
    def enable_logging(self) -> bool:
        return self.error_reporting_decided and self.get_bool("Misc/network_logging", False)

    @enable_logging.setter
    def enable_logging(self, val):
        self.set_error_reporting_consent(bool(val))

    @Property(bool, notify=errorReportingDecisionChanged)
    def error_reporting_decided(self) -> bool:
        if not self.get_bool("Misc/error_reporting_decided", False):
            return False
        return (
            not self.get_bool("Misc/network_logging", False)
            or self.get_int("Misc/error_reporting_consent_version", 0) == ERROR_REPORT_CONSENT_VERSION
        )

    @Slot(bool)
    def set_error_reporting_consent(self, enabled: bool) -> None:
        self.set_error_reporting_options(enabled, self.error_reporting_full_traceback)

    @Property(bool, notify=errorReportingTracebackChanged)
    def error_reporting_full_traceback(self) -> bool:
        # Preserve the detailed scope of an existing, explicitly consented opt-in.
        previous_detailed = self.error_reporting_decided and self.get_bool("Misc/network_logging", False)
        return self.get_bool("Misc/error_reporting_full_traceback", previous_detailed)

    @error_reporting_full_traceback.setter
    def error_reporting_full_traceback(self, enabled: bool) -> None:
        self.set_error_reporting_options(self.enable_logging, bool(enabled))

    @Slot(bool, bool)
    def set_error_reporting_options(self, enabled: bool, full_traceback: bool) -> None:
        """Persist an explicit first-run choice and the resulting setting atomically."""
        old_decided = self.error_reporting_decided
        old_enabled = self.enable_logging
        old_traceback = self.error_reporting_full_traceback
        self._settings.setValue("Misc/error_reporting_decided", True)
        self._settings.setValue("Misc/error_reporting_consent_version", ERROR_REPORT_CONSENT_VERSION)
        self._settings.setValue("Misc/network_logging", bool(enabled))
        self._settings.setValue("Misc/error_reporting_full_traceback", bool(full_traceback))
        self._settings.sync()
        if not old_decided:
            self.errorReportingDecisionChanged.emit(True)
        if old_enabled != bool(enabled):
            self.networkLoggingChanged.emit(bool(enabled))
        if old_traceback != bool(full_traceback):
            self.errorReportingTracebackChanged.emit(bool(full_traceback))

    @Property(bool, notify=trustEnvironmentChanged)
    def trust_environment(self) -> bool:
        return self.get_bool("Misc/trust_environment", False)

    @trust_environment.setter
    def trust_environment(self, val):
        if val != self.trust_environment:
            self._settings.setValue("Misc/trust_environment", val)
            self.trustEnvironmentChanged.emit(val)
            self.reloadClients.emit(val)

    @Property(bool, notify=debugModeChanged)
    def debug_mode(self) -> bool:
        return self.get_bool("Misc/debug_mode", False)

    @debug_mode.setter
    def debug_mode(self, val):
        if val != self.debug_mode:
            self._settings.setValue("Misc/debug_mode", val)
            self.debugModeChanged.emit(val)
            self.reloadClients.emit(val)

    @Property(int, notify=logLevelChanged) # Can't be changed dynamically
    def log_level(self) -> int:
        return self.get_int("Misc/log_level", 0)

    @log_level.setter
    def log_level(self, val):
        if val != self.log_level:
            self._settings.setValue("Misc/log_level", val)
            self.logLevelChanged.emit(val)
            self.reloadClients.emit(val)

    @Property(str, notify=httpVersionChanged)
    def http_version(self) -> str:
        return self.get_str("Misc/http_version", "v2")

    @http_version.setter
    def http_version(self, val):
        if val != self.http_version:
            self._settings.setValue("Misc/http_version", val)
            self.httpVersionChanged.emit(val)
            self.reloadClients.emit(val)

    @Property(str, notify=impersonationChanged)
    def impersonation(self) -> str:
        return self.get_str("Misc/impersonation", "chrome")

    @impersonation.setter
    def impersonation(self, val):
        if val != self.impersonation:
            self._settings.setValue("Misc/impersonation", val)
            self.impersonationChanged.emit(val)
            self.reloadClients.emit(val)

    @Property(str, notify=customJA3Changed)
    def custom_ja3(self) -> str:
        return self.get_str("Misc/custom_ja3", "")

    @custom_ja3.setter
    def custom_ja3(self, val):
        if val != self.custom_ja3:
            self._settings.setValue("Misc/custom_ja3", val)
            self.customJA3Changed.emit(val)
            self.reloadClients.emit(val)

    @Property(str, notify=interfaceChanged)
    def interface(self) -> str:
        return self.get_str("Misc/interface", "")

    @interface.setter
    def interface(self, val):
        if val != self.interface:
            self._settings.setValue("Misc/interface", val)
            self.interfaceChanged.emit(val)
            self.reloadClients.emit(val)

    # Privacy Settings

    @Property(bool, notify=anonymousModeChanged)
    def anonymous_mode(self) -> bool:
        return self.get_bool("Privacy/anonymous_mode", False)

    @anonymous_mode.setter
    def anonymous_mode(self, val):
        if val != self.anonymous_mode:
            self._settings.setValue("Privacy/anonymous_mode", val)
            self.anonymousModeChanged.emit(val)

    @Property(bool, notify=encryptedCHChanged)
    def encrypted_ch(self) -> bool:
        return self.get_bool("Privacy/encrypted_ch", True)

    @encrypted_ch.setter
    def encrypted_ch(self, val):
        if val != self.encrypted_ch:
            self._settings.setValue("Privacy/encrypted_ch", val)
            self.encryptedCHChanged.emit(val)
            self.reloadClients.emit(val)

    @Property(str, notify=pqModeChanged)
    def pq_mode(self) -> str:
        from src.shared.post_quantum import PQ_MODES
        mode = self.get_str("Privacy/pq_mode", "prefer")
        return mode if mode in PQ_MODES else "strict"

    @pq_mode.setter
    def pq_mode(self, mode):
        from src.shared.post_quantum import PQ_MODES
        if mode not in PQ_MODES:
            raise ValueError("Invalid post-quantum mode")
        if mode != self.pq_mode:
            self._settings.setValue("Privacy/pq_mode", mode)
            self._settings.sync()
            self.pqModeChanged.emit(mode)
            self.reloadClients.emit(mode)

    @Property(bool, constant=True)
    def can_require_pq_dns(self):
        from src.shared.encrypted_dns import uses_cares
        from src.shared.post_quantum import native_doh_guard
        return uses_cares() or native_doh_guard()

    @Property(bool, notify=requireEchChanged)
    def require_ech(self) -> bool:
        return self.get_bool("Privacy/require_ech", False)

    @require_ech.setter
    def require_ech(self, val):
        if val != self.require_ech:
            self._settings.setValue("Privacy/require_ech", val)
            self.requireEchChanged.emit(val)
            self.reloadClients.emit(val)

    @Property(bool, notify=dnsOverHTTPSChanged)
    def dns_over_https(self) -> bool:
        return self.get_bool("Privacy/dns_over_https", True)

    @dns_over_https.setter
    def dns_over_https(self, val):
        if val != self.dns_over_https:
            self._settings.setValue("Privacy/dns_over_https", val)
            self.dnsOverHTTPSChanged.emit(val)
            self.reloadClients.emit(val)

    @Property(bool, notify=enableTorChanged)
    def enable_tor(self) -> bool:
        return self.get_bool("Privacy/enable_tor", False)

    @Property(str, notify=serviceTransportChanged)
    def service_transport(self):
        value = self._settings.value("Privacy/service_transport", "")
        if value not in {"direct", "tor", "tor_all"}:
            value = "tor" if self.enable_tor and self.enable_tor_server_routing else "direct"
            self._settings.setValue("Privacy/service_transport", value)
        return value

    @service_transport.setter
    def service_transport(self, value):
        if value not in {"direct", "tor", "tor_all"}:
            raise ValueError("Tor routing must be direct, tor, or tor_all")
        if value != self.service_transport:
            self._settings.setValue("Privacy/service_transport", value)
            self._settings.sync()
            self.serviceTransportChanged.emit(value)
            self.reloadClients.emit(value)
            if value == "direct":
                import asyncio

                from src.shared.tor_runtime import runtime
                try:
                    asyncio.get_running_loop().run_in_executor(None, runtime.stop)
                except RuntimeError:
                    runtime.stop()

    @enable_tor.setter
    def enable_tor(self, val):
        if val != self.enable_tor:
            self._settings.setValue("Privacy/enable_tor", val)
            self.enableTorChanged.emit(val)
            self.restartRequired.emit()

    @Property(bool, notify=enableTorServerRoutingChanged)
    def enable_tor_server_routing(self):
        return self.get_bool("Privacy/enable_tor_server_routing", True)

    @enable_tor_server_routing.setter
    def enable_tor_server_routing(self, val):
        if val != self.enable_tor_server_routing:
            self._settings.setValue("Privacy/enable_tor_server_routing", val)
            self.enableTorServerRoutingChanged.emit(val)
            self.restartRequired.emit()

    @Property("QVariantList", constant=True)
    def dns_providers(self):
        return [{"name": name, "url": url} for name, url in DOH_PROVIDERS.items()]

    @Property(str, notify=dnsServerChanged)
    def dns_server(self) -> str:
        return self.get_str("Privacy/dns_server", DOH_PROVIDERS["Mullvad"])

    @dns_server.setter
    def dns_server(self, val):
        if val != self.dns_server:
            self._settings.setValue("Privacy/dns_server", val)
            self.dnsServerChanged.emit(val)
            self.reloadClients.emit(val)

    @Property(str, notify=fallbackDNSChanged)
    def fallback_dns(self) -> str:
        return self.get_str("Privacy/fallback_dns", DOH_PROVIDERS["Quad9"])

    @fallback_dns.setter
    def fallback_dns(self, val):
        if val != self.fallback_dns:
            self._settings.setValue("Privacy/fallback_dns", val)
            self.fallbackDNSChanged.emit(val)
            self.reloadClients.emit(val)

    @Property(bool, notify=requireProtectedConnectionChanged)
    def require_protected_connection(self):
        return self.get_bool("Privacy/require_protected_connection", False)

    @require_protected_connection.setter
    def require_protected_connection(self, value):
        if value != self.require_protected_connection:
            self._settings.setValue("Privacy/require_protected_connection", value)
            self._settings.sync()
            self.requireProtectedConnectionChanged.emit(value)
            self.reloadClients.emit(value)

    @Property(str, notify=proxyChanged)
    def proxy(self) -> str:
        return self.get_str("Privacy/proxy", "")

    @proxy.setter
    def proxy(self, val):
        if val != self.proxy:
            self.apply_proxy_settings(val, True)

    @Property(str, notify=proxyCAChanged)
    def proxy_ca_file(self):
        return self.get_str("Privacy/proxy_ca_file", "")

    @Property(bool, notify=proxySSLVerificationChanged)
    def proxy_ssl_verification(self) -> bool:
        # A concurrent settings edit must never transfer an exception to a
        # different proxy, even if the application has not restarted yet.
        return (self.get_bool("Privacy/proxy_ssl_verification", True) or not self.proxy
                or self.get_str("Privacy/tls_consent") != proxy_scope(self.proxy))

    def apply_proxy_settings(self, proxy_url: str, verify_ssl: bool, ca_file=None) -> None:
        """Atomically persist proxy settings and rebuild clients exactly once."""

        verify_ssl = bool(verify_ssl or not proxy_url)
        proxy_changed = proxy_url != self.proxy
        verification_changed = verify_ssl != self.proxy_ssl_verification
        if ca_file is None:
            ca_file = "" if proxy_changed else self.proxy_ca_file
        ca_changed = ca_file != self.proxy_ca_file
        if not (proxy_changed or verification_changed or ca_changed):
            return
        self._settings.setValue("Privacy/proxy", proxy_url)
        self._settings.setValue("Privacy/proxy_ca_file", ca_file)
        self._settings.setValue("Privacy/proxy_ssl_verification", verify_ssl)
        if verify_ssl:
            self._settings.remove("Privacy/tls_consent")
        else:
            self._settings.setValue("Privacy/tls_consent", proxy_scope(proxy_url))
        self._settings.sync()
        if proxy_changed:
            self.proxyChanged.emit(proxy_url)
        if ca_changed:
            self.proxyCAChanged.emit()
        if verification_changed:
            self.proxySSLVerificationChanged.emit(verify_ssl)
        self.reloadClients.emit(proxy_url)

    # UI Settings

    @Property("QVariantList", constant=True)
    def ui_languages(self):
        from src.backend.ui_languages import LANGUAGES
        return [label for _, label, _ in LANGUAGES]

    @Property(str, constant=True)
    def translation_help_url(self):
        from src.backend.ui_languages import TRANSLATION_HELP_URL
        return TRANSLATION_HELP_URL

    @Property(int, notify=languageChanged)
    def language(self) -> int:
        from src.backend.ui_languages import LANGUAGES
        code = self._settings.value("UI/language_locale", None)
        if code is not None:
            return next((i for i, item in enumerate(LANGUAGES) if item[0] == code), 0)
        if not self._settings.contains("UI/language"):
            return 0
        index = self.get_int("UI/language", 0)
        index = index if 0 <= index < len(LANGUAGES) else 0
        self._settings.setValue("UI/language_locale", LANGUAGES[index][0])
        return index

    @language.setter
    def language(self, val):
        from src.backend.ui_languages import LANGUAGES
        if not 0 <= val < len(LANGUAGES):
            return
        if val != self.language:
            self._settings.setValue("UI/language_locale", LANGUAGES[val][0])
            self._settings.setValue("UI/language", val)
            self.languageChanged.emit(val)
            self.restartRequired.emit()

    @Property(bool, notify=accessibilityChanged)
    def car_controls(self):
        return self._settings.value("UI/car_controls", False, type=bool)

    @car_controls.setter
    def car_controls(self, enabled):
        self._settings.setValue("UI/car_controls", bool(enabled))
        self.accessibilityChanged.emit()

    @Property(bool, notify=accessibilityChanged)
    def reduced_motion(self):
        return self._settings.value("UI/reduced_motion", False, type=bool)

    @reduced_motion.setter
    def reduced_motion(self, value):
        self._settings.setValue("UI/reduced_motion", bool(value))
        self.accessibilityChanged.emit()

    @Property(bool, notify=accessibilityChanged)
    def high_contrast(self):
        return self._settings.value("UI/high_contrast", False, type=bool)

    @high_contrast.setter
    def high_contrast(self, value):
        self._settings.setValue("UI/high_contrast", bool(value))
        self.accessibilityChanged.emit()

    @Property(int, notify=fontSizeChanged)
    def font_size(self) -> int:
        return self.get_int("UI/font_size", 12)

    @font_size.setter
    def font_size(self, val):
        if val != self.font_size:
            self._settings.setValue("UI/font_size", val)

            self.fontSizeChanged.emit(val)
            self._apply_global_font(val)

    def _apply_global_font(self, size: int):
        app = QGuiApplication.instance()
        if app:
            font = app.font()
            font.setPointSize(size)
            app.setFont(font)

    @Property(str, notify=coreStyleChanged)
    def core_style(self) -> str:
        # Basic, Fusion, Material, Universal, Windows
        return self.get_str("UI/core_style", "Material")

    @core_style.setter
    def core_style(self, val: str):
        if val != self.core_style:
            self._settings.setValue("UI/core_style", val)
            self.coreStyleChanged.emit(val)
            self.restartRequired.emit()

    @Property(bool, notify=darkModeChanged)
    def dark_mode(self) -> bool:
        return self.get_bool("UI/dark_mode", True)

    @dark_mode.setter
    def dark_mode(self, val: bool):
        if val != self.dark_mode:
            self._settings.setValue("UI/dark_mode", val)
            self.darkModeChanged.emit(val)

    @Property(int, notify=lightThemeBrightnessChanged)
    def light_theme_brightness(self) -> int:
        return max(75, min(100, self.get_int("UI/light_theme_brightness", 100)))

    @light_theme_brightness.setter
    def light_theme_brightness(self, value: int) -> None:
        value = max(75, min(100, int(value)))
        if value != self.light_theme_brightness:
            self._settings.setValue("UI/light_theme_brightness", value)
            self.lightThemeBrightnessChanged.emit(value)

    @Property(bool, notify=activityGlowEnabledChanged)
    def activity_glow_enabled(self) -> bool:
        return self.get_bool("UI/activity_glow_enabled", True)

    @activity_glow_enabled.setter
    def activity_glow_enabled(self, enabled: bool) -> None:
        if enabled != self.activity_glow_enabled:
            self._settings.setValue("UI/activity_glow_enabled", enabled)
            self.activityGlowEnabledChanged.emit(enabled)

    @Property(str, notify=accentColorChanged)
    def accent_color(self) -> str:
        return self.get_str("UI/accent_color", "#6366f1")

    @accent_color.setter
    def accent_color(self, val: str):
        if val != self.accent_color:
            self._settings.setValue("UI/accent_color", val)
            self.accentColorChanged.emit(val)

app_settings = SettingsManager(QSettings(str(Path(_smoke_state.name) / "settings.ini"), QSettings.IniFormat)
                               if _smoke_state else None)
