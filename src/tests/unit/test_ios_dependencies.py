"""Portable regression tests for provider staging and the packaged dependency inventory."""
import json
import runpy
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
helpers = runpy.run_path(str(ROOT / "ios-lab/device/dependencies.py"))
stage = helpers["stage"]


class IOSDependencyTests(unittest.TestCase):
    def test_ios_runtime_and_wheels_are_pinned_to_the_same_kit(self):
        kit = runpy.run_module("toolchain.kit")
        version, qt, tag, abi = kit["versions"](ROOT / "ios-lab")
        self.assertEqual((version, qt, tag, abi), ("3.15.3", "6.12.1", "6.12.1-ios15-cp315", "cp315"))
        self.assertRegex(kit["MANIFESTS"][tag], r"^[0-9a-f]{64}$")

    def test_project_controls_all_provider_and_base_requirements(self):
        requirements = stage.project_inputs(ROOT)
        self.assertTrue(any(r.startswith("eaf-base-api[hls]") for r in requirements))
        self.assertTrue(any(r.startswith("unofficial-api-for-beeg") for r in requirements))
        self.assertTrue(any(r.startswith("rich-argparse") for r in requirements))
        self.assertFalse(any(r.startswith(("browser-cookie3", "PySide6")) for r in requirements))
        imports = helpers["provider_imports"](ROOT)
        self.assertIn("from pornhub_api import", imports)
        self.assertIn("from base_api import", imports)

    def test_detects_the_missing_base_symbol_without_host_fallback(self):
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            vendor = work / "vendor"
            vendor.mkdir()
            (vendor / "base_api.py").write_text("old_api = 1\n")
            (vendor / "pornhub_api.py").write_text("from base_api import paginated_stream\n")
            original = subprocess.run
            with patch("subprocess.run", side_effect=lambda *a, **kw: original(*a, **kw, capture_output=True)), \
                    self.assertRaises(subprocess.CalledProcessError) as error:
                stage.smoke(vendor, work, {}, {}, "import pornhub_api")
            self.assertIn(b"paginated_stream", error.exception.stderr)

    def test_clean_staging_replaces_old_modules_and_metadata(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            for version in ("1", "2"):
                work = folder / version
                vendor = work / "vendor"
                vendor.mkdir(parents=True)
                (work / "pylock.ios.toml").write_text("lock-version = '1.0'")
                (vendor / f"module{version}.py").touch()
                metadata = vendor / f"eaf_base_api-{version}.dist-info"
                metadata.mkdir()
                (metadata / "METADATA").write_text(f"Name: eaf-base-api\nVersion: {version}\n")
                stage.finish(work, folder, {"eaf-base-api": version})
            self.assertFalse((folder / "vendor/module1.py").exists())
            stage.check_versions(folder / "vendor", {"eaf-base-api": "2"})
            manifest = json.loads((folder / "dependencies.json").read_text())
            self.assertEqual(manifest["packages"]["eaf-base-api"], "2")
            self.assertIn("module2.py", manifest["files"])

    def test_resolver_uses_device_target_and_latest_dependencies(self):
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            (work / "pylock.ios.toml").write_text("packages = []")
            with patch("subprocess.run") as run:
                pin = work / ".python-version"
                pin.write_text(sys.version.split()[0])
                stage.resolve(ROOT, work, version_file=pin)
            args = run.call_args.args[0]
            self.assertIn("--upgrade", args)
            self.assertEqual(args[args.index("--python-platform") + 1], "arm64-apple-ios")
            self.assertNotIn("pure-requirements.txt", " ".join(args))
