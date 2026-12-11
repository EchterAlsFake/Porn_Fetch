"""Check portable iOS staging without invoking Apple's toolchain."""

import configparser
import json
import os
import plistlib
import runpy
import shutil
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]


class IOSPreparationTests(unittest.TestCase):
    def test_staging_uses_published_device_pair_runtime_and_release_version(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            device = root / "lab/device"
            source = root / "source"
            source.mkdir()
            shutil.copyfile(ROOT / "pyproject.toml", source / "pyproject.toml")
            ui = source / "src/frontend/UI"
            ui.mkdir(parents=True)
            (ui / "Main.qml").write_text("import QtQuick\nItem {}\n")
            shutil.copytree(ROOT / "src/frontend/graphics/ios", source / "src/frontend/graphics/ios")
            notification_source = source / "src/backend/native/ios_notifications.mm"
            notification_source.parent.mkdir(parents=True)
            shutil.copyfile(ROOT / "src/backend/native/ios_notifications.mm", notification_source)
            shutil.copyfile(ROOT / "src/backend/native/ios_vault.mm", notification_source.with_name("ios_vault.mm"))
            vendor = root / "lab/pornfetch/vendor"
            vendor.mkdir(parents=True)
            (vendor / "dependency.py").write_text("value = 1\n")
            shutil.copyfile(ROOT / "ios-lab/pornfetch/pure-requirements.txt", vendor.parent / "pure-requirements.txt")
            provider_versions = {
                "unofficial-api-for-pornhub": ("6.0.1", "6.0.3"),
                "unofficial-api-for-redtube": ("2.0.1", "2.1.0"),
                "unofficial-api-for-tube8": ("2.0.0", "2.0.1"),
            }
            for package, (old, _) in provider_versions.items():
                (vendor / f"{package.replace('-', '_')}-{old}.dist-info").mkdir()
            native = device / "native/packages"
            native.mkdir(parents=True)
            (native / "_ios_ffmpeg.cpython-315-iphoneos.so").write_bytes(b"device extension")
            template = device / "python-qt-hello/pysidedeploy.spec"
            template.parent.mkdir(parents=True)
            shutil.copyfile(ROOT / "ios-lab/device/python-qt-hello/pysidedeploy.spec", template)
            script = device / "prepare-application.py"
            shutil.copyfile(ROOT / "ios-lab/device/prepare-application.py", script)
            wheels = device / "wheels"
            wheels.mkdir()
            for package in ("pyside6", "shiboken6"):
                (wheels / f"{package}-6.12.0-6.12.0-cp315-cp315-ios_arm64.whl").touch()
            # Another ABI must never be selected, even when it sorts first.
            (wheels / "pyside6-0-cp314-cp314-ios_arm64_simulator.whl").touch()
            project = device / "app/deployment/ios_arm64/PornFetch.xcodeproj/project.pbxproj"
            installs = []

            def deploy(command, **kwargs):
                if command[1:4] == ["-m", "pip", "install"]:
                    installs.append(command)
                    for package, (_, current) in provider_versions.items():
                        metadata = device / "vendor" / f"{package.replace('-', '_')}-{current}.dist-info"
                        metadata.mkdir()
                        (metadata / "METADATA").write_text(f"Name: {package}\nVersion: {current}\n")
                if Path(command[0]).name == "pyside6-ios-deploy":
                    project.parent.mkdir(parents=True)
                    project.write_text('/* Begin PBXFileReference section */\n/* End PBXFileReference section */\n'
                                       '/* Begin PBXBuildFile section */\n/* End PBXBuildFile section */\n'
                                       'resources = { isa = PBXResourcesBuildPhase; files = (); };\n'
                                       '/* Copy Python Packages */ = { shellScript = "original"; };\n'
                                       'main.cpp; lastKnownFileType = sourcecode.cpp.cpp; buildSettings = {};')
                    (project.parent.parent / "main.cpp").write_text("int main() { return 0; }\n")
                    (project.parent.parent / "Info.plist").write_bytes(plistlib.dumps({
                        "CFBundleShortVersionString": "1.0", "CFBundleVersion": "1"}))

            environment = {
                "PORN_FETCH_SOURCE": str(source), "IOS_DEPLOY_VENV": str(root / "venv"),
                "IOS_PYTHON_XCFRAMEWORK": str(root / "runtime/Python.xcframework"),
                "IOS_APP_VERSION": "3.9.77", "DEVELOPER_DIR": "/Applications/Xcode.app/Contents/Developer",
            }
            with patch.dict(os.environ, environment), patch("subprocess.run", side_effect=deploy), \
                    patch("subprocess.check_output", return_value=environment["DEVELOPER_DIR"]), \
                    patch("sys.argv", [str(script)]):
                runpy.run_path(str(script), run_name="__main__")

            requirements = tomllib.loads((source / "pyproject.toml").read_text())["project"]["dependencies"]
            self.assertEqual(len(installs), 1)
            for package in ("PyJWT", "unofficial-api-for-porn>="):
                self.assertIn(next(req for req in requirements if req.startswith(package)), installs[0])
            for package, (old, current) in provider_versions.items():
                with self.subTest(package=package):
                    self.assertIn(f"{package}=={current}", installs[0])
                    distribution = package.replace("-", "_")
                    self.assertFalse((device / "vendor" / f"{distribution}-{old}.dist-info").exists())
                    self.assertTrue((device / "vendor" / f"{distribution}-{current}.dist-info" / "METADATA").is_file())
            self.assertEqual(installs[0][0], str(root / "venv/bin/python"))
            self.assertIn("--no-deps", installs[0])
            self.assertIn("--only-binary=:all:", installs[0])
            self.assertEqual(installs[0][installs[0].index("--platform") + 1], "any")
            self.assertEqual(installs[0][installs[0].index("--target") + 1], str(device / "vendor"))
            config = configparser.ConfigParser()
            config.read(device / "app/pysidedeploy.spec")
            self.assertEqual(config["ios"]["version"], "3.9.77")
            info = plistlib.loads((project.parent.parent / "Info.plist").read_bytes())
            self.assertEqual(info["CFBundleShortVersionString"], "3.9.77")
            self.assertEqual(info["CFBundleVersion"], "3.9.77")
            self.assertTrue(info["NSFaceIDUsageDescription"])
            self.assertEqual(config["ios"]["xcframework_path"], environment["IOS_PYTHON_XCFRAMEWORK"])
            self.assertEqual(config["ios"]["wheel_pyside"],
                             str(wheels / "pyside6-6.12.0-6.12.0-cp315-cp315-ios_arm64.whl"))
            self.assertEqual(config["app"]["icon"], "")
            self.assertTrue((project.parent.parent / "Assets.xcassets/AppIcon.appiconset/AppIcon.png").is_file())
            self.assertIn("folder.assetcatalog", project.read_text())
            self.assertIn("files = (\n\t\t\t\tAF1000000000000000000002", project.read_text())
            self.assertEqual((device / "vendor/_ios_ffmpeg.cpython-315-iphoneos.so").read_bytes(),
                             b"device extension")
            self.assertTrue((device / "app/src/frontend/UI/Main.qml").is_file())
            self.assertIn(json.dumps(str(device / "bundle-vendor.sh"))[1:-1], project.read_text())
            self.assertIn("packaging/check_ios_app.py", project.read_text())
            entry = project.parent.parent / "main.mm"
            self.assertTrue(entry.is_file())
            self.assertIn("ios_notifications.mm", entry.read_text())
            self.assertIn("ios_vault.mm", entry.read_text())
            self.assertIn('"-Wl,-u,_pf_vault_key"', project.read_text())
            for framework in ("Security", "LocalAuthentication"):
                self.assertIn(f'"{framework}"', project.read_text())
            self.assertIn('"UserNotifications"', project.read_text())
            self.assertIn("sourcecode.cpp.objcpp", project.read_text())


if __name__ == "__main__":
    unittest.main()
