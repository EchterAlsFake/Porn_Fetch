"""One registry for GUI settings, catalogs and translation tooling (no Qt dependency)."""
# Keep legacy order: older settings stored the position in this list.
LANGUAGES = (
    ("system", "System default", None),
    ("en", "English", "en"),
    ("de_DE", "Deutsch", "de_DE"),
    ("zh_CN", "简体中文", "zh_CN"),
    ("fr", "Français", "fr"),
    ("it", "Italiano", "it"),
    ("es", "Español", "es"),
    ("hi_IN", "हिन्दी", "hi_IN"),
    ("nl", "Nederlands", "nl"),
    ("pt_BR", "Português (Brasil)", "pt_BR"),
    ("bn", "বাংলা", "bn"),
)
RELEASE_LOCALES = ("de_DE", "es", "fr", "nl", "pt_BR", "hi_IN", "bn", "zh_CN")
TRANSLATION_HELP_URL = "https://github.com/EchterAlsFake/Porn_Fetch/blob/master/docs/TRANSLATING.md"


def catalog_for_locale(name):
    """Match regions without silently substituting Simplified for Traditional Chinese."""
    tag = name.lower().replace("-", "_")
    language = tag.split("_", 1)[0]
    if language == "zh":
        return "zh_CN" if tag in {"zh", "zh_cn", "zh_sg"} or "hans" in tag.split("_") else None
    for code, _, catalog in LANGUAGES[1:]:
        if language == code.split("_")[0]:
            return catalog
    return None
