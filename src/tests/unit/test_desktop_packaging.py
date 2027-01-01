"""Unit tests validating desktop deployment specifications and build scripts."""
import configparser
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from src.shared import paths

PROJECT_ROOT = Path(__file__).resolve().parents[3]


class ExecutablePathTests(unittest.TestCase):
    def test_prefers_onefile_then_appimage_then_launch_file(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        original, image, launch = root / "original", root / "app.AppImage", root / "launch"
        for path in (original, image, launch):
            path.touch()
        compiled = SimpleNamespace(original_argv0=str(original))
        with (patch.object(paths, "__compiled__", compiled, create=True),
              patch.dict(os.environ, APPIMAGE=str(image)), patch.object(sys, "argv", [str(launch)])):
            self.assertEqual(paths.get_original_executable_path(), original.resolve())
            original.unlink()
            self.assertEqual(paths.get_original_executable_path(), image.resolve())
            image.unlink()
            self.assertEqual(paths.get_original_executable_path(), launch.resolve())

    def test_invalid_candidates_never_resolve_to_a_directory(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        compiled = SimpleNamespace(original_argv0=object())
        with (patch.object(paths, "__compiled__", compiled, create=True),
              patch.dict(os.environ, APPIMAGE=str(root))):
            for argv in ([], [""], [str(root)], [str(root / "missing")]):
                with self.subTest(argv=argv), patch.object(sys, "argv", argv):
                    self.assertIsNone(paths.get_original_executable_path())


class DesktopPackagingSpecTests(unittest.TestCase):
    def test_project_root_survives_relocating_desktop_specs(self):
        import PySide6

        # PySide's command wrappers add this directory for project_lib imports.
        scripts_dir = str(Path(PySide6.__file__).parent / "scripts")
        with patch.object(sys, "path", [scripts_dir, *sys.path]):
            from PySide6.scripts.deploy_lib.config import Config

        with tempfile.TemporaryDirectory() as temporary:
            for platform in ("linux", "windows", "macos"):
                with self.subTest(platform=platform):
                    source = PROJECT_ROOT / "packaging" / f"pysidedeploy_{platform}.spec"
                    relocated = Path(temporary) / source.name
                    shutil.copy2(source, relocated)
                    with patch.object(Config, "_find_qml_files", return_value=[]), \
                         patch.object(Config, "_find_excluded_qml_plugins", return_value=[]):
                        config = Config(relocated, PROJECT_ROOT / "main.py",
                                        dry_run=True, existing_config_file=True)
                    self.assertEqual(config.project_dir, PROJECT_ROOT)

    def test_python_diagnostics_keep_qt_test_even_without_qml_imports(self):
        for platform in ("linux", "windows"):
            with self.subTest(platform=platform):
                parser = configparser.ConfigParser()
                parser.read(PROJECT_ROOT / "packaging" / f"pysidedeploy_{platform}.spec", encoding="utf-8")
                exclusions = parser.get("qt", "excluded_qml_plugins").strip()
                self.assertTrue(exclusions, "Automatic exclusions remove QtTest")
                self.assertNotIn("QtTest", {name.strip() for name in exclusions.split(",")})

    def test_linux_spec_configuration(self):
        spec_path = PROJECT_ROOT / "packaging" / "pysidedeploy_linux.spec"
        self.assertTrue(spec_path.is_file(), f"Spec missing: {spec_path}")
        parser = configparser.ConfigParser()
        parser.read(spec_path, encoding="utf-8")

        self.assertEqual(parser.get("app", "input_file"), "main.py")
        self.assertTrue(parser.get("app", "icon").endswith(".png"))

        modules = set(parser.get("qt", "modules").split(","))
        required = {"Core", "Gui", "Qml", "Quick", "QuickControls2", "Network", "OpenGL"}
        self.assertTrue(required.issubset(modules), f"Missing Qt modules: {required - modules}")
        self.assertIn("Widgets", modules)  # The desktop notification adapter uses QSystemTrayIcon.

        plugins = set(parser.get("qt", "plugins").split(","))
        self.assertIn("qml", plugins)
        self.assertNotIn("platforms/darwin", plugins)

        self.assertEqual(parser.get("nuitka", "mode"), "standalone")
        extra_args = parser.get("nuitka", "extra_args")
        self.assertIn("--include-data-files=src/frontend/UI/*.qml=src/frontend/UI/", extra_args)

    def test_windows_spec_configuration(self):
        spec_path = PROJECT_ROOT / "packaging" / "pysidedeploy_windows.spec"
        self.assertTrue(spec_path.is_file(), f"Spec missing: {spec_path}")
        parser = configparser.ConfigParser()
        parser.read(spec_path, encoding="utf-8")

        self.assertEqual(parser.get("app", "input_file"), "main.py")
        self.assertTrue(parser.get("app", "icon").endswith(".ico"))

        modules = set(parser.get("qt", "modules").split(","))
        required = {"Core", "Gui", "Qml", "Quick", "QuickControls2", "Network", "OpenGL"}
        self.assertTrue(required.issubset(modules), f"Missing Qt modules: {required - modules}")
        self.assertIn("Widgets", modules)

        plugins = set(parser.get("qt", "plugins").split(","))
        self.assertIn("qml", plugins)
        self.assertNotIn("platforms/darwin", plugins)
        self.assertNotIn("xcbglintegrations", plugins)

        self.assertEqual(parser.get("nuitka", "mode"), "standalone")
        extra_args = parser.get("nuitka", "extra_args")
        self.assertIn("--windows-console-mode=attach", extra_args)
        self.assertNotIn("--windows-disable-console", extra_args)

    def test_macos_spec_configuration(self):
        spec_path = PROJECT_ROOT / "packaging" / "pysidedeploy_macos.spec"
        self.assertTrue(spec_path.is_file(), f"Spec missing: {spec_path}")
        parser = configparser.ConfigParser()
        parser.read(spec_path, encoding="utf-8")

        self.assertEqual(parser.get("app", "input_file"), "main.py")
        self.assertTrue(parser.get("app", "icon").endswith(".icns"))

        modules = set(parser.get("qt", "modules").split(","))
        required = {"Core", "Gui", "Qml", "Quick", "QuickControls2", "Network", "OpenGL"}
        self.assertTrue(required.issubset(modules), f"Missing Qt modules: {required - modules}")
        self.assertIn("Widgets", modules)
        self.assertNotIn("DBus", modules)

        plugins = set(parser.get("qt", "plugins").split(","))
        self.assertIn("qml", plugins)
        self.assertNotIn("xcbglintegrations", plugins)

        self.assertEqual(parser.get("nuitka", "mode"), "standalone")
        extra_args = parser.get("nuitka", "extra_args")
        self.assertNotIn("windows-console-mode", extra_args)
        self.assertNotIn("windows-disable-console", extra_args)

    def test_local_installers_share_the_desktop_builder(self):
        for name in ("install.sh", "install_windows.ps1"):
            with self.subTest(name=name):
                script = (PROJECT_ROOT / "scripts" / name).read_text()
                self.assertIn("scripts/build_desktop.py", script)
                self.assertIn("--upgrade", script)
                self.assertNotIn("--locked", script)
        builder = (PROJECT_ROOT / "scripts/build_desktop.py").read_text()
        self.assertIn("--keep-deployment-files", builder)
        self.assertIn("--no-install", builder)

    def test_desktop_installer_python_matches_ci_and_checkout(self):
        self.assertEqual((PROJECT_ROOT / ".python-version").read_text().strip(), "3.15.2")
        unix = (PROJECT_ROOT / "scripts/install.sh").read_text()
        windows = (PROJECT_ROOT / "scripts/install_windows.ps1").read_text()
        self.assertIn("uv sync --python 3.15.2 --upgrade", unix)
        self.assertIn("uv python find --system 3.15.2", windows)

    def test_ci_workflow_deploy_flags(self):
        workflow_path = PROJECT_ROOT / ".github" / "workflows" / "build_all.yml"
        content = workflow_path.read_text(encoding="utf-8")
        self.assertIn("pyside6-deploy -c \"$SPEC_FILE\" -f -v --keep-deployment-files", content)


class QtIFWStagingTests(unittest.TestCase):
    def test_summary_tree_fits_the_row_height_allocated_by_ifw(self):
        # Other tests use QCoreApplication. The native widget needs its own QApplication.
        stylesheet = PROJECT_ROOT / "packaging/installer/config/dark.qss"
        subprocess.run([sys.executable, "-c", """
import sys
from pathlib import Path
from PySide6.QtWidgets import QApplication, QScrollArea, QTreeWidget, QTreeWidgetItem

app = QApplication([])
app.setStyleSheet(Path(sys.argv[1]).read_text(encoding="utf-8"))
summary = QScrollArea()
summary.setObjectName("ComponentSummaryScrollArea")
tree = QTreeWidget()
tree.setHeaderHidden(True)
summary.setWidget(tree)
QTreeWidgetItem(tree, ["Porn Fetch Core Application"])
summary.show()
app.processEvents()
row_height = tree.sizeHintForRow(0)
tree.setFixedHeight(row_height)
app.processEvents()
assert tree.viewport().height() >= row_height > 0
""", str(stylesheet)], env=dict(os.environ, QT_QPA_PLATFORM="offscreen"), check=True, timeout=30)

    def test_linux_launcher_follows_the_desktop_data_directory(self):
        from PySide6.QtCore import QCoreApplication
        from PySide6.QtQml import QJSEngine

        self.app = QCoreApplication.instance() or QCoreApplication([])
        engine = QJSEngine()
        script = PROJECT_ROOT / "packaging/installer/packages/to.pornfetch.echteralsfake/meta/installscript.qs"
        result = engine.evaluate(script.read_text() + """
            var systemInfo = {kernelType: "linux"};
            var installer = {environmentVariable: function(name) { return env[name]; }};
            var component = {
                createOperations: function() {},
                addOperation: function(operation, path) { paths[operation] = path; }
            };
        """)
        self.assertFalse(result.isError(), result.toString())
        default = "@HomeDir@/.local/share"
        for value, expected in (("", default), ("relative", default), ("/custom data", "/custom data")):
            with self.subTest(data_home=value):
                engine.globalObject().setProperty("env", engine.toScriptValue({"XDG_DATA_HOME": value}))
                result = engine.evaluate("var paths = {}; new Component().createOperations(); paths;")
                self.assertFalse(result.isError(), result.toString())
                self.assertEqual(result.property("Mkdir").toString(), expected + "/applications")
                self.assertEqual(result.property("CreateDesktopEntry").toString(),
                                 expected + "/applications/pornfetch.desktop")

    def test_optional_tools_are_excluded_from_core_on_desktop_platforms(self):
        import importlib.util
        import xml.etree.ElementTree as ET

        spec = importlib.util.spec_from_file_location(
            "generate_repo_mod", PROJECT_ROOT / "packaging" / "generate_repository.py"
        )
        assert spec and spec.loader
        gen_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(gen_mod)
        core = "to.pornfetch.echteralsfake"

        for platform in ("linux", "windows", "darwin"):
            with self.subTest(platform=platform), tempfile.TemporaryDirectory() as directory:
                tmp = Path(directory)
                dist = tmp / "dist"
                app_dir = dist / "Porn Fetch.app/Contents/MacOS" if platform == "darwin" else dist
                app_dir.mkdir(parents=True)
                suffix = ".exe" if platform == "windows" else ""
                executable = {"linux": "main.bin", "windows": "deploy_main.exe"}.get(platform, f"Porn Fetch{suffix}")
                (app_dir / executable).write_bytes(b"application")
                tools = app_dir / "third_party"
                tools.mkdir()
                for tool in ("pocketbase", "ffmpeg"):
                    name = tool + suffix
                    (tmp / name).write_bytes(tool.encode())
                    # Portable builds can already contain duplicate tool copies and sidecars.
                    for parent in (app_dir, tools):
                        (parent / name).write_bytes(tool.encode())
                        (parent / f"{name}.sha256").write_text("checksum")
                config, packages = gen_mod.prepare_staging_directory(
                    tmp / "staging", dist, tmp / f"pocketbase{suffix}",
                    platform, "amd64", "3.9.123", tmp / f"ffmpeg{suffix}",
                )
                settings = ET.parse(config)
                self.assertEqual(settings.findtext("WizardStyle"), "Modern")
                width = int(settings.findtext("WizardDefaultWidth"))
                if platform == "windows":
                    self.assertGreaterEqual(width, 1000)
                    self.assertEqual(settings.findtext("AllowNonAsciiCharacters"), "true")
                else:
                    self.assertEqual(width, 800)
                    self.assertIsNone(settings.find("AllowNonAsciiCharacters"))
                self.assertTrue((config.parent / settings.findtext("StyleSheet")).is_file())
                self.assertEqual(settings.findtext("RemoteRepositories/Repository/Url"),
                                 f"https://api.pornfetch.to/repo/stable/{platform}_amd64")
                data = packages / core / "data"
                relative_app = app_dir.relative_to(dist) / f"Porn Fetch{suffix}"
                self.assertEqual((data / relative_app).read_bytes(), b"application")
                if platform == "linux" and os.name == "posix":
                    self.assertEqual((data / relative_app).stat().st_mode & 0o777, 0o755)
                self.assertFalse(any(p.name.startswith(("pocketbase", "ffmpeg")) for p in data.rglob("*")
                                     if p.is_file()))
                self.assertTrue((tools / f"pocketbase{suffix}").is_file(), "Source bundle was modified")
                metadata = ET.parse(packages / core / "meta/package.xml")
                self.assertEqual(metadata.findtext("ForcedInstallation"), "true")
                for tool in ("pocketbase", "ffmpeg"):
                    component = packages / f"{core}.{tool}"
                    metadata = ET.parse(component / "meta/package.xml")
                    self.assertEqual(metadata.findtext("Default"), "false")
                    self.assertEqual(metadata.findtext("Dependencies"), core)
                    self.assertEqual(metadata.findtext("Version"), "3.9.123")
                    binary = component / "data/third_party" / (tool + suffix)
                    self.assertEqual(binary.read_bytes(), tool.encode())
                    if platform != "windows" and os.name == "posix":
                        self.assertEqual(binary.stat().st_mode & 0o777, 0o755)

    def test_macos_optional_tools_are_found_beside_app(self):
        from src.database.service import PocketBaseService
        from src.shared.ffmpeg import find_ffmpeg

        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory)
            executable = target / "Porn Fetch.app/Contents/MacOS/Porn Fetch"
            executable.parent.mkdir(parents=True)
            executable.touch()
            tools = target / "third_party"
            tools.mkdir()
            for tool in ("pocketbase", "ffmpeg"):
                (tools / tool).write_bytes(b"tool")
                (tools / tool).chmod(0o755)
            with patch("src.shared.ffmpeg._find_original_executable", return_value=executable):
                self.assertEqual(find_ffmpeg(), (tools / "ffmpeg").resolve())
            with (patch.dict(os.environ, APPIMAGE=directory, PORN_FETCH_POCKETBASE_BINARY=""),
                  patch.object(sys, "argv", [str(executable)]), patch.object(sys, "platform", "darwin")):
                self.assertEqual(PocketBaseService(target / "data").find_binary(), (tools / "pocketbase").resolve())


if __name__ == "__main__":
    unittest.main()


class LocalDesktopBuilderTests(unittest.TestCase):
    def test_macos_legal_inventory_is_kept_out_of_code_directories_before_signing(self):
        from zipfile import ZipFile

        from scripts import build_desktop
        from scripts.macos_bundle import relocate_resources
        from src.tests.unit.test_collect_legal import collect_legal

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / "output/Porn Fetch.app"
            vendor = root / "vendor"
            metadata = vendor / "boolean_py-1.0.dist-info"
            (metadata / "licenses").mkdir(parents=True)
            (metadata / "METADATA").write_text("Name: boolean.py\nVersion: 1.0\nLicense: BSD-2-Clause\n")
            (metadata / "licenses/LICENSE").write_text("boolean.py license fixture")
            (metadata / "RECORD").write_text("boolean_py-1.0.dist-info/licenses/LICENSE,,\n")

            def python(script, *arguments):
                if script == "packaging/prepare_deploy.py":
                    Path(arguments[arguments.index("--output") + 1]).write_text("[app]\n")
                elif script == "scripts/build_output.py":
                    config = configparser.ConfigParser()
                    config.read(arguments[arguments.index("-c") + 1])
                    app = Path(config["app"]["exec_directory"]) / "Porn Fetch.app"
                    macos = app / "Contents/MacOS"
                    macos.mkdir(parents=True)
                    (macos / "main").write_bytes(bytes.fromhex("cffaedfe") + b"compiled app fixture")
                    with (app / "Contents/Info.plist").open("wb") as stream:
                        plistlib.dump({"CFBundleExecutable": "main"}, stream)
                elif script == "packaging/collect_legal.py":
                    collect_legal.collect_legal(Path(arguments[0]), offline=True, distribution_paths=[vendor])
                elif script == "packaging/repair_macos_bundle.py":
                    app = Path(arguments[0])
                    relocate_resources(app)
                    self.assertFalse((app / "Contents/MacOS/LEGAL").exists())
                    self.assertFalse((app / "Contents/MacOS/LEGAL.zip").exists())
                    notice = app / "Contents/Resources/LEGAL/python/boolean.py/LICENSE"
                    self.assertEqual(notice.read_text(), "boolean.py license fixture")
                    self.assertFalse(notice.is_symlink())

            args = SimpleNamespace(output=output, target="gui", without_pocketbase=True,
                                   without_ffmpeg=True, without_tor=True)
            with patch.object(build_desktop, "ROOT", root), \
                    patch.object(build_desktop.sys, "platform", "darwin"), \
                    patch.object(build_desktop.platform, "machine", return_value="x86_64"), \
                    patch.object(build_desktop, "check_environment"), \
                    patch.object(build_desktop, "version", return_value="4.3.3"), \
                    patch.object(build_desktop, "python", side_effect=python) as execute, \
                    patch.object(build_desktop, "run") as smoke:
                self.assertEqual(build_desktop.build(args), output)
            self.assertTrue(any(call.args[0] == "packaging/repair_macos_bundle.py" for call in execute.call_args_list))
            smoke.assert_called_once()
            with ZipFile(output / "Contents/Resources/LEGAL.zip") as archive:
                self.assertEqual(archive.read("python/boolean.py/LICENSE"), b"boolean.py license fixture")
            self.assertEqual((output / "Contents/Resources/LEGAL/python/boolean.py/LICENSE").read_text(),
                             "boolean.py license fixture")

    def test_alpha_python_stops_before_downloading_helpers(self):
        from types import SimpleNamespace

        from scripts.build_desktop import build

        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "output"
            with patch("scripts.build_desktop.sys.platform", "darwin"), \
                    patch("scripts.build_desktop.platform.machine", return_value="x86_64"), \
                    patch("scripts.build_desktop.sys.version_info",
                          SimpleNamespace(major=3, minor=15, releaselevel="alpha")), \
                    patch("scripts.build_desktop.python") as command:
                with self.assertRaisesRegex(RuntimeError, "stable Python 3.15"):
                    build(SimpleNamespace(output=output.with_suffix(".app"), target="gui"))
            command.assert_not_called()

    def test_missing_curl_extension_explains_how_to_repair_the_environment(self):
        from scripts.build_desktop import check_environment

        with patch.dict(sys.modules, {"curl_cffi": None}):
            with self.assertRaises(RuntimeError) as failure:
                check_environment()
        self.assertIn("--python 3.15.2", str(failure.exception))
        self.assertIn("--reinstall-package curl-cffi", str(failure.exception))

    def test_windows_fallback_keeps_dlls_and_renames_executable(self):
        from scripts.build_desktop import gui_payload

        with tempfile.TemporaryDirectory(prefix="build path ") as directory:
            root = Path(directory)
            fallback = root / "deployment/deploy_main.dist"
            fallback.mkdir(parents=True)
            (fallback / "deploy_main.exe").write_bytes(b"executable")
            (fallback / "Qt6Core.dll").write_bytes(b"dependency")
            with patch("scripts.build_desktop.sys.platform", "win32"):
                executable = gui_payload(root / "output", root)
            self.assertEqual(executable.name, "Porn Fetch.exe")
            self.assertEqual(executable.read_bytes(), b"executable")
            self.assertEqual((executable.parent / "Qt6Core.dll").read_bytes(), b"dependency")

    def test_missing_compiler_output_is_an_error(self):
        from scripts.build_desktop import gui_payload

        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(FileNotFoundError):
                gui_payload(Path(directory), Path(directory))

    def test_existing_output_is_never_overwritten(self):
        from types import SimpleNamespace

        from scripts.build_desktop import build

        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "existing"
            output.mkdir()
            marker = output / "user-file"
            marker.write_text("keep")
            with patch("scripts.build_desktop.sys.platform", "linux"), \
                 patch("scripts.build_desktop.platform.machine", return_value="x86_64"), \
                 patch("scripts.build_desktop.python") as command:
                with self.assertRaises(FileExistsError):
                    build(SimpleNamespace(output=output, target="gui"))
            command.assert_not_called()
            self.assertEqual(marker.read_text(), "keep")
