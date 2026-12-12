"""Build pinned LGPL FFmpeg libraries and a Python remux bridge for iOS 15."""
from pathlib import Path
import hashlib
import json
import os
import re
import runpy
import shutil
import subprocess
import tarfile

device = Path(__file__).resolve().parent
root = device / "ffmpeg"
repo = Path(os.environ.get("PORN_FETCH_SOURCE", device.parents[1]))
info = json.loads((repo / "ios-lab/device/BUILD-REVISIONS.json").read_text())["ffmpeg"]
archive = device / "artifacts" / Path(info["source_url"]).name
if hashlib.sha256(archive.read_bytes()).hexdigest() != info["source_sha256"]:
    raise ValueError(f"Incorrect FFmpeg download: {archive}")
source = root / f"ffmpeg-{info['version']}"
if not source.exists():
    with tarfile.open(archive) as bundle:
        bundle.extractall(root, filter="data")
build = root / "build"
build.mkdir(exist_ok=True)
developer = Path(os.environ["DEVELOPER_DIR"])
tools = developer / "Toolchains/XcodeDefault.xctoolchain/usr/bin"
sdk = developer / "Platforms/iPhoneOS.platform/Developer/SDKs/iPhoneOS.sdk"
flags = (repo / "packaging/ffmpeg_configure_flags.txt").read_text().splitlines()
flags.remove("--enable-ffmpeg")
flags += ["--disable-avfilter", "--enable-cross-compile", "--target-os=darwin", "--arch=aarch64",
          f"--cc={tools / 'clang'}", f"--ar={tools / 'ar'}", f"--ranlib={tools / 'ranlib'}",
          f"--sysroot={sdk}", "--extra-cflags=-target arm64-apple-ios15.0 -fPIC",
          "--extra-ldflags=-target arm64-apple-ios15.0", "--enable-demuxer=image2pipe,png_pipe,jpeg_pipe"]
if not (build / "config.h").exists():
    subprocess.run([str(source / "configure"), *flags], cwd=build, check=True)
subprocess.run(["make", "-j6"], cwd=build, check=True)
configuration = (build / "config.h").read_text()
assert all(f"#define CONFIG_{name} 0" in configuration for name in ["GPL", "VERSION3", "NONFREE", "NETWORK"])
assert not re.search(r"^#define CONFIG_\w+_ENCODER 1$", (build / "config_components.h").read_text(), re.M)
framework = Path(os.environ["IOS_PYTHON_XCFRAMEWORK"])
headers = framework / "ios-arm64/Python.framework/Headers"
output = device / "native/packages/_ios_ffmpeg.cpython-315-iphoneos.so"
subprocess.run([str(tools / "clang"), "-target", "arm64-apple-ios15.0", "-isysroot", str(sdk),
    "-O2", "-dynamiclib", "-undefined", "dynamic_lookup", "-I", str(headers), "-I", str(source),
    "-I", str(build), str(root / "bridge.c"), str(root / "apple-probe.m"), str(build / "libavformat/libavformat.a"),
    str(build / "libavcodec/libavcodec.a"), str(build / "libavutil/libavutil.a"),
    "-lz", "-liconv", "-framework", "CoreFoundation", "-framework", "Security",
    "-framework", "AVFoundation", "-framework", "CoreMedia", "-framework", "Foundation",
    "-framework", "CoreVideo", "-framework", "AudioToolbox",
    "-Wl,-exported_symbol,_PyInit__ios_ffmpeg", "-o", str(output)], check=True)
legal = device / "native/packages/ffmpeg-legal"
legal.mkdir(exist_ok=True)
for name in ["COPYING.LGPLv2.1", "LICENSE.md"]:
    shutil.copy2(source / name, legal / name)
for name in ["config.h", "config_components.h"]:
    shutil.copy2(build / name, legal / name)
(legal / "configuration.txt").write_text("\n".join(flags) + "\n")
prepare_legal = runpy.run_path(str(repo / "packaging/prepare_ios_legal.py"))["prepare"]
prepare_legal(device, archive, binary_sha256=hashlib.sha256(output.read_bytes()).hexdigest())
print(f"Built {output}: {output.stat().st_size / 1024**2:.2f} MiB")
