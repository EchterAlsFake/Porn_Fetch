"""Build in a private staging directory. Never patch the user's Python installation."""

import configparser
import json
import os
import platform
import plistlib
import re
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import verify

HERE = Path(__file__).parent
BUNDLE = HERE / "bundle-vendor.sh"
if not BUNDLE.exists():
    BUNDLE = HERE.parent / "scripts/bundle-vendor.sh"


def require_mac():
    if platform.system() != "Darwin" or platform.machine() != "arm64":
        raise ValueError(
            "Local builds need an Apple Silicon Mac with Xcode. Run pyside6-ios init --github, "
            "push your app and run pyside6-ios github for an IPA or pyside6-ios github --simulator for a preview."
        )
    if not os.environ.get("DEVELOPER_DIR"):
        os.environ["DEVELOPER_DIR"] = subprocess.check_output(["xcode-select", "-p"], text=True).strip()
    subprocess.run(["xcrun", "--sdk", "iphoneos", "--show-sdk-path"], check=True, stdout=subprocess.DEVNULL)


def prepare_host(env):
    venv = env["IOS_DEPLOY_VENV"]
    python = venv / "bin/python"
    subprocess.run([sys.executable, "-m", "venv", venv], check=True)
    pip = [python, "-m", "pip", "install", "--quiet", "--disable-pip-version-check"]
    subprocess.run([*pip, f"PySide6-Essentials=={env['IOS_QT_VERSION']}"], check=True)
    scripts = next(venv.glob("lib/python*/site-packages/PySide6/scripts"))
    subprocess.run([*pip, "-r", scripts / "requirements-ios.txt"], check=True)
    helper = env["IOS_INSPECT_SCRIPT"].with_name("patch-ios-deploy.py")
    subprocess.run([python, helper, "--python", python], check=True)
    # The setter in Config.__init__ wipes the user's selected Qt modules.
    config = scripts / "deploy_lib/config.py"
    source = config.read_text()
    old = "        self.modules = []\n"
    if source.count(old) != 1:
        raise ValueError("Unexpected PySide6 deploy generator. Review its Qt module handling.")
    config.write_text(source.replace(old, "        self._modules = []\n"))
    return venv / "bin"


def customize(project, xcode, payload, vendor, framework):
    plist = xcode.parent / "Info.plist"
    info = plistlib.loads(plist.read_bytes())
    info.update(
        CFBundleShortVersionString=project.version,
        CFBundleVersion=project.version,
        CFBundleIdentifier=project.bundle,
    )
    plist.write_bytes(plistlib.dumps(info))
    pbx = xcode / "project.pbxproj"
    text = pbx.read_text()
    pattern = r'(/\* Copy Python Packages \*/ = \{.*?shellScript = )("(?:\\.|[^"\\])*");'
    script = (
        "set -e\n"
        f'rsync -a {shlex.quote(str(payload) + "/")} "$CODESIGNING_FOLDER_PATH/"\n'
        f"VENDOR_DIR={shlex.quote(str(vendor))} PYTHON_XCFRAMEWORK={shlex.quote(str(framework))} "
        f"/bin/bash {shlex.quote(str(BUNDLE))}\n"
    )
    text, count = re.subn(pattern, lambda m: m[1] + json.dumps(script) + ";", text, flags=re.DOTALL)
    if count != 1:
        raise ValueError("Expected one Copy Python Packages phase in the generated Xcode project.")
    pbx.write_text(text)


def configure_launcher(path, simulator):
    # PySide6 6.12's __feature_import__ can expose CPython 3.15 lazy from-import
    # proxies as ordinary attributes (e.g. humanize.intcomma is then not callable).
    # Keep ordinary lazy imports and run before the first user import.
    startup = "__import__('sys').set_lazy_imports_filter(lambda src, mod, names: not names)\n"
    if simulator:
        # iOS routes Python to the system log. simctl captures file descriptors instead.
        for fd, stream in ((1, "stdout"), (2, "stderr")):
            startup += (
                f"__import__('sys').{stream} = open({fd}, 'w', buffering=1, encoding='utf-8', "
                "errors='backslashreplace', closefd=False)\n"
            )
    source = path.read_text()
    before = "    int result = PyRun_SimpleFile("
    if source.count(before) != 1:
        raise ValueError("Unexpected PySide6 launcher. Check the generated main.mm entry point.")
    setup = f"    if (PyRun_SimpleString({json.dumps(startup)}) != 0) {{ fclose(fp); return; }}\n"
    path.write_text(source.replace(before, setup + before))


def build(project, work, payload, modules, env, target, manifest):
    print("Preparing the PySide6 deployment tools and Xcode project…", flush=True)
    tools = prepare_host(env)
    app = work / "app"
    shutil.copytree(payload, app)
    framework = env["IOS_PYTHON_XCFRAMEWORK"]
    wheels = env["IOS_WORK_ROOT"] / "wheels"
    qml = sorted(str(p.relative_to(app)) for p in app.rglob("*.qml"))
    config = configparser.ConfigParser(interpolation=None)
    config.read_dict(
        {
            "app": {
                "title": project.title,
                "input_file": app / "main.py",
                "project_dir": app,
                "exec_directory": ".",
                "project_file": "",
                "icon": "",
            },
            "python": {"packages": "", "android_packages": ""},
            "qt": {
                "modules": ",".join(modules),
                "qml_files": ",".join(qml),
                "excluded_qml_plugins": "",
                "plugins": "",
            },
            "android": {"wheel_pyside": "", "wheel_shiboken": "", "plugins": ""},
            "ios": {
                "bundle_id": project.bundle,
                "version": project.version,
                "deployment_target": "15.0",
                "xcframework_path": framework,
                "team_id": "",
                "signing_style": "Automatic",
                "entitlements": "",
                "header_search_paths": "",
                "wheel_pyside": next(wheels.glob("pyside6-*.whl")),
                "wheel_shiboken": next(wheels.glob("shiboken6-*.whl")),
            },
            "nuitka": {"macos.permissions": "", "mode": "standalone", "extra_args": ""},
            "buildozer": {
                "mode": "debug",
                "recipe_dir": "",
                "jars_dir": "",
                "ndk_path": "",
                "sdk_path": "",
                "local_libs": "",
                "arch": "",
            },
        }
    )
    spec = app / "pysidedeploy.spec"
    with spec.open("w") as stream:
        config.write(stream)
    subprocess.run(
        [tools / "pyside6-ios-deploy", "-c", spec],
        check=True,
        cwd=app,
        env=dict(os.environ, PATH=str(tools) + os.pathsep + os.environ["PATH"]),
    )
    xcode = app / "deployment" / target / f"{project.title}.xcodeproj"
    customize(project, xcode, payload, work / "vendor", framework)
    sim = target.endswith("_simulator")
    configure_launcher(xcode.parent / "main.mm", sim)
    sdk = "iphonesimulator" if sim else "iphoneos"
    destination = "generic/platform=iOS Simulator" if sim else "generic/platform=iOS"
    print(f"Compiling {project.title} for {sdk}…", flush=True)
    command = [
        "xcodebuild",
        "-quiet",
        "-project",
        xcode,
        "-scheme",
        project.title,
        "-configuration",
        "Release",
        "-sdk",
        sdk,
        "-destination",
        destination,
        "-derivedDataPath",
        work / "derived",
        "-jobs",
        "4",
        "ARCHS=arm64",
        "ONLY_ACTIVE_ARCH=YES",
        "CODE_SIGNING_ALLOWED=NO",
        "CODE_SIGNING_REQUIRED=NO",
        "CODE_SIGN_IDENTITY=-",
        "EXPANDED_CODE_SIGN_IDENTITY=-",
        "EXPANDED_CODE_SIGN_IDENTITY_NAME=ad-hoc",
        "build",
    ]
    log = project.root / ".pyside6-ios" / f"xcodebuild-{sdk}.log"
    if log.is_symlink():
        raise ValueError(f"Choose a regular file for the build log at {log}.")
    with log.open("w") as stream:
        result = subprocess.run(command, stdout=stream, stderr=subprocess.STDOUT, check=False)
    if result.returncode:
        lines = log.read_text(errors="replace").splitlines()
        errors = [line for line in lines if "error:" in line.lower() or "undefined symbols" in line.lower()]
        for line in (errors or lines)[-12:]:
            print(line[:500], file=sys.stderr)
        raise ValueError(f"Xcode could not build {project.title}. Full build log at {log}.")
    print(f"Xcode build log saved to {log}", flush=True)
    result = work / f"derived/Build/Products/Release-{sdk}/{project.title}.app"
    verify.check_app(result, manifest)
    return result


def package(env, app, manifest, output):
    helper = env["IOS_INSPECT_SCRIPT"].with_name("package-ipa.py")
    archive = app.parent / (app.stem + ".ipa")
    subprocess.run([sys.executable, helper, "--app", app, "--output", archive], check=True)
    verify.check_app(archive, manifest)
    output.mkdir(exist_ok=True, parents=True)
    for path in (archive, archive.with_suffix(".ipa.sha256")):
        shutil.copyfile(path, output / path.name)
    return output / archive.name


def run_simulator(app, bundle, device, screenshot, expect_file=None):
    def simctl(*args):
        return subprocess.check_output(["xcrun", "simctl", *args], text=True, timeout=360).strip()

    runtimes = json.loads(simctl("list", "devices", "available", "-j"))["devices"]
    phones = [
        d
        for runtime, devices in runtimes.items()
        if ".iOS-" in runtime
        for d in devices
        if d["name"].startswith("iPhone") and (not device or device in (d["name"], d["udid"]))
    ]
    if not phones:
        raise ValueError(
            "No matching iPhone simulator. Install an iOS runtime in Xcode Settings → Components."
        )
    phone = next((p for p in phones if p["state"] == "Booted"), phones[-1])
    uid = phone["udid"]
    print(f"Starting {phone['name']}…", flush=True)
    simctl("bootstatus", uid, "-b")
    if not os.environ.get("CI"):
        subprocess.run(["open", "-a", "Simulator"], check=True)
    simctl("install", uid, app)
    container = Path(simctl("get_app_container", uid, bundle, "data"))
    marker = container / "Documents" / expect_file if expect_file else None
    previous = marker.stat().st_mtime_ns if marker and marker.exists() else None
    stdout = screenshot.parent / "stdout.log"
    stderr = screenshot.parent / "stderr.log"
    print(f"Launching {bundle}…", flush=True)
    launched = simctl(
        "launch", "--terminate-running-process", f"--stdout={stdout}", f"--stderr={stderr}", uid, bundle
    )
    print(launched, flush=True)
    pid = launched.split()[-1]
    for attempt in range(60 if marker else 8):
        time.sleep(1)
        if (
            not pid.isdigit()
            or subprocess.run(["ps", "-p", pid], check=False, stdout=subprocess.DEVNULL).returncode
        ):
            for log in (stdout, stderr):
                if log.is_file():
                    print(log.read_text(errors="replace")[-4000:], file=sys.stderr)
            raise ValueError(f"The app exited after launch. Check the console logs in {screenshot.parent}.")
        if marker and marker.is_file() and marker.stat().st_mtime_ns != previous and attempt >= 7:
            print(f"Simulator test passed. Found a new Documents/{expect_file}.")
            break
    else:
        if marker:
            raise ValueError(f"The app did not create Documents/{expect_file} within a minute.")
    simctl("io", uid, "screenshot", screenshot)
    print(f"Running on {phone['name']}. Screenshot saved to {screenshot}")
