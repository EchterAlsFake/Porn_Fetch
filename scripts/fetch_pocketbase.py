#!/usr/bin/env python3
"""Download and extract the appropriate PocketBase executable for packaging."""
from __future__ import annotations

import argparse
import platform
import sys
import urllib.request
from functools import partial
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.shared.pocketbase_release import (  # noqa: E402
    DEFAULT_POCKETBASE_VERSION as POCKETBASE_VERSION,
)
from src.shared.pocketbase_release import (
    UnsupportedPlatform,
    install_archive,
    release,
)


def download_pocketbase(
    target_platform: str,
    target_arch: str,
    destination: Path,
    version: str = POCKETBASE_VERSION,
) -> Path | None:
    try:
        asset = release(target_platform, target_arch, version)
    except UnsupportedPlatform as error:
        print(f"{error}. PocketBase will rely on PATH or runtime discovery.", file=sys.stderr)
        return None

    print(f"Downloading PocketBase from {asset.url}...")
    request = urllib.request.Request(asset.url, headers={"User-Agent": "Porn-Fetch-CI", "Accept-Encoding": "identity"})
    with urllib.request.urlopen(request, timeout=60) as response:
        if response.status != 200 or not response.geturl().startswith("https://"):
            raise ValueError("Unexpected PocketBase download response")
        chunks = iter(partial(response.read, 65536), b"")
        # A build host cannot execute the target when cross-compiling.
        return install_archive(asset, destination, chunks, length=response.headers.get("Content-Length"))


def main() -> int:
    parser = argparse.ArgumentParser(description="Download PocketBase executable for builds.")
    parser.add_argument(
        "--platform",
        default=sys.platform,
        help="Target platform (linux, windows, macos/darwin)",
    )
    parser.add_argument(
        "--arch",
        default=platform.machine(),
        help="Target architecture (x64, arm64, etc.)",
    )
    parser.add_argument(
        "--dest",
        type=Path,
        default=Path("."),
        help="Destination directory where pocketbase will be saved",
    )
    parser.add_argument(
        "--version",
        default=POCKETBASE_VERSION,
        help=f"PocketBase version to download (default: {POCKETBASE_VERSION})",
    )
    args = parser.parse_args()

    result = download_pocketbase(
        target_platform=args.platform,
        target_arch=args.arch,
        destination=args.dest,
        version=args.version,
    )
    return 0 if result is not None or args.arch.lower() in ("i386", "i686", "x86", "riscv64") else 1


if __name__ == "__main__":
    raise SystemExit(main())
