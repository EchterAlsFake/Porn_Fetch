"""Build only missing iPhone wheels, from the exact sources selected by uv."""
import csv
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
RECIPES = {
    "chompjs": "_chompjs.cpython-315-iphoneos.so",
    "selectolax": "selectolax/lexbor.cpython-315-iphoneos.so",
    "curl-cffi": "curl_cffi/_wrapper.cpython-315-iphoneos.so",
    "cryptography": "cryptography/hazmat/bindings/_rust.abi3.so",
}
OPENSSL = "3.5.9"
OPENSSL_HASH = "603f5602e2eef00d77fbd429d34dcd5822bb301757a1bc9cdb24c670f1eb859a"


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def download(url, sha256, target):
    if not url.startswith("https://") or not re.fullmatch("[0-9a-f]{64}", sha256):
        raise ValueError(f"Missing HTTPS URL or SHA-256 for {target.name}")
    target.parent.mkdir(exist_ok=True, parents=True)
    if not target.is_file() or digest(target) != sha256:
        subprocess.run(["curl", "--proto", "=https", "-fsSL", "--retry", "3", url, "-o", str(target)], check=True)
    if digest(target) != sha256:
        raise ValueError(f"Incorrect SHA-256 for {target.name}")


def extract(archive, target):
    with tarfile.open(archive) as bundle:
        bundle.extractall(target, filter="data")


def fetch_sources(work, sources, vendor, recipes=None):
    trees = {}
    for name, package in sources.items():
        sdist = package["sdist"]
        archive = work / f"{name}.tar.gz"
        download(sdist["url"], sdist["hashes"]["sha256"], archive)
        extract(archive, work / name)
        tree, = (work / name).iterdir()
        trees[name] = tree
        custom = (recipes or {}).get(name)
        module = custom["module"] if custom else name.replace("-", "_")
        src = tree / "src" if name == "cryptography" else tree
        if custom:
            src = tree / custom["source"]
        shutil.copytree(src / module, vendor / module, ignore=shutil.ignore_patterns(
            "*.c", "*.h", "*.pyx", "*.pxi", "*.pxd", "__pycache__", "*.so", "*.dylib"))
        metadata = vendor / f"{module}-{package['version']}.dist-info"
        metadata.mkdir()
        shutil.copy2(tree / "PKG-INFO", metadata / "METADATA")
        (metadata / "licenses").mkdir()
        for license_file in tree.glob("LICENSE*"):
            shutil.copy2(license_file, metadata / "licenses" / license_file.name)
        # importlib.metadata and license collectors use RECORD to locate package data.
        with (metadata / "RECORD").open("w", newline="") as stream:
            writer = csv.writer(stream)
            for root in (vendor / module, metadata):
                for path in sorted(root.rglob("*")):
                    if path.is_file():
                        writer.writerow([path.relative_to(vendor).as_posix(), "", ""])
            writer.writerow([custom["binary"] if custom else RECIPES[name], "", ""])
    if "cryptography" in trees:
        patch_crypto(trees["cryptography"])
    return trees


def patch_crypto(tree):
    script = tree / "src/rust/cryptography-cffi/build.rs"
    source = script.read_text()
    original = 'if target.contains("apple") && openssl_static {'
    if source.count(original) != 1 or "clang_rt.osx" not in source:
        raise ValueError("Review updated cryptography compiler runtime linkage before building for iOS")
    script.write_text(source.replace(original, 'if target.ends_with("apple-darwin") && openssl_static {'))


def curl_asset(source):
    build = (source / "scripts/build.py").read_text()
    version = re.search(r'^__version__ = "([0-9.]+)"', build, re.M)[1]
    filename = f"libcurl-impersonate-v{version}.arm64-apple-ios.tar.gz"
    endpoint = f"repos/lexiforest/curl-impersonate/releases/tags/v{version}"
    if os.environ.get("GH_TOKEN"):
        command = ["gh", "api", endpoint]
    else:
        command = ["curl", "-fsSL", "--retry", "3", f"https://api.github.com/{endpoint}"]
    release = json.loads(subprocess.check_output(command))
    asset, = [a for a in release["assets"] if a["name"] == filename]
    return asset["browser_download_url"], asset["digest"].removeprefix("sha256:")


def build_extensions(work, trees, vendor, host, cache, framework, recipes=None):
    if not trees:
        return
    if "curl-cffi" in trees:
        url, checksum = curl_asset(trees["curl-cffi"])
    env = dict(os.environ, PYTHONPATH=str(host), PYO3_PYTHON=sys.executable,
               IOS_PYTHON_XCFRAMEWORK=str(framework))
    env.pop("GH_TOKEN", None)
    if not env.get("DEVELOPER_DIR"):
        env["DEVELOPER_DIR"] = subprocess.check_output(["xcode-select", "-p"], text=True).strip()
    tools = [sys.version, digest(framework / "ios-arm64/Python.framework/Python"), digest(Path(__file__))]
    for cmd in (["xcodebuild", "-version"], ["xcrun", "--sdk", "iphoneos", "--show-sdk-version"]):
        tools.append(subprocess.check_output(cmd, text=True).strip())
    cache.mkdir(exist_ok=True, parents=True)
    for name, source in trees.items():
        custom = (recipes or {}).get(name)
        binary = Path(custom["binary"] if custom else RECIPES[name])
        if custom:
            # A local script can depend on arbitrary files. Always rebuild it.
            output = work / f"output-{name}" / binary
            output.parent.mkdir(exist_ok=True, parents=True)
            print(f"Building {name} with the project recipe", flush=True)
            if custom["script"]:
                command = [sys.executable, custom["script"], source, output]
            else:
                headers = framework / "ios-arm64/Python.framework/Headers"
                sdk = subprocess.check_output(["xcrun", "--sdk", "iphoneos", "--show-sdk-path"], text=True).strip()
                command = ["xcrun", "--sdk", "iphoneos", "clang", "-target", "arm64-apple-ios15.0",
                           "-isysroot", sdk, "-I", headers, "-I", source, "-O2", "-fPIC",
                           "-dynamiclib", "-undefined", "dynamic_lookup",
                           *(source / f for f in custom["files"]), "-o", output]
            subprocess.run(command, env=env, check=True)
            if output.is_symlink() or not output.is_file():
                raise ValueError(f"Recipe for {name} must write {output}")
            (vendor / binary).parent.mkdir(exist_ok=True, parents=True)
            shutil.copy2(output, vendor / binary)
            continue
        inputs = [*tools, digest(work / f"{name}.tar.gz")]
        if name == "cryptography":
            inputs += [digest(HERE / "build-cryptography.sh"),
                       subprocess.check_output(["rustc", "--version"], text=True).strip()]
        else:
            inputs.append(digest(HERE / "build-native-python.py"))
        if name in {"cryptography", "curl-cffi"}:
            for dependency in ("cffi", "pycparser"):
                inputs.append(digest(next(host.glob(f"{dependency}-*.dist-info/METADATA"))))
        if name == "curl-cffi":
            inputs.append(checksum)
        key = hashlib.sha256(json.dumps(inputs).encode()).hexdigest()
        cached = cache / f"{name}-{key}"
        if not cached.exists():
            print(f"Building {name} for arm64 iOS 15", flush=True)
            out = work / f"output-{name}"
            out.mkdir()
            if name == "cryptography":
                archive = work / "openssl.tar.gz"
                download(f"https://github.com/openssl/openssl/releases/download/openssl-{OPENSSL}/openssl-{OPENSSL}.tar.gz",
                         OPENSSL_HASH, archive)
                extract(archive, work)
                subprocess.run(["bash", str(HERE / "build-cryptography.sh"), str(source),
                                str(work / f"openssl-{OPENSSL}"), str(out)], env=env, check=True)
            else:
                if name == "curl-cffi":
                    download(url, checksum, work / "libcurl.tar.gz")
                    extract(work / "libcurl.tar.gz", work / "libcurl-ios")
                subprocess.run([sys.executable, str(HERE / "build-native-python.py"), name,
                                str(source), str(out / binary)], env=env, check=True)
            (out / "sha256").write_text(digest(out / binary))
            out.rename(cached)
        if digest(cached / binary) != (cached / "sha256").read_text():
            raise ValueError(f"Corrupt iOS extension cache: {cached}")
        shutil.copy2(cached / binary, vendor / binary)
