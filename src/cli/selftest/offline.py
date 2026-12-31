"""Fast, deterministic CLI diagnostics that never use the network."""
from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path

from src.database import PocketBaseTracker
from src.shared.file_io import run_worker
from src.shared.media import select_allowed_quality
from src.shared.provider_test_cases import SINGLE_VIDEO_TESTS

from ..model_store import ModelStore
from ..providers import PROVIDER_MODULES, ContentKind, route_url
from ..settings import CliSettings, SettingsStore
from .models import TestResult


async def run_offline_tests() -> list[TestResult]:
    results: list[TestResult] = []

    started = time.perf_counter()
    try:
        samples = {
            **{url: (name.lower().removesuffix(".com"), ContentKind.VIDEO)
               for name, url in SINGLE_VIDEO_TESTS},
            "https://xvideos.com/pornstars/test": ("xvideos", ContentKind.PROFILE),
            "https://youporn.com/collections/videos/12/": ("youporn", ContentKind.COLLECTION),
            "https://xfreehd.com/album/12/test": ("xfreehd", ContentKind.GALLERY),
        }
        if {provider for provider, kind in samples.values() if kind == ContentKind.VIDEO} != set(PROVIDER_MODULES):
            raise ValueError("Missing or outdated provider routing fixtures")
        for url, expected in samples.items():
            route = route_url(url)
            if (route.provider, route.kind) != expected:
                raise ValueError(f"Incorrect route for {expected[0]}")
        results.append(TestResult("Offline", "URL routing", f"{len(samples)} routes", True, "All routes matched", time.perf_counter() - started))
    except Exception as error:
        results.append(TestResult("Offline", "URL routing", "routing table", False, "", time.perf_counter() - started, str(error)))

    started = time.perf_counter()
    try:
        from src.shared.errors import SNILeak
        from src.shared.network_policy import FAIL_CLOSED_PROXY, Connection
        from src.shared.tor_runtime import bundled_binary

        tor_omitted = hasattr(sys, "_MEIPASS") and (Path(sys._MEIPASS) / "src/shared/tor-omitted").is_file()
        if hasattr(sys, "_MEIPASS") and not tor_omitted and not bundled_binary().is_file():
            raise RuntimeError("The packaged CLI has no native Tor executable")
        protected = CliSettings(require_protected_connection=True, trust_environment=True)
        try:
            Connection.from_settings(protected)
        except SNILeak:
            pass
        else:
            raise RuntimeError("Protected mode allowed a direct route")
        proxy = "https://127.0.0.1:38443"
        protected.proxy = proxy
        connection = Connection.from_settings(protected)
        if connection.request_proxy != proxy or connection.trust_env:
            raise RuntimeError("Explicit proxy failed to override the environment")
        protected.service_transport = "tor_all"
        tor = protected.to_runtime_config()
        if tor.proxy != FAIL_CLOSED_PROXY or tor.trust_env or tor.dns_over_https or not tor.verify_ssl:
            raise RuntimeError("Tor inherited unsafe connection settings")
        details = "Direct, proxy and Tor settings verified"
        if tor_omitted:
            details += " (Tor omitted by build)"
        results.append(TestResult("Offline", "Privacy", "protected routes", True, details, time.perf_counter() - started))
    except Exception as error:
        results.append(TestResult("Offline", "Privacy", "protected routes", False, "",
                                  time.perf_counter() - started, str(error)))

    started = time.perf_counter()
    try:
        qualities = [360, 720, 1080, 2160]
        assert select_allowed_quality("best", qualities, False) == "720"
        assert select_allowed_quality("best", qualities, True) == "2160"
        results.append(TestResult("Offline", "Quality access", "free and premium", True, "Quality limits verified", time.perf_counter() - started))
    except Exception as error:
        results.append(TestResult("Offline", "Quality access", "quality rules", False, "", time.perf_counter() - started, str(error)))

    started = time.perf_counter()
    try:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings_store = SettingsStore(root / "settings.json")
            settings = settings_store.load().overridden(quality="720")
            settings_store.save(settings)
            assert settings_store.load().quality == "720"

            model_store = ModelStore(root / "models.json", legacy_paths=[])
            profile = "https://pornhub.com/model/example"
            video = "https://pornhub.com/view_video.php?viewkey="
            await run_worker(model_store.add, profile)
            await run_worker(model_store.update_pending, profile, [video + "one", video + "two"])
            await run_worker(model_store.mark_downloaded, profile, video + "one")
            assert await run_worker(model_store.counts, profile) == (1, 1)
        results.append(TestResult("Offline", "Persistence", "settings and tracked models", True, "Atomic stores verified", time.perf_counter() - started))
    except Exception as error:
        results.append(TestResult("Offline", "Persistence", "local stores", False, "", time.perf_counter() - started, str(error)))

    started = time.perf_counter()
    try:
        assert PocketBaseTracker.status_bucket("completed") == "successful"
        assert PocketBaseTracker.status_bucket("failed") == "failed"
        assert PocketBaseTracker.status_bucket("paused") == "other"
        CliSettings().validate()
        results.append(TestResult("Offline", "Core models", "database status and settings", True, "Models validated", time.perf_counter() - started))
    except Exception as error:
        results.append(TestResult("Offline", "Core models", "core models", False, "", time.perf_counter() - started, str(error)))

    return results
