"""Check that the installed versions match the application and build inputs."""
import configparser
import tomllib
import unittest
from importlib.metadata import version
from pathlib import Path

from src.shared.version import __version__


class VersionMetadataTests(unittest.TestCase):
    def test_installed_metadata_matches_python_version(self) -> None:
        self.assertEqual(version("Porn_Fetch"), __version__)

    def test_desktop_ios_and_android_pin_the_installed_base_api(self) -> None:
        root = Path(__file__).resolve().parents[3]
        project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]
        android = configparser.ConfigParser(interpolation=None)
        android.read(root / "buildozer.spec", encoding="utf-8")
        requirements = {item.strip() for item in android["app"]["requirements"].split(",")}
        installed = version("eaf-base-api")
        self.assertIn(f"eaf-base-api[hls]=={installed}", project["dependencies"])
        self.assertIn(f"eaf_base_api=={installed}", requirements)
        self.assertIn("m3u8", requirements)


if __name__ == "__main__":
    unittest.main()
