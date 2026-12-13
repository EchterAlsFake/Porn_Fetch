"""Bundle a pinned Tor client and notices; never start Tor during a build."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import build_output  # noqa: E402

SOURCES = Path(__file__).with_name("tor_sources.json")
ARCH = {"x64": "x86_64", "arm64": "aarch64", "x86": "i686", "x32": "i686",
        "arm64-v8a": "aarch64", "armeabi-v7a": "armv7", "armv7a": "armv7"}


def download(url, digest, destination):
    if destination.exists():
        with destination.open("rb") as source:
            if hashlib.file_digest(source, "sha256").hexdigest() == digest:
                return destination
        destination.unlink()
    with urllib.request.urlopen(url, timeout=120) as response, destination.open("wb") as output:
        shutil.copyfileobj(response, output)
    with destination.open("rb") as source:
        if hashlib.file_digest(source, "sha256").hexdigest() != digest:
            destination.unlink()
            raise ValueError("Tor source checksum mismatch")
    return destination


def build_linux_static(config, destination, work):
    source = config["tor_source"]
    archive = download(source["url"], source["sha256"], work / "tor-source.tar.gz")
    tree = work / "source" / source["sha256"]
    tree.mkdir(exist_ok=True, parents=True)
    with tarfile.open(archive) as bundle:
        bundle.extractall(tree, filter="data")
    build = next(tree.glob("tor-*"))
    # Tor appends /lib to installation prefixes. Ubuntu's static archives live
    # in a multiarch directory instead; pass each library's actual directory.
    library_options = []
    for package, archives in (("libevent", ("libevent.a",)),
                              ("openssl", ("libssl.a", "libcrypto.a")), ("zlib", ("libz.a",))):
        directory = Path(subprocess.check_output(
            ["pkg-config", "--variable=libdir", package], text=True).strip())
        for name in archives:
            if not (directory / name).is_file():
                raise FileNotFoundError(f"Missing static Tor dependency: {directory / name}")
        library_options.append(f"--with-{package}-dir={directory}")
    build_output.run(["./configure", "--enable-static-tor", *library_options, "--disable-asciidoc",
                    "--disable-manpage", "--disable-html-manual", "--disable-unittests",
                    "--disable-system-torrc", "--disable-lzma", "--disable-zstd"], cwd=build, label="Configure Tor")
    build_output.run(["make", "-j", str(min(os.cpu_count() or 2, 4))], cwd=build, label="Compile Tor")
    destination.mkdir(parents=True, exist_ok=True)
    shutil.copy2(build / "src/app/tor", destination / "tor")
    (destination / "notices").mkdir(exist_ok=True)
    for name in ("LICENSE", "COPYING"):
        if (build / name).exists():
            shutil.copy2(build / name, destination / "notices" / name)
    # libevent/OpenSSL/zlib are linked statically from the runner's dev packages.
    for package in ("libevent-dev", "libssl-dev", "zlib1g-dev"):
        path = Path("/usr/share/doc") / package / "copyright"
        shutil.copy2(path, destination / "notices" / (package + ".txt"))


def build_android_x86(config, destination, work):
    """Tor Browser 16 no longer publishes a 32-bit Android x86 expert bundle."""
    ndk = os.environ.get("ANDROID_NDK_ROOT") or os.environ.get("ANDROID_NDK_HOME")
    if not ndk:
        raise ValueError("Set ANDROID_NDK_ROOT to the Android NDK for the Android x86 Tor build")
    toolchain = Path(ndk).resolve() / "toolchains/llvm/prebuilt/linux-x86_64/bin"
    if not (toolchain / "i686-linux-android28-clang").is_file():
        raise FileNotFoundError("Android x86 Tor requires the Linux x86_64 NDK toolchain")
    env = dict(os.environ, ANDROID_NDK_ROOT=str(Path(ndk).resolve()),
               PATH=str(toolchain) + os.pathsep + os.environ["PATH"])
    sources = {**config["android_x86_sources"], "tor": config["tor_source"]}
    jobs = f"-j{min(os.cpu_count() or 2, 4)}"
    with tempfile.TemporaryDirectory(dir=work) as temporary:
        root = Path(temporary).resolve()
        prefix = root / "deps"
        trees = {}
        for name, source in sources.items():
            archive = download(source["url"], source["sha256"], work / source["url"].rsplit("/", 1)[1])
            with tarfile.open(archive) as bundle:
                bundle.extractall(root, filter="data")
            trees[name] = next(root.glob(name + "-*"))

        def run(name, *args):
            build_output.run(list(args), cwd=trees[name], env=env, label=f"Android x86 {name} {args[0]}")

        run("openssl", "./Configure", "android-x86", "-D__ANDROID_API__=28", "no-shared", "no-tests",
            "no-apps", "no-module", f"--prefix={prefix}", "--libdir=lib")
        run("openssl", "make", jobs, "build_libs")
        run("openssl", "make", "install_dev")
        env.update(CC="i686-linux-android28-clang", CXX="i686-linux-android28-clang++", AR="llvm-ar",
                   RANLIB="llvm-ranlib", STRIP="llvm-strip", PKG_CONFIG_LIBDIR=str(prefix / "lib/pkgconfig"),
                   CFLAGS="-O2 -fPIC", CPPFLAGS=f"-I{prefix}/include",
                   LDFLAGS=f"-L{prefix}/lib -Wl,-z,max-page-size=16384")
        run("libevent", "./configure", "--host=i686-linux-android", "--disable-shared", "--enable-static",
            "--disable-openssl", "--disable-samples", "--disable-libevent-regress", f"--prefix={prefix}")
        run("libevent", "make", jobs)
        run("libevent", "make", "install")
        run("tor", "./configure", "--host=i686-linux-android", "--disable-asciidoc", "--disable-manpage",
            "--disable-html-manual", "--disable-unittests", "--disable-system-torrc", "--disable-lzma",
            "--disable-zstd", "--disable-tool-name-check", "--disable-systemd", "--disable-seccomp",
            f"--with-openssl-dir={prefix}", f"--with-libevent-dir={prefix}")
        run("tor", "make", jobs, "src/app/tor")
        run("tor", "llvm-strip", "src/app/tor")
        notices = destination / "notices"
        notices.mkdir(parents=True, exist_ok=True)
        for name, tree in trees.items():
            license_path = tree / ("LICENSE.txt" if name == "openssl" else "LICENSE")
            shutil.copy2(license_path, notices / (name + "-LICENSE.txt"))
        shutil.copy2(trees["tor"] / "src/app/tor", destination / "libTor.so")


def fetch(platform, architecture, destination, work):
    config = json.loads(SOURCES.read_text())
    work.mkdir(parents=True, exist_ok=True)
    arch = ARCH.get(architecture, architecture)
    if platform == "android" and arch == "i686":
        build_android_x86(config, destination, work)
    elif platform == "linux" and arch == "i686":
        # Tor Browser 16 removed 32-bit x86 Linux and Android bundles.
        compiler = subprocess.check_output(["gcc", "-dumpmachine"], text=True).strip()
        if compiler.split("-")[0] not in {"i386", "i486", "i586", "i686"}:
            raise ValueError("Linux i686 needs a native 32-bit x86 build environment")
        build_linux_static(config, destination, work)
    else:
        if platform == "windows" and arch == "aarch64":
            arch = "i686"  # Supported on Windows 10/11 ARM through x86 emulation.
        name = f"tor-expert-bundle-{platform}-{arch}-{config['bundle_version']}.tar.gz"
        if name not in config["assets"]:
            raise ValueError(f"No pinned Tor bundle for {platform}/{architecture}")
        archive = download(config["base_url"] + name, config["assets"][name], work / name)
        with tempfile.TemporaryDirectory(dir=work) as temporary:
            root = Path(temporary)
            with tarfile.open(archive) as bundle:
                bundle.extractall(root, filter="data")
            shutil.copytree(root / "tor", destination, dirs_exist_ok=True,
                            ignore=shutil.ignore_patterns("pluggable_transports"))
            shutil.copytree(root / "docs", destination / "notices", dirs_exist_ok=True)
    extra = config["android_x86_sources"].values() if platform == "android" and arch == "i686" else ()
    notices = destination / "notices"
    notices.mkdir(exist_ok=True)
    (notices / "SOURCE.md").write_text(
        "Tor runtime sources and reproducible build information\n\n"
        + config["tor_source"]["url"] + "\n"
        + config["base_url"] + "\n"
        + "".join(item["url"] + "\n" for item in extra)
        + "https://gitlab.torproject.org/tpo/applications/tor-browser-build\n"
        + "Bundled components retain their included licenses.\n",
        encoding="utf-8",
    )
    shutil.copy2(SOURCES, destination / "provenance.json")
    for path in destination.rglob("*"):
        if path.is_file() and path.name in {"tor", "libTor.so"}:
            path.chmod(0o755)
    build_output.message(f"Prepared Tor runtime: {destination}", "ok")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--platform", choices=("linux", "windows", "macos", "android"), required=True)
    parser.add_argument("--arch", required=True)
    parser.add_argument("--dest", type=Path, default=Path(__file__).resolve().parents[1] / "src/shared/tor")
    parser.add_argument("--work-dir", type=Path, required=True)
    build_output.add_arguments(parser)
    args = parser.parse_args()
    build_output.configure(args)
    fetch(args.platform, args.arch, args.dest, args.work_dir)
