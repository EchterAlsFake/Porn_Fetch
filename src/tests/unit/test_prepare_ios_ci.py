"""Check portable iOS staging without invoking Apple's toolchain."""

import configparser
import json
import os
import plistlib
import runpy
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]


class IOSPreparationTests(unittest.TestCase):
    def test_missing_bridges_fail_before_staging(self):
        script = ROOT / "ios-lab/device/prepare-application.py"
        with tempfile.TemporaryDirectory() as temporary:
            native = Path(temporary) / "src/backend/native"
            native.mkdir(parents=True)
            for name in ("ios_notifications.mm", "ios_vault.mm"):
                with (self.subTest(name=name), patch.dict(os.environ, PORN_FETCH_SOURCE=temporary),
                      patch("shutil.rmtree", side_effect=AssertionError("already staging")),
                      self.assertRaisesRegex(SystemExit, name)):
                    runpy.run_path(str(script), run_name="__main__")
                (native / name).touch()

    def test_staging_uses_published_device_pair_runtime_and_release_version(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            device = root / "lab/device"
            source = root / "source"
            source.mkdir()
            (source / "ios-lab").mkdir()
            shutil.copyfile(ROOT / "ios-lab/pyproject.toml", source / "ios-lab/pyproject.toml")
            ui = source / "src/frontend/UI"
            ui.mkdir(parents=True)
            (ui / "Main.qml").write_text("import QtQuick\nItem {}\n")
            shutil.copytree(ROOT / "src/frontend/graphics/ios", source / "src/frontend/graphics/ios")
            notification_source = source / "src/backend/native/ios_notifications.mm"
            notification_source.parent.mkdir(parents=True)
            shutil.copyfile(ROOT / "src/backend/native/ios_notifications.mm", notification_source)
            shutil.copyfile(ROOT / "src/backend/native/ios_vault.mm", notification_source.with_name("ios_vault.mm"))
            template = device / "python-qt-hello/pysidedeploy.spec"
            template.parent.mkdir(parents=True)
            shutil.copyfile(ROOT / "ios-lab/device/python-qt-hello/pysidedeploy.spec", template)
            script = device / "prepare-application.py"
            shutil.copyfile(ROOT / "ios-lab/device/prepare-application.py", script)
            wheels = device / "wheels"
            wheels.mkdir()
            for package in ("pyside6", "shiboken6"):
                (wheels / f"{package}-6.12.1-6.12.1-cp315-cp315-ios_arm64.whl").touch()
            # Another ABI must never be selected, even when it sorts first.
            (wheels / "pyside6-0-cp314-cp314-ios_arm64_simulator.whl").touch()
            project = device / "app/deployment/ios_arm64/PornFetch.xcodeproj/project.pbxproj"
            staging = []

            def deploy(command, **kwargs):
                if Path(command[1]).name == "dependencies.py":
                    staging.append(command)
                if Path(command[0]).name == "pyside6-ios-deploy":
                    project.parent.mkdir(parents=True)
                    project.write_text('/* Begin PBXFileReference section */\n/* End PBXFileReference section */\n'
                                       '/* Begin PBXBuildFile section */\n/* End PBXBuildFile section */\n'
                                       'resources = { isa = PBXResourcesBuildPhase; files = (); };\n'
                                       '/* Copy Python Packages */ = { shellScript = "original"; };\n'
                                       'main.cpp; lastKnownFileType = sourcecode.cpp.cpp; '
                                       'buildSettings = {OTHER_LDFLAGS = "-L${SRCROOT}/lib";};\n'
                                       'buildSettings = {CLANG_ENABLE_OBJC_ARC = NO; OTHER_LDFLAGS = ("-ObjC",);};')
                    (project.parent.parent / "main.cpp").write_text("""int main(int argc, char *argv[])
{
    @autoreleasepool {
        initPython(argc, argv);
        runPythonApp();
        return 0;
    }
}
""")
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

            self.assertEqual(len(staging), 1)
            self.assertEqual(staging[0][2:], ["--wheel", str(wheels / "pyside6-6.12.1-6.12.1-cp315-cp315-ios_arm64.whl")])
            self.assertIn("--manifest", project.read_text())
            config = configparser.ConfigParser()
            config.read(device / "app/pysidedeploy.spec")
            self.assertEqual(config["ios"]["version"], "3.9.77")
            info = plistlib.loads((project.parent.parent / "Info.plist").read_bytes())
            self.assertEqual(info["CFBundleShortVersionString"], "3.9.77")
            self.assertEqual(info["CFBundleVersion"], "3.9.77")
            self.assertTrue(info["NSFaceIDUsageDescription"])
            self.assertEqual(config["ios"]["xcframework_path"], environment["IOS_PYTHON_XCFRAMEWORK"])
            self.assertEqual(config["ios"]["wheel_pyside"],
                             str(wheels / "pyside6-6.12.1-6.12.1-cp315-cp315-ios_arm64.whl"))
            self.assertEqual(config["app"]["icon"], "")
            self.assertTrue((project.parent.parent / "Assets.xcassets/AppIcon.appiconset/AppIcon.png").is_file())
            self.assertIn("folder.assetcatalog", project.read_text())
            self.assertIn("files = (\n\t\t\t\tAF1000000000000000000002", project.read_text())
            self.assertTrue((device / "app/src/frontend/UI/Main.qml").is_file())
            self.assertIn(json.dumps(str(device / "bundle-vendor.sh"))[1:-1], project.read_text())
            self.assertIn("packaging/check_ios_app.py", project.read_text())
            entry = project.parent.parent / "main.mm"
            self.assertTrue(entry.is_file())
            self.assertIn("@autoreleasepool {\n        initPython(argc, argv);\n    }\n    runPythonApp();",
                          entry.read_text())
            self.assertEqual(entry.read_text().count("runPythonApp();"), 1)
            self.assertIn("ios_notifications.mm", entry.read_text())
            self.assertIn("ios_vault.mm", entry.read_text())
            self.assertIn('"-Wl,-u,_pf_vault_key"', project.read_text())
            self.assertEqual(project.read_text().count("CLANG_ENABLE_OBJC_ARC = YES"), 2)
            self.assertEqual(project.read_text().count('"-Wl,-export_dynamic"'), 2)
            self.assertNotIn("CLANG_ENABLE_OBJC_ARC = NO", project.read_text())
            self.assertIn('"-ObjC"', project.read_text())
            self.assertIn('"-L${SRCROOT}/lib"', project.read_text())
            for framework in ("Security", "LocalAuthentication"):
                self.assertIn(f'"{framework}"', project.read_text())
            self.assertIn('"UserNotifications"', project.read_text())
            self.assertIn("sourcecode.cpp.objcpp", project.read_text())


if __name__ == "__main__":
    unittest.main()
