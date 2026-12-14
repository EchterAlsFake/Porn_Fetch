"""First-run defaults for the GUI's QSettings store."""
import sys

from src.shared.dns_providers import DEFAULT_DOH_ENDPOINT


def set_default_dns(settings):
    settings.setValue("Privacy/dns_server", DEFAULT_DOH_ENDPOINT)
    settings.setValue("Privacy/fallback_dns", "")


def _new_profile(settings):
    if sys.platform not in {"darwin", "ios"} or not settings.fallbacksEnabled():
        return not settings.allKeys()

    # Qt includes global Apple preferences in allKeys(). Keep inherited
    # privacy settings, then check only the app's own store for prior use.
    if any(key.startswith("Privacy/") for key in settings.allKeys()):
        return False
    settings.setFallbacksEnabled(False)
    try:
        return not settings.allKeys()
    finally:
        settings.setFallbacksEnabled(True)


def initialize_profile(settings):
    if settings.contains("Misc/update_channel"):
        return
    from src.shared.version import BUILD_CHANNEL

    # Existing users keep their implicit DNS choices and start on Stable.
    fresh = _new_profile(settings)
    settings.setValue("Misc/update_channel", BUILD_CHANNEL if fresh else "stable")
    if fresh:
        set_default_dns(settings)
    settings.sync()
