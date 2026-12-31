"""Language preference resolution must also work in Qt-free build tools."""
import unittest

from src.backend.ui_languages import LANGUAGE_INDEX, LANGUAGES, RELEASE_LOCALES, resolve_locale


class LanguageRegistryTests(unittest.TestCase):
    def test_existing_settings_keep_their_indices(self):
        codes = ("system", "en", "de_DE", "zh_CN", "fr", "it", "es", "hi_IN", "nl", "pt_BR", "bn")
        self.assertEqual(tuple(language.code for language in LANGUAGES[:len(codes)]), codes)
        self.assertEqual(len(LANGUAGE_INDEX), len(LANGUAGES))
        self.assertNotIn("system", RELEASE_LOCALES)
        self.assertNotIn("en", RELEASE_LOCALES)

    def test_traditional_chinese_skips_only_the_ambiguous_fallback(self):
        for region in ("TW", "HK", "MO"):
            with self.subTest(region=region):
                choices = [f"zh-Hant-{region}", f"zh-{region}", "zh-Hant", "zh"]
                self.assertEqual(resolve_locale(choices, RELEASE_LOCALES), ("en", "en"))
                self.assertEqual(resolve_locale([*choices, "fr-CA"], RELEASE_LOCALES), ("fr", "fr-CA"))
                self.assertEqual(resolve_locale([*choices, "zh_Hans_SG"], RELEASE_LOCALES), ("zh_CN", "zh_Hans_SG"))
        self.assertEqual(resolve_locale(["zh"], RELEASE_LOCALES), ("zh_CN", "zh"))

    def test_first_available_choice_keeps_its_region_including_english(self):
        preferences = ["it-IT", "de-AT", "en-GB", "es-MX"]
        self.assertEqual(resolve_locale(preferences, {"de_DE", "es"}), ("de_DE", "de-AT"))
        self.assertEqual(resolve_locale(preferences, {"es"}), ("en", "en-GB"))
        self.assertEqual(resolve_locale([], {}), ("en", "en"))
