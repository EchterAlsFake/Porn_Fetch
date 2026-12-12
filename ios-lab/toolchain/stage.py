"""Resolve an app's Python dependencies for iOS devices and stage a clean vendor directory."""
import argparse
import hashlib
import json
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
import tomllib
from importlib.metadata import distributions
from pathlib import Path

if __package__:
    from .native_build import RECIPES, build_extensions, fetch_sources
else:
    from native_build import RECIPES, build_extensions, fetch_sources

TARGET = "arm64-apple-ios"


def normalize(name):
    return re.sub("[-_.]+", "-", name).lower()


def project_inputs(repo):
    config = tomllib.loads((repo / "pyproject.toml").read_text())
    project = config["project"]
    options = config.get("tool", {}).get("pyside6-ios", {})
    requirements = list(project.get("dependencies", []))
    for extra in options.get("extras", []):
        requirements.extend(project["optional-dependencies"][extra])
    exclude = {"pyside6", "shiboken6", *map(normalize, options.get("exclude", []))}
    return [req for req in requirements if normalize(re.match(r"[\w.-]+", req)[0]) not in exclude]


def resolve(repo, work):
    version = (repo / ".python-version").read_text().strip()
    if tuple(map(int, version.split("."))) != sys.version_info[:3]:
        raise ValueError(f"Run iOS staging with the project Python {version}")
    if sys.version_info[:2] != (3, 15):
        raise ValueError("This device toolchain requires the CPython 3.15 ABI")
    inputs = work / "ios.in"
    requirements = project_inputs(repo)
    if not requirements:
        (work / "pylock.ios.toml").write_text('lock-version = "1.0"\ncreated-by = "pyside6-ios"\npackages = []\n')
        return []
    inputs.write_text("\n".join(requirements) + "\n")
    lock = work / "pylock.ios.toml"
    subprocess.run(["uv", "pip", "compile", "--upgrade", "--python", sys.executable, "--python-platform", TARGET,
                    "--python-version", version, "--format", "pylock.toml", "--no-header",
                    "--quiet", str(inputs), "-o", str(lock)], check=True)
    return tomllib.loads(lock.read_text()).get("packages", [])


def split(packages):
    wheels, sources = [], {}
    for package in packages:
        name, version = package["name"], package["version"]
        # uv filters wheel tags for the target. Avoid universal fallbacks to
        # macOS binaries or a source build using the host compiler.
        hashes = [w["hashes"]["sha256"] for w in package.get("wheels", [])
                  if w["url"].endswith(("-any.whl", "_arm64_iphoneos.whl"))]
        if hashes:
            wheels.append(f"{name}=={version}" + "".join(f" --hash=sha256:{h}" for h in hashes))
        elif name in RECIPES and "sdist" in package:
            sources[name] = package
        else:
            raise ValueError(f"No iPhone wheel or native recipe for {name}=={version}")
    return wheels, sources


def check_versions(vendor, expected):
    actual = {}
    for dist in distributions(path=[str(vendor)]):
        name = normalize(dist.name)
        if name in actual:
            raise ValueError(f"Duplicate iOS distribution: {name}")
        actual[name] = dist.version
    if actual != expected:
        errors = [f"{n}: expected {expected.get(n)}, found {actual.get(n)}"
                  for n in sorted(actual.keys() | expected.keys()) if actual.get(n) != expected.get(n)]
        raise ValueError("iOS dependency mismatch: " + ", ".join(errors))


def smoke(vendor, work, versions, sources, code):
    # Test the staged Python files with host binaries only in a disposable copy.
    # -I -S prevents a globally installed provider from hiding a broken bundle.
    host = work / "host"
    native = set(sources)
    native.update(normalize(d.name) for d in distributions(path=[str(vendor)])
                  if "Root-Is-Purelib: false" in (d.read_text("WHEEL") or ""))
    if "cryptography" in native or "curl-cffi" in native:
        # The host CFFI generator needs pycparser even if the device only imports the ABI.
        native.update(("cffi", "pycparser"))
    if native:
        subprocess.run(["uv", "pip", "install", "--no-deps", "--link-mode", "copy", "--target", str(host),
                    "--python", sys.executable, *[f"{n}=={versions[n]}" if n in versions else n for n in sorted(native)]], check=True)
    test = work / "imports"
    shutil.copytree(vendor, test, ignore=shutil.ignore_patterns("*.so", "*.dylib", "*.fwork"))
    for binary in host.rglob("*.so"):
        destination = test / binary.relative_to(host)
        destination.parent.mkdir(exist_ok=True, parents=True)
        shutil.copy2(binary, destination)
    if code:
        script = "import sys\nsys.path.insert(0, sys.argv[1])\n" + code
        subprocess.run([sys.executable, "-I", "-S", "-B", "-c", script, str(test)], cwd=work, check=True)
    return host


def manifest(vendor, versions):
    files = {}
    for path in vendor.rglob("*"):
        if not path.is_file():
            continue
        name = path.relative_to(vendor).as_posix()
        if path.suffix == ".so":
            files[name[:-3] + ".fwork"] = None
        else:
            files[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    return {"python": sys.version.split()[0], "packages": versions, "files": files}


def stage(project, work, *, smoke_code="", patch=None, kit=None, cache=None):
    packages = resolve(project, work)
    versions = {p["name"]: p["version"] for p in packages}
    wheels, sources = split(packages)
    requirements = work / "wheels.txt"
    requirements.write_text("\n".join(wheels) + "\n")
    vendor = work / "vendor"
    vendor.mkdir()
    if wheels:
        subprocess.run(["uv", "pip", "install", "--python", sys.executable, "--python-platform", TARGET, "--python-version", sys.version.split()[0],
                    "--no-deps", "--require-hashes", "--only-binary=:all:", "--link-mode", "copy",
                    "--target", str(vendor), "-r", str(requirements)], check=True)
    shutil.rmtree(vendor / "bin", ignore_errors=True)
    (vendor / ".lock").unlink(missing_ok=True)
    trees = fetch_sources(work, sources, vendor)
    check_versions(vendor, versions)
    if patch:
        patch(vendor)
    host = smoke(vendor, work, versions, sources, smoke_code)
    if kit:
        framework = kit / "runtime/Python.xcframework"
        header = (framework / "ios-arm64/Python.framework/Headers/patchlevel.h").read_text()
        version = re.search(r'^#define\s+PY_VERSION\s+"([^"]+)"', header, re.M)
        if not version or version[1] != sys.version.split()[0]:
            raise ValueError("Embedded Python and staging interpreter versions differ")
        build_extensions(work, trees, vendor, host, cache, framework)
        verify_native(kit, vendor)
    return versions


def verify_native(kit, vendor):
    inspector = runpy.run_path(str(kit / "helpers/PySide6-to-iOS/scripts/inspect-ios.py"))
    for binary in vendor.rglob("*.so"):
        records = list(inspector["native_records"](binary.read_bytes(), str(binary)))
        inspector["validate"](records, "ios_arm64", 15 << 16)


def finish(work, output, versions, **metadata):
    vendor = work / "vendor"
    report = {**manifest(vendor, versions), **metadata}
    destination = output / "vendor"
    if destination.exists():
        if not (output / "dependencies.json").exists():
            raise ValueError(f"Refusing to overwrite an unmanaged vendor directory: {destination}")
        shutil.rmtree(destination)
    vendor.rename(destination)
    (output / "dependencies.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    shutil.copy2(work / "pylock.ios.toml", output / "pylock.ios.toml")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, default=Path.cwd())
    parser.add_argument("--smoke", type=Path, help="Python file with offline imports to test on the host")
    parser.add_argument("--kit", type=Path, help="Directory prepared by kit.py")
    parser.add_argument("--output", type=Path, help="Directory for vendor, lock and file manifest")
    parser.add_argument("--check", action="store_true", help="Resolve and test without Xcode")
    args = parser.parse_args()
    if not args.check and not (args.output and args.kit):
        parser.error("Use --check or provide --output and --kit")
    output = args.output.resolve() if args.output else None
    if output:
        output.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=output) as temp:
        work = Path(temp)
        versions = stage(args.project.resolve(), work, smoke_code=args.smoke.read_text() if args.smoke else "",
                         kit=None if args.check else args.kit.resolve(),
                         cache=output / "native-cache" if output else None)
        if not args.check:
            finish(work, output, versions)
        print(f"Verified {len(versions)} iOS packages")
