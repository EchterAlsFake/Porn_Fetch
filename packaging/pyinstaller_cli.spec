# -*- mode: python ; coding: utf-8 -*-
import os
import json
import runpy
import sys
import sysconfig
from importlib import import_module
from pathlib import Path
from PyInstaller.config import CONF
from PyInstaller.utils.hooks import collect_data_files

project_root = os.path.abspath(os.path.join(SPECPATH, ".."))
tor_root = Path(project_root) / "src/shared/tor"
# Android and desktop builds can share a checkout. A directory containing
# only the Android native library is not a desktop Tor runtime.
tor_program = "tor.exe" if sys.platform == "win32" else "tor"
if not (tor_root / tor_program).is_file():
    tor_root = Path(sys.prefix) / "share/porn-fetch/tor"
omit_tor = "--without-tor" in sys.argv[1:]
has_tor = not omit_tor and (tor_root / tor_program).is_file()
tor_binaries = [(str(path), "src/shared/tor") for path in tor_root.iterdir()
                if path.is_file() and path.name not in {"provenance.json", "libTor.so"}] if has_tor else []
tor_data = [(str(tor_root / "notices"), "src/shared/tor/notices"),
            (str(tor_root / "provenance.json"), "src/shared/tor")] if has_tor else []

if omit_tor:
    # Preserve the build choice so diagnostics still reject incomplete standard packages.
    marker = Path(CONF["workpath"]) / "tor-omitted"
    marker.touch()
    tor_data.append((str(marker), "src/shared"))

# Provider clients are loaded by import_module; everything else uses Python imports.
sys.path.insert(0, project_root)
try:
    providers = import_module("src.shared.provider_routing").PROVIDER_MODULES
finally:
    sys.path.pop(0)
hiddenimports = list(providers.values())

# Python 3.15 abi3t extensions also need python3t.dll on a GIL-enabled host.
# The legacy Windows installer puts the GIL-compatible forwarder in abi3t-compat;
# the root copy may belong to a separately installed free-threaded interpreter.
# Collect the matching DLL before dependency scanning and payload signing.
python_binaries = []
if sys.platform == "win32" and sys.version_info >= (3, 15):
    runtime_dir = Path(sys.base_prefix)
    compatibility_dir = runtime_dir / "abi3t-compat"
    if not sysconfig.get_config_var("Py_GIL_DISABLED") and compatibility_dir.is_dir():
        runtime_dir = compatibility_dir
    forwarder = runtime_dir / "python3t.dll"
    if not forwarder.is_file():
        raise FileNotFoundError(f"Python's abi3t runtime is missing: {forwarder}")
    python_binaries.append((str(forwarder), "."))

analysis = Analysis(
    [os.path.join(project_root, "Porn_Fetch_CLI.py")],
    pathex=[project_root],
    binaries=tor_binaries + python_binaries,
    datas=tor_data + collect_data_files("certifi") + [
        (os.path.join(project_root, "src", "licensing", "production.json"), "src/licensing"),
        (os.path.join(project_root, "docs", "CREDITS.md"), "docs"),
        (os.path.join(project_root, "LICENSE"), "."),
        (os.path.join(project_root, "THIRD_PARTY_NOTICES.md"), "."),
        (os.path.join(project_root, "LICENSES", "Provider-permission.txt"), "LICENSES"),
        (os.path.join(project_root, "src", "cli", "update_root.json"), "src/cli"),
        (os.path.join(project_root, "src", "cli", "update_build.json"), "src/cli"),
    ],
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=["PySide6", "src.database.bridge", "src.backend", "src.frontend"],
    noarchive=False,
)
# Copy and sign every native dependency (including Tor) before onefile packing.
# Never modify installed wheels or the PyInstaller cache in place.
if sys.platform == "win32" and os.environ.get("PORN_FETCH_WINDOWS_SIGNING") == "1":
    sign_payload = runpy.run_path(str(Path(project_root) / "packaging/sign_pyinstaller_payload.py"))["sign_payload"]
    binary_count = len(analysis.binaries)
    signed_payload = sign_payload([*analysis.binaries, *analysis.datas], CONF["workpath"])
    analysis.binaries = signed_payload[:binary_count]
    analysis.datas = signed_payload[binary_count:]

# Preserve an inventory outside the release payload to explain onefile size.
Path(CONF["workpath"], "payload-inventory.json").write_text(json.dumps({
    kind: [{"name": name, "bytes": Path(source).stat().st_size if Path(source).is_file() else 0}
           for name, source, _ in entries]
    for kind, entries in (("modules", analysis.pure), ("binaries", analysis.binaries), ("data", analysis.datas))
}, indent=2), encoding="utf-8")
archive = PYZ(analysis.pure)
executable = EXE(
    archive,
    analysis.scripts,
    analysis.binaries,
    analysis.datas,
    [],
    name="Porn_Fetch_CLI",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    # UPX must not rewrite signed Windows or macOS payloads.
    upx=sys.platform not in {"win32", "darwin"},
    codesign_identity=os.environ.get("PORN_FETCH_MACOS_SIGN_IDENTITY") if sys.platform == "darwin" else None,
    console=True,
)
