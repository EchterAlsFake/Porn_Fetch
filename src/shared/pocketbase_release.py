"""Pinned PocketBase releases and transactional installation for builds and the CLI."""
from __future__ import annotations

import hashlib
import os
import shutil
import stat
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path

from .update_io import require_space

DEFAULT_POCKETBASE_VERSION = "0.40.4"
# Keep the release pins in code so frozen executables use the same manifest as CI.
CHECKSUMS = {
    "pocketbase_0.40.4_darwin_amd64.zip": "052906521f09f6f23405cd804c930d2b7a1f8eee06d39b85723b5054b2acb4e4",
    "pocketbase_0.40.4_darwin_arm64.zip": "eeb619ea4f8a06421daedb946d133bed269fea334a760941d147f76befc25ebc",
    "pocketbase_0.40.4_linux_amd64.zip": "9042ec818570e79c3628dadcd0a756c1496d9e1173918ec409d133c02f82e5fa",
    "pocketbase_0.40.4_linux_arm64.zip": "86095bf8ed9345954f0d2bf0a5fb9b57584ae60b77ebf3b6cd23a8003a3fd418",
    "pocketbase_0.40.4_linux_armv7.zip": "9460e0be425cf8c7ae8e58f0186c13b59478b99ccef5cf0f734d05448952284b",
    "pocketbase_0.40.4_linux_ppc64le.zip": "fde8d87375c3469ddc59b0287f37748c3e87e2abe215513b9ae3f6d2a054d4d0",
    "pocketbase_0.40.4_linux_s390x.zip": "0363b7ad130974a13e4ea7702b57645200d4483a5d6c32fa5db6356ebd9f215b",
    "pocketbase_0.40.4_windows_amd64.zip": "81c30964508fa7df15fe4571a6ee39e059859c566dad03ebf181aebe07366c3e",
    "pocketbase_0.40.4_windows_arm64.zip": "4f11d998a0c36677a6698841bb85ea414d4a57c394fe55f1a8449fd4a089f1ae"
}

_MAX_ARCHIVE = 64 * 1024 * 1024
_MAX_BINARY = 128 * 1024 * 1024


class UnsupportedPlatform(ValueError):
    """No official binary is pinned for the requested platform."""


def platform_asset(system: str, machine: str) -> tuple[str, str, str]:
    system, machine = system.lower(), machine.lower()
    system = {"win32": "windows", "macos": "darwin"}.get(system, system)
    if system.startswith("linux"):
        system = "linux"
    arch = {"x64": "amd64", "x86_64": "amd64", "aarch64": "arm64", "armv7l": "armv7"}.get(machine, machine)
    if f"pocketbase_{DEFAULT_POCKETBASE_VERSION}_{system}_{arch}.zip" not in CHECKSUMS:
        raise UnsupportedPlatform(f"Unsupported PocketBase platform: {system}/{machine}")
    return system, arch, "pocketbase.exe" if system == "windows" else "pocketbase"


@dataclass(frozen=True)
class Release:
    url: str
    binary: str
    version: str
    sha256: str


def release(system: str, machine: str, version: str) -> Release:
    system, arch, binary = platform_asset(system, machine)
    version = version.removeprefix("v")
    name = f"pocketbase_{version}_{system}_{arch}.zip"
    if name not in CHECKSUMS:
        raise ValueError("This PocketBase version has no pinned checksum.")
    url = f"https://github.com/pocketbase/pocketbase/releases/download/v{version}/{name}"
    return Release(url, binary, version, CHECKSUMS[name])


def _extract(archive_path: Path, binary: Path) -> None:
    with zipfile.ZipFile(archive_path) as archive:
        matches = [item for item in archive.infolist() if item.filename == binary.name]
        if len(matches) != 1:
            raise ValueError("Expected exactly one PocketBase executable at the archive root.")
        member = matches[0]
        if (not 0 < member.file_size <= _MAX_BINARY
                or stat.S_IFMT(member.external_attr >> 16) not in (0, stat.S_IFREG)):
            raise ValueError("Invalid PocketBase executable in archive.")
        require_space(binary.parent, member.file_size)
        with archive.open(member) as source, binary.open("xb") as target:
            shutil.copyfileobj(source, target, 1024 * 1024)
            if target.tell() != member.file_size:
                raise ValueError("Incomplete PocketBase executable.")
            target.flush()
            os.fsync(target.fileno())
    if binary.name == "pocketbase":
        binary.chmod(0o755)


def install_archive(asset: Release, destination: Path, chunks, *, length=None, progress=None,
                    verify=None, check=lambda: None) -> Path:
    """Verify the entire archive before parsing it and publish only a checked binary."""
    total = int(length) if length is not None else 0
    if length is not None and not 0 < total <= _MAX_ARCHIVE:
        raise ValueError("Invalid PocketBase archive size.")
    destination.mkdir(parents=True, mode=0o700, exist_ok=True)
    target = destination / asset.binary
    if target.is_symlink() or (target.exists() and not target.is_file()):
        raise ValueError("The PocketBase destination must be a regular file.")
    require_space(destination, total)
    with tempfile.TemporaryDirectory(dir=destination, prefix=".pocketbase-") as directory:
        archive = Path(directory) / "release.zip"
        digest = hashlib.sha256()
        received = 0
        with archive.open("xb") as output:
            for chunk in chunks:
                check()
                received += len(chunk)
                if received > (total or _MAX_ARCHIVE):
                    raise ValueError("PocketBase download exceeds the expected size.")
                output.write(chunk)
                digest.update(chunk)
                if progress:
                    progress(received, total)
        check()
        if total and received != total:
            raise ValueError("Incomplete PocketBase download.")
        if digest.hexdigest() != asset.sha256:
            raise ValueError("PocketBase archive checksum mismatch.")
        staged = Path(directory) / asset.binary
        _extract(archive, staged)
        if verify:
            verify(staged, expected_version=asset.version)
        check()
        staged.replace(target)
    return target
