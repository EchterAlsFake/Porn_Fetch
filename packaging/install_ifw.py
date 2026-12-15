"""Install pinned Qt Installer Framework build tools for CI."""

from __future__ import annotations

import argparse
import hashlib
import shutil
import sys
import tempfile
import urllib.request
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import build_output  # noqa: E402

IFW_ARCHIVES = {
    "linux": (
        "https://download.qt.io/online/qtsdkrepository/linux_x64/ifw/tools_ifw_411/"
        "qt.tools.ifw.411/4.11.1-0-202612021339ifw-linux-x64.7z",
        "99da2da1ea1ada93e2e7229007b78a5bb4b9015c0a2f17bf6aa72e957114e044",
    ),
    "windows": (
        "https://download.qt.io/online/qtsdkrepository/windows_x86/ifw/tools_ifw_411/"
        "qt.tools.ifw.411/4.11.1-0-202612021339ifw-win-x64.7z",
        "f97a2911755d0d7022e12b1e87eafa130e4a22ab3bacbc49d47b314e89983b6f",
    ),
    "macos": (
        "https://download.qt.io/online/qtsdkrepository/mac_x64/ifw/tools_ifw_411/"
        "qt.tools.ifw.411/4.11.1-0-202612021339ifw-mac-universal.7z",
        "b8c83e3acd09e17567f0e69bdcfb2b581e0269884e601c76160543124044c750",
    ),
}


def _extractor() -> str:
    found = shutil.which("7z") or shutil.which("7zz")
    if found:
        return found
    if sys.platform == "win32":
        windows_7z = Path("C:/Program Files/7-Zip/7z.exe")
        if windows_7z.is_file():
            return str(windows_7z)
    raise RuntimeError("7z is required to extract Qt Installer Framework")


def install(platform: str, destination: Path, archive: Path | None = None) -> Path:
    url, expected_hash = IFW_ARCHIVES[platform]
    destination.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory() as temporary:
        download = Path(temporary) / "ifw.7z"
        if archive is not None:
            shutil.copyfile(archive, download)
        else:
            with urllib.request.urlopen(url, timeout=60) as response, download.open("wb") as output:
                shutil.copyfileobj(response, output)

        with download.open("rb") as source:
            actual_hash = hashlib.file_digest(source, "sha256").hexdigest()
        if actual_hash != expected_hash:
            raise ValueError(f"Qt IFW archive hash mismatch for {platform}: {actual_hash}")

        build_output.run([_extractor(), "x", "-y", f"-o{destination}", str(download)], label="Extract Qt IFW")

    suffix = ".exe" if platform == "windows" else ""
    binarycreator = destination / "bin" / f"binarycreator{suffix}"
    repogen = destination / "bin" / f"repogen{suffix}"
    installerbase = destination / "bin" / f"installerbase{suffix}"
    if not all(tool.is_file() for tool in (binarycreator, repogen, installerbase)):
        raise FileNotFoundError("Qt IFW archive did not contain binarycreator, repogen, and installerbase")
    if platform != "windows":
        for tool in (binarycreator, repogen, installerbase):
            tool.chmod(tool.stat().st_mode | 0o111)
    return binarycreator.parent.resolve()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--platform", choices=IFW_ARCHIVES, required=True)
    parser.add_argument("--dest", type=Path, required=True)
    parser.add_argument("--archive", type=Path, help="Use a local archive, still verifying its pinned hash")
    build_output.add_arguments(parser)
    args = parser.parse_args()
    build_output.configure(args)
    print(install(args.platform, args.dest, args.archive))


if __name__ == "__main__":
    main()
