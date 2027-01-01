"""Check Porn Fetch startup files and the complete iOS toolchain inventory."""
import argparse
import plistlib
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ios-lab"))
from toolchain import verify  # noqa: E402


def check_required(files, read):
    required = {f"packages/jwt/{name}.py" for name in ("__init__", "api_jwt", "api_jws", "algorithms")}
    missing = {name for name in required if name not in files or not read(name)}
    if missing:
        raise ValueError(f"Missing iOS Python startup module jwt. Bundle PyJWT: {', '.join(sorted(missing))}")
    if not any(name.lower().startswith("packages/pyjwt-") and name.endswith(".dist-info/METADATA")
               and read(name) for name in files):
        raise ValueError("Missing iOS PyJWT distribution metadata. Bundle the complete wheel")

    marker = "packages/_ios_tor.cpython-315-iphoneos.fwork"
    binary = "Frameworks/_ios_tor.framework/_ios_tor"
    if (marker not in files or read(marker).decode().strip() != binary
            or binary not in files or b"_PyInit__ios_tor" not in read(binary)):
        raise ValueError("Missing or unusable embedded iOS Tor framework")
    for notice in ("tor.txt", "iCepa.txt", "libevent.txt", "openssl.txt", "sources.json"):
        path = f"packages/tor-legal/{notice}"
        if path not in files or not read(path):
            raise ValueError(f"Missing iOS Tor notice: {notice}")


def check_app(path, manifest=None):
    verify.check_app(path, manifest, check_required)


def check_linkage(app: Path) -> None:
    # Qt can name the linked executable PornFetch_bin even in PornFetch.app.
    name = plistlib.loads((app / "Info.plist").read_bytes()).get("CFBundleExecutable")
    if not isinstance(name, str) or not name or Path(name).name != name or not (app / name).is_file():
        raise ValueError(f"Invalid or missing iOS bundle executable: {name!r}")
    binary = app / name
    symbols = subprocess.check_output(["xcrun", "nm", "-gU", binary], text=True)
    if not any(line.split()[-1:] == ["_pf_vault_key"] for line in symbols.splitlines()):
        raise ValueError("Missing exported iOS account vault entry point")
    libraries = subprocess.check_output(["xcrun", "otool", "-L", binary], text=True)
    for framework in ("UserNotifications", "LocalAuthentication", "Security"):
        if f"/{framework}.framework/{framework} " not in libraries:
            raise ValueError(f"Missing iOS framework: {framework}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("app", type=Path, help="Built .app directory or packaged .ipa")
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--check-linkage", action="store_true", help="Inspect a linked .app with Xcode tools")
    args = parser.parse_args()
    if args.check_linkage:
        check_linkage(args.app)
    check_app(args.app, args.manifest)
