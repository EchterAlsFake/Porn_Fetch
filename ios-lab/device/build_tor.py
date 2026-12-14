"""Link C Tor into a private iOS extension, exporting only its Python entry point."""

import json
import os
import shutil
import subprocess
import tarfile
import zipfile
from pathlib import Path

from toolchain.native_build import download

HERE = Path(__file__).parent / "tor"
PREFIX = "tor-nolzma.xcframework/ios-arm64/"


def build_tor(work, kit, vendor, repo):
    sources = json.loads((HERE / "sources.json").read_text())
    tor = json.loads((repo / "packaging/tor_sources.json").read_text())
    if sources["tor_version"] != tor["tor_version"]:
        raise ValueError("Check the iOS Tor release and its license against the project's Tor version")

    # Read only the device library and the matching public C API header.
    spec = sources["archive"]
    archive = work / "tor.xcframework.zip"
    download(spec["url"], spec["sha256"], archive)
    library = work / "tor.a"
    with zipfile.ZipFile(archive) as z:
        library.write_bytes(z.read(PREFIX + "tor-nolzma.a"))
        (work / "tor_api.h").write_bytes(z.read(PREFIX + "Headers/feature/api/tor_api.h"))

    legal = vendor / "tor-legal"
    legal.mkdir()
    for name, spec in sources["notices"].items():
        download(spec["url"], spec["sha256"], legal / name)
    source = tor["tor_source"]
    download(source["url"], source["sha256"], work / "tor-source.tar.gz")
    with tarfile.open(work / "tor-source.tar.gz") as t:
        license_file = t.extractfile(f"tor-{sources['tor_version']}/LICENSE")
        (legal / "tor.txt").write_bytes(license_file.read())
    (legal / "sources.json").write_text(json.dumps({**sources, "tor_source": source}, indent=2))
    shutil.copy2(HERE / "bridge.m", legal / "bridge.m")

    developer = Path(os.environ["DEVELOPER_DIR"])
    clang = developer / "Toolchains/XcodeDefault.xctoolchain/usr/bin/clang"
    sdk = developer / "Platforms/iPhoneOS.platform/Developer/SDKs/iPhoneOS.sdk"
    python = kit / "runtime/Python.xcframework/ios-arm64"
    output = vendor / "_ios_tor.cpython-315-iphoneos.so"
    subprocess.run([
        str(clang), "-target", "arm64-apple-ios15.0", "-isysroot", str(sdk),
        "-O2", "-fPIC", "-dynamiclib", "-I", str(python / "Python.framework/Headers"),
        "-I", str(work), str(HERE / "bridge.m"), str(library), "-lz",
        "-framework", "Foundation", "-framework", "Security", "-F", str(python), "-framework", "Python",
        "-Wl,-dead_strip", "-Wl,-exported_symbol,_PyInit__ios_tor",
        "-Wl,-install_name,@rpath/_ios_tor.framework/_ios_tor", "-o", str(output),
    ], check=True)
