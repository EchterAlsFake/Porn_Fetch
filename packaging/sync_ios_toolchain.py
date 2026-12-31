"""Refresh the standalone PySide6-to-iOS tools from a reviewed local checkout."""
import argparse
import shutil
from pathlib import Path

DESTINATION = Path(__file__).resolve().parents[1] / "ios-lab/toolchain"


def sync(source, check):
    files = {path.name: path for path in source.iterdir() if path.suffix in {".py", ".sh"}}
    if not {"stage.py", "kit.py", "native_build.py"} <= files.keys():
        raise ValueError(f"Expected the PySide6-to-iOS toolchain directory at {source}")
    # Match the runtime resources included in the published CLI wheel.
    scripts = source.parent / "scripts"
    files.update({
        "bundle-vendor.sh": scripts / "bundle-vendor.sh",
        "matrix-validation.json": scripts / "matrix-validation.json",
        "starter/main.py": scripts / "examples/hello/main.py",
        "starter/Main.qml": scripts / "examples/hello/Main.qml",
    })
    for path in files.values():
        if not path.is_file():
            raise ValueError(f"Missing toolchain file: {path}")
    for name, path in files.items():
        target = DESTINATION / name
        if check:
            if not target.is_file() or path.read_bytes() != target.read_bytes():
                raise ValueError(f"Out of sync: {target}")
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
    extra = {p.relative_to(DESTINATION).as_posix() for p in DESTINATION.rglob("*")
             if p.suffix in {".py", ".sh", ".json", ".qml"}} - files.keys()
    if extra:
        raise ValueError(f"Review obsolete toolchain files: {sorted(extra)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkout", type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    sync(args.checkout / "toolchain", args.check)
