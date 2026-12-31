"""One Qt-free registry for GUI settings, catalogs and translation tooling."""
from collections.abc import Container, Iterable
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Language:
    code: str
    label: str
    released: bool = False


# Append only: legacy preferences stored the position in this list. English
# supplies the source strings and plural forms, independent of target releases.
LANGUAGES = (
    Language("system", "System default"),
    Language("en", "English"),
    Language("de_DE", "Deutsch", released=True),
    Language("zh_CN", "简体中文", released=True),
    Language("fr", "Français", released=True),
    Language("it", "Italiano"),
    Language("es", "Español", released=True),
    Language("hi_IN", "हिन्दी", released=True),
    Language("nl", "Nederlands", released=True),
    Language("pt_BR", "Português (Brasil)", released=True),
    Language("bn", "বাংলা", released=True),
)
LANGUAGE_INDEX = {language.code: index for index, language in enumerate(LANGUAGES)}
RELEASE_LOCALES = tuple(language.code for language in LANGUAGES if language.released)
TRANSLATION_HELP_URL = "https://github.com/EchterAlsFake/Porn_Fetch/blob/master/docs/TRANSLATING.md"

_CATALOGS = {language.code.partition("_")[0]: language.code for language in LANGUAGES if language.code != "system"}


def catalog_for_locale(name: str) -> str | None:
    """Resolve a single locale without substituting Simplified for Traditional Chinese."""
    parts = name.lower().replace("-", "_").split("_")
    if parts[0] == "zh" and len(parts) > 1 and parts[1] not in {"hans", "cn", "sg"}:
        return None
    return _CATALOGS.get(parts[0])


def resolve_locale(preferences: Iterable[str], available: Container[str]) -> tuple[str, str]:
    """Choose an available catalog and retain the user's regional locale."""
    skip_bare_zh = False
    for name in preferences:
        if skip_bare_zh and name.lower() == "zh":
            continue
        catalog = catalog_for_locale(name)
        if catalog == "en" or (catalog is not None and catalog in available):
            return catalog, name
        # Qt appends bare "zh" even for zh-Hant-TW. Suppress that fallback,
        # but still honor a later explicit Simplified choice.
        if name.lower().replace("-", "_").startswith("zh_"):
            skip_bare_zh = True
    return "en", "en"
