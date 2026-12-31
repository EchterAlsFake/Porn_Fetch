"""Migrate legacy GUI preferences without freezing missing defaults."""

from src.backend.settings_storage import coerce
from src.backend.ui_languages import LANGUAGES

_OBSOLETE_KEYS = (
    "Onboarding/premium_quality_initialized", "UI/language", "Privacy/enable_tor", "Privacy/enable_tor_server_routing",
    "Privacy/sni_obfuscation", "Privacy/sni_obfuscation_lite",
    "Privacy/sni_obfuscation_strict", "Privacy/sni_obfuscation_strict_profile",
)


def initialize_profile(settings):
    """Retain explicit choices once. Missing preferences use the current getters."""
    obsolete = [key for key in _OBSOLETE_KEYS if settings.contains(key)]
    if not obsolete:
        return

    if "UI/language" in obsolete and not settings.contains("UI/language_locale"):
        index = coerce(settings.value("UI/language"), -1)
        if 0 <= index < len(LANGUAGES):
            settings.setValue("UI/language_locale", LANGUAGES[index].code)

    if "Privacy/enable_tor" in obsolete and not settings.contains("Privacy/service_transport"):
        enabled = coerce(settings.value("Privacy/enable_tor"), False)
        services = coerce(settings.value("Privacy/enable_tor_server_routing"), True)
        settings.setValue("Privacy/service_transport", "tor" if enabled and services else "direct")

    # Retiring fragmentation must never silently let a protected profile go direct.
    if coerce(settings.value("Privacy/sni_obfuscation"), False):
        settings.setValue("Privacy/network_choice_pending", True)

    settings.sync()
    if settings.status() == settings.Status.NoError:
        for key in obsolete:
            settings.remove(key)
        settings.sync()
