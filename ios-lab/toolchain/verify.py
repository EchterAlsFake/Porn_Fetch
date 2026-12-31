"""Verify staged Python files and native framework links in an app or IPA."""

import argparse
import hashlib
import json
import zipfile
from contextlib import ExitStack
from pathlib import Path


def read_manifest(manifest):
    if not manifest.is_file():
        raise ValueError(f"Missing {manifest}. Keep dependencies.json beside the app or pass --manifest.")
    try:
        data = json.loads(manifest.read_text())
    except json.JSONDecodeError as error:
        raise ValueError(f"Invalid JSON in {manifest}. {error}") from None
    if not isinstance(data, dict) or not isinstance(data.get("files"), dict):
        raise TypeError(f"Expected a dependency file inventory in {manifest}. Use the matching dependencies.json.")
    return data


def check_packages(files, read, manifest):
    inventory = read_manifest(manifest)["files"]
    for path, digest in inventory.items():
        name = f"packages/{path}"
        if name not in files:
            raise ValueError(f"Missing staged iOS dependency file: {name}")
        data = read(name)
        if digest is None:
            module = path.split(".", 1)[0].replace("/", ".")
            target = f"Frameworks/{module}.framework/{module}"
            if data.decode().strip() != target or target not in files or not read(target):
                raise ValueError(f"Broken iOS framework link: {name}")
        elif hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f"Modified staged iOS dependency file: {name}")
    for name in files:
        if name.startswith("packages/") and name.endswith(".dist-info/METADATA"):
            relative = name.removeprefix("packages/")
            if relative not in inventory and not relative.lower().startswith(("pyside6-", "shiboken6-")):
                raise ValueError(f"Unexpected iOS distribution metadata: {name}")


def check_app(path: Path, manifest: Path | None = None, extra_check=None) -> None:
    if not path.exists():
        raise ValueError(f"Cannot find {path}. Unzip the build artifact and pass the .ipa file or .app directory.")
    with ExitStack() as stack:
        if path.is_dir():
            files = {p.relative_to(path).as_posix() for p in path.rglob("*") if p.is_file()}

            def read(name):
                return (path / name).read_bytes()
        else:
            archive = stack.enter_context(zipfile.ZipFile(path))
            entries = [entry.filename for entry in archive.infolist() if not entry.is_dir()]
            roots = [name.removesuffix("Info.plist") for name in entries
                     if len(name.split("/")) == 3 and name.startswith("Payload/")
                     and name.endswith(".app/Info.plist")]
            if len(roots) != 1 or len(entries) != len(set(entries)):
                raise ValueError("Expected one application without duplicate IPA entries")
            root = roots[0]
            files = {name.removeprefix(root) for name in entries if name.startswith(root)}

            def read(name):
                return archive.read(root + name)

        if "Info.plist" not in files:
            raise ValueError(f"Expected an iOS application with an Info.plist at {path}")
        if extra_check:
            extra_check(files, read)
        if manifest is not None:
            check_packages(files, read, manifest)
    print(f"Verified iOS Python dependencies in {path}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("app", type=Path, help="Built .app directory or packaged .ipa")
    parser.add_argument("--manifest", type=Path, required=True)
    args = parser.parse_args()
    check_app(args.app, args.manifest)
