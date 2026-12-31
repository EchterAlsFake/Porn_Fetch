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
SIMULATOR = "arm64-apple-ios-simulator"
QT_DISTRIBUTIONS = {"pyside6", "pyside6-addons", "pyside6-essentials", "shiboken6"}


def normalize(name):
    return re.sub("[-_.]+", "-", name).lower()


def relative(value):
    if not isinstance(value, str) or not value.strip() or "\\" in value or re.match(r"^[A-Za-z]:", value):
        raise ValueError(f"Use a relative path with forward slashes inside the project, got {value!r}.")
    path = Path(value)
    if path.is_absolute() or ".." in path.parts or any(p.startswith(".") for p in path.parts):
        raise ValueError(f"Choose a path inside the project for {value!r}.")
    return path


def project_recipes(root, settings):
    if not isinstance(settings, dict):
        raise TypeError("Declare each recipe in a [tool.pyside6-ios.recipes.NAME] table.")
    result = {}
    for key, item in settings.items():
        name = normalize(key)
        if name in RECIPES or name in result or not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", name):
            raise ValueError(f"Invalid or duplicate recipe name {name!r}.")
        if not isinstance(item, dict) or not item.get("binary"):
            raise ValueError(f"Set binary in [tool.pyside6-ios.recipes.{key}] to the extension's .so path.")
        if not isinstance(item.get("c-sources", []), list):
            raise TypeError(f"Set c-sources to a list of .c files for {name}.")
        script = root / relative(item["script"]) if "script" in item else None
        files = [relative(f) for f in item.get("c-sources", [])]
        if bool(script) == bool(files) or any(f.suffix != ".c" for f in files):
            raise ValueError(f"Choose either a script or a list of .c files in c-sources for {name}.")
        module = item.get("module", name.replace("-", "_"))
        binary = relative(item["binary"])
        if (
            not isinstance(module, str)
            or not module.isidentifier()
            or script
            and (not script.is_file() or not script.resolve().is_relative_to(root))
        ):
            raise ValueError(f"Check the Python module and recipe script for {name}.")
        if binary.suffix != ".so" or len(binary.parts) > 1 and binary.parts[0] != module:
            raise ValueError(f"Recipe for {name} needs a .so file at the top level or under {module}/.")
        result[name] = {
            "script": script,
            "module": module,
            "source": relative(item.get("source", ".")),
            "binary": str(binary),
            "files": files,
        }
    return result


def string_list(value, field):
    if not isinstance(value, list) or any(not isinstance(v, str) or not v.strip() for v in value):
        raise ValueError(f"{field} in pyproject.toml must be a list of non-empty strings.")
    return value


def selected_requirements(project, options):
    requirements = string_list(project.get("dependencies", []), "[project] dependencies").copy()
    groups = project.get("optional-dependencies", {})
    if not isinstance(groups, dict):
        raise TypeError("Use a [project.optional-dependencies] table in pyproject.toml.")
    extras = dict.fromkeys(string_list(options.get("extras", []), "[tool.pyside6-ios] extras"))

    # Older projects put the bindings in gui. Include the whole group when relying on it.
    def has_pyside(items):
        return any(re.match(r"^\s*pyside6(?![\w.-])", req, re.IGNORECASE) for req in items)

    if not has_pyside(requirements) and has_pyside(string_list(groups.get("gui", []), "gui")):
        extras["gui"] = None
    for extra in extras:
        if extra not in groups:
            raise ValueError(
                f"Unknown extra {extra!r}. Check [project.optional-dependencies] and "
                "extras in [tool.pyside6-ios]."
            )
        requirements.extend(string_list(groups[extra], f"[project.optional-dependencies] {extra}"))
    return [req.strip() for req in requirements]


def project_inputs(repo):
    config = tomllib.loads((repo / "pyproject.toml").read_text())
    options = config.get("tool", {}).get("pyside6-ios", {})
    requirements = selected_requirements(config["project"], options)
    exclude = QT_DISTRIBUTIONS.union(map(normalize, options.get("exclude", [])))
    result = []
    for req in requirements:
        match = re.match(r"[\w.-]+", req)
        if not match or "\n" in req or "\r" in req:
            raise ValueError("Use one package requirement per dependency in pyproject.toml.")
        if normalize(match[0]) not in exclude:
            result.append(req)
    return result


def resolve(repo, work, target=TARGET, *, version_file=None):
    # Embedded builds can keep a separate iOS runtime pin and share app requirements.
    version = (version_file or repo / ".python-version").read_text().strip()
    if tuple(map(int, version.split("."))) != sys.version_info[:3]:
        raise ValueError(f"Run iOS staging with the project Python {version}")
    if sys.version_info[:2] != (3, 15):
        raise ValueError("This device toolchain requires the CPython 3.15 ABI")
    inputs = work / "ios.in"
    requirements = project_inputs(repo)
    if not requirements:
        (work / "pylock.ios.toml").write_text(
            'lock-version = "1.0"\ncreated-by = "pyside6-ios"\npackages = []\n'
        )
        return []
    inputs.write_text("\n".join(requirements) + "\n")
    lock = work / "pylock.ios.toml"
    subprocess.run(
        [
            "uv",
            "pip",
            "compile",
            "--upgrade",
            "--python",
            sys.executable,
            "--python-platform",
            target,
            "--python-version",
            version,
            "--format",
            "pylock.toml",
            "--no-header",
            "--quiet",
            str(inputs),
            "-o",
            str(lock),
        ],
        check=True,
    )
    return tomllib.loads(lock.read_text()).get("packages", [])


def split(packages, *, target=TARGET, recipes=None, report=None):
    wheels, sources, missing, inventory = [], {}, [], []
    suffix = "_arm64_iphonesimulator.whl" if target == SIMULATOR else "_arm64_iphoneos.whl"
    for package in packages:
        name, version = package["name"], package["version"]
        matches = [w for w in package.get("wheels", []) if w["url"].endswith(("-any.whl", suffix))]
        if matches:
            hashes = "".join(f" --hash=sha256:{w['hashes']['sha256']}" for w in matches)
            wheels.append(f"{name}=={version}{hashes}")
            method = "native wheel" if any(w["url"].endswith(suffix) for w in matches) else "pure wheel"
        elif target == TARGET and (name in RECIPES or name in (recipes or {})) and "sdist" in package:
            sources[name] = package
            method = "built-in recipe" if name in RECIPES else "project recipe"
        else:
            missing.append(f"{name}=={version}")
            method = "unsupported"
        inventory.append({"name": name, "version": version, "method": method})
    if report:
        report.write_text(json.dumps({"target": target, "packages": inventory}, indent=2) + "\n")
    if missing:
        advice = ("Try the device target. Source recipes currently build for iPhones only."
                  if target == SIMULATOR else "Choose a version with an iOS wheel or add a project recipe.")
        raise ValueError(f"No wheel or recipe for {target} with {', '.join(missing)}. {advice}")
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
    for binary in host.rglob("*"):
        if not binary.is_file() or not re.search(r"\.(?:so(?:\.[0-9.]+)?|dylib|pyd|dll)$", binary.name):
            continue
        destination = test / binary.relative_to(host)
        destination.parent.mkdir(exist_ok=True, parents=True)
        shutil.copy2(binary, destination)
    if code:
        smoke_file = work / "smoke.py"
        smoke_file.write_text(code)
        script = "import sys, runpy; sys.path.insert(0, sys.argv[1]); runpy.run_path(sys.argv[2], run_name='__main__')"
        subprocess.run([sys.executable, "-I", "-S", "-B", "-c", script, str(test), str(smoke_file)],
                       cwd=work, check=True)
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


def stage(project, work, *, smoke_code="", patch=None, kit=None, cache=None,
          target=TARGET, recipes=None, report=None, version_file=None):
    if recipes is None:
        settings = tomllib.loads((project / "pyproject.toml").read_text()).get("tool", {}).get("pyside6-ios", {})
        recipes = project_recipes(project, settings.get("recipes", {}))
    packages = resolve(project, work, target, version_file=version_file)
    selection = split(packages, target=target, recipes=recipes, report=report)
    return install(work, packages, selection, target=target, recipes=recipes, smoke_code=smoke_code,
                   patch=patch, kit=kit, cache=cache)


def install(work, packages, selection, *, target, recipes, smoke_code, kit, cache, patch=None):
    versions = {p["name"]: p["version"] for p in packages}
    wheels, sources = selection
    requirements = work / "wheels.txt"
    requirements.write_text("\n".join(wheels) + "\n")
    vendor = work / "vendor"
    vendor.mkdir()
    if wheels:
        subprocess.run(["uv", "pip", "install", "--quiet", "--python", sys.executable, "--python-platform", target, "--python-version", sys.version.split()[0],
                    "--no-deps", "--require-hashes", "--only-binary=:all:", "--link-mode", "copy",
                    "--target", str(vendor), "-r", str(requirements)], check=True)
    shutil.rmtree(vendor / "bin", ignore_errors=True)
    (vendor / ".lock").unlink(missing_ok=True)
    trees = fetch_sources(work, sources, vendor, recipes)
    check_versions(vendor, versions)
    if patch:
        patch(vendor)
    host = work / "host"
    if smoke_code:
        host = smoke(vendor, work, versions, sources, smoke_code)
    elif kit and {"cryptography", "curl-cffi"} & trees.keys():
        # Only the CFFI generator is needed on the build host.
        build_deps = [f"{n}=={versions[n]}" if n in versions else n for n in ("cffi", "pycparser")]
        subprocess.run(["uv", "pip", "install", "--no-deps", "--link-mode", "copy", "--target", str(host),
                        "--python", sys.executable, *build_deps], check=True)
    if kit:
        framework = kit / "runtime/Python.xcframework"
        header = (framework / "ios-arm64/Python.framework/Headers/patchlevel.h").read_text()
        version = re.search(r'^#define\s+PY_VERSION\s+"([^"]+)"', header, re.MULTILINE)
        if not version or version[1] != sys.version.split()[0]:
            raise ValueError("Embedded Python and staging interpreter versions differ")
        build_extensions(work, trees, vendor, host, cache, framework, recipes)
        verify_native(kit, vendor, target)
    return versions


def verify_native(kit, vendor, target=TARGET):
    inspector = runpy.run_path(str(kit / "helpers/PySide6-to-iOS/scripts/inspect-ios.py"))
    for binary in vendor.rglob("*.so"):
        records = list(inspector["native_records"](binary.read_bytes(), str(binary)))
        inspector["validate"](records, "ios_arm64_simulator" if target == SIMULATOR else "ios_arm64", 15 << 16)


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
