"""Apply the app's Python and Qt patches, check provider imports and build the media bridge."""
import argparse
import ast
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

DEVICE = Path(__file__).resolve().parent
LAB = DEVICE.parent
REPO = Path(os.environ.get("PORN_FETCH_SOURCE", LAB.parent if (LAB.parent / "pyproject.toml").exists()
                           else LAB.parent / "Porn_Fetch")).resolve()

sys.path.insert(0, str(LAB))
from toolchain import stage  # noqa: E402
from toolchain.native_build import digest, download  # noqa: E402


def provider_imports(repo):
    clients = ast.parse((repo / "src/backend/clients.py").read_text())
    imports = [ast.unparse(node) for node in clients.body if isinstance(node, ast.ImportFrom)
               and (node.module or "").split(".")[0].endswith("_api")]
    if not imports:
        raise ValueError("No provider imports found in clients.py")
    return "\n".join(["import jwt, m3u8, certifi", "from cryptography.hazmat.bindings import _rust", *imports])


def patch_qt(repo, vendor, wheel):
    with zipfile.ZipFile(wheel) as archive:
        for name in archive.namelist():
            if name == "PySide6/__init__.py" or name.startswith("PySide6/QtAsyncio/"):
                archive.extract(name, vendor)
    sys.path.insert(0, str(repo))
    from scripts import patch_qtasyncio as patcher
    qt = vendor / "PySide6/QtAsyncio"
    env = patcher.EnvironmentInfo(
        target=vendor, python=Path(sys.executable), prefix=vendor, pyside_version=wheel.name.split("-")[1],
        python_version=sys.version_info[:3], events_path=qt / "events.py", futures_path=qt / "futures.py",
        tasks_path=qt / "tasks.py", pyside_init_path=qt.parent / "__init__.py")
    patcher.validate_version(env, force=False)
    for change in patcher.build_changes(env, force=False):
        change.path.write_text(change.modified)
    if problems := patcher.verify_sources(env):
        raise ValueError(problems)


def build_media(work, kit, vendor):
    ffmpeg = json.loads((DEVICE / "BUILD-REVISIONS.json").read_text())["ffmpeg"]
    inputs = [ffmpeg["source_sha256"], subprocess.check_output(["xcodebuild", "-version"], text=True),
              *map(digest, [kit / "runtime/Python.xcframework/ios-arm64/Python.framework/Python",
                            DEVICE / "build-ffmpeg.py", DEVICE / "ffmpeg/bridge.c", DEVICE / "ffmpeg/apple-probe.m",
                            DEVICE / "ffmpeg/REBUILD.md", REPO / "packaging/ffmpeg_configure_flags.txt",
                            REPO / "packaging/prepare_ios_legal.py"])]
    key = hashlib.sha256(json.dumps(inputs).encode()).hexdigest()
    cached = DEVICE / "native-cache" / f"ffmpeg-{key}"
    binary = "_ios_ffmpeg.cpython-315-iphoneos.so"
    if not cached.exists():
        device = work / "device"
        shutil.copytree(DEVICE / "ffmpeg", device / "ffmpeg", ignore=shutil.ignore_patterns("build", "ffmpeg-*"))
        shutil.copy2(DEVICE / "build-ffmpeg.py", device)
        archive = device / "artifacts" / Path(ffmpeg["source_url"]).name
        download(ffmpeg["source_url"], ffmpeg["source_sha256"], archive)
        out = device / "native/packages"
        out.mkdir(parents=True)
        subprocess.run([sys.executable, str(device / "build-ffmpeg.py")], check=True,
                       env=dict(os.environ, PORN_FETCH_SOURCE=str(REPO),
                                IOS_PYTHON_XCFRAMEWORK=str(kit / "runtime/Python.xcframework")))
        cached.parent.mkdir(exist_ok=True)
        out.rename(cached)
    legal = cached / "ffmpeg-legal"
    if digest(cached / binary) != json.loads((legal / "build.json").read_text())["native_extension_sha256"]:
        raise ValueError("FFmpeg native extension does not match its legal materials")
    shutil.copy2(cached / binary, vendor / binary)
    for helper in ("ios_ffmpeg.py", "ios_remux_check.py"):
        shutil.copy2(DEVICE / "native/packages" / helper, vendor)
    destination = DEVICE / "native/packages/ffmpeg-legal"
    if destination.exists():
        shutil.rmtree(destination)
    shutil.copytree(legal, destination)
    shutil.copytree(legal, vendor / "ffmpeg-legal")


def prepare(work, check_only, wheel):
    def patch(vendor):
        subprocess.run([sys.executable, str(DEVICE / "patch-ios-ffmpeg.py"), str(vendor)], check=True)
        if wheel:
            patch_qt(REPO, vendor, wheel)

    kit = None if check_only else Path(os.environ["IOS_WORK_ROOT"])
    versions = stage.stage(REPO, work, smoke_code=provider_imports(REPO), patch=patch, kit=kit,
                           cache=DEVICE / "native-cache", version_file=REPO / "ios-lab/.python-version")
    print(f"Checked provider imports against {len(versions)} freshly resolved iOS dependencies")
    if kit:
        vendor = work / "vendor"
        from build_tor import build_tor

        build_media(work, kit, vendor)
        build_tor(work, kit, vendor, REPO)
        stage.verify_native(kit, vendor)
        stage.finish(work, DEVICE, versions, pyside=wheel.name.split("-")[1])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Resolve, stage and test without Xcode")
    parser.add_argument("--wheel", type=Path)
    args = parser.parse_args()
    if not args.check and not args.wheel:
        parser.error("--wheel is required for device staging")
    with tempfile.TemporaryDirectory(dir=DEVICE) as folder:
        prepare(Path(folder), args.check, args.wheel)
