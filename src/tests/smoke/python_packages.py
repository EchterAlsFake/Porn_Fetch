"""Verify the source archive and wheel produced by uv build before uploading them."""
import subprocess
import sys
import tarfile
import tomllib
import zipfile
from pathlib import Path


def check_packages(directory: Path) -> None:
    config = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))
    targets = config["tool"]["hatch"]["build"]["targets"]
    roots = {entry.strip("/") for entry in targets["sdist"]["include"]}
    source, = directory.glob("*.tar.gz")
    wheel, = directory.glob("*.whl")
    with tarfile.open(source) as archive:
        names = {member.name.split("/", 1)[1] for member in archive if member.isfile()}
    unexpected = {name.split("/", 1)[0] for name in names} - roots - {"PKG-INFO"}
    if unexpected:
        raise ValueError(f"Unexpected source archive entries: {sorted(unexpected)}")

    listing = subprocess.check_output(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", "src"])
    files = {path for path in listing.decode().split("\0") if path and Path(path).is_file()}
    if missing := files - names:
        raise ValueError(f"Missing source archive files: {sorted(missing)}")
    expected = {path for path in files if not path.startswith("src/tests/")}
    expected.update(targets["wheel"]["force-include"].values())
    with zipfile.ZipFile(wheel) as archive:
        packaged = {name for name in archive.namelist() if name.startswith("src/")}
    if packaged != expected:
        raise ValueError(f"Wheel contents differ from the runtime sources: {sorted(packaged ^ expected)}")


if __name__ == "__main__":
    check_packages(Path(sys.argv[1]))
