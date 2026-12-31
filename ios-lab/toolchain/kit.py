"""Prepare the published iOS Qt bindings and the project's matching CPython runtime."""
import argparse
import os
import subprocess
import sys
import tomllib
from pathlib import Path

if __package__:
    from .native_build import download, extract
else:
    from native_build import download, extract


# Trust anchors for executable build inputs. Never silently fall back to
# another Python release, simulator wheel or unverified deployment helper.
RUNTIMES = {"3.15.3": "0b397be1701f9a82169a0105fb726ec094b42cf0c8e8e53a0a23eb459481278e"}
MANIFESTS = {"6.12.1-ios15-cp315": "22fe2fcc55351c885d0584df6bc7272d900716ad74d29b80297469c094099703"}


def versions(repo, qt=None):
    python = (repo / ".python-version").read_text().strip()
    project = tomllib.loads((repo / "pyproject.toml").read_text())["project"]
    gui = project.get("dependencies", []) + project.get("optional-dependencies", {}).get("gui", [])
    if qt is None:
        qt, = [req.split("==")[1] for req in gui if req.lower().startswith("pyside6==")]
    abi = "cp" + "".join(python.split(".")[:2])
    tag = f"{qt}-ios15-{abi}"
    if tag not in MANIFESTS or python not in RUNTIMES:
        raise ValueError(f"Missing verified toolchain for {tag} / Python {python}. "
                         "Update iOS toolchain checksums and verify the corresponding device builds.")
    return python, qt, tag, abi


def prepare(root, project, *, target="ios_arm64", qt=None):
    python, qt, tag, abi = versions(project, qt)
    downloads = root / "downloads"
    wheels = root / "wheels"
    wheels.mkdir(exist_ok=True, parents=True)
    release = f"https://github.com/EchterAlsFake/PySide6-to-iOS/releases/download/{tag}"
    sums = downloads / "SHA256SUMS"
    download(f"{release}/SHA256SUMS", MANIFESTS[tag], sums)
    hashes = {line.split()[1]: line.split()[0] for line in sums.read_text().splitlines() if line.strip()}
    for package in ("pyside6", "shiboken6"):
        name = f"{package}-{qt}-{qt}-{abi}-{abi}-{target}.whl"
        download(f"{release}/{name}", hashes[name], wheels / name)
    scripts = downloads / "PySide6-to-iOS-build-scripts.tar.gz"
    download(f"{release}/{scripts.name}", hashes[scripts.name], scripts)
    extract(scripts, root / "helpers")
    runtime = downloads / f"python-{python}-iOS-XCframework.tar.gz"
    download(f"https://www.python.org/ftp/python/{python}/{runtime.name}", RUNTIMES[python], runtime)
    extract(runtime, root / "runtime")
    helpers = root / "helpers/PySide6-to-iOS/scripts"
    framework = root / "runtime/Python.xcframework"
    inspector = helpers / "inspect-ios.py"
    for command in ([inspector, "runtime", framework], [helpers / "check-ios-wheels.py", wheels]):
        subprocess.run([sys.executable, *command, "--target", target, "--max-ios", "15.0"], check=True)
    return {
        "IOS_PYTHON_XCFRAMEWORK": framework, "IOS_INSPECT_SCRIPT": inspector,
        "IOS_DEPLOY_VENV": root / "deploy-venv", "IOS_QT_VERSION": qt,
        "IOS_WORK_ROOT": root,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("--env-file", type=Path, help="Write shell exports for subsequent build steps")
    parser.add_argument("--project", type=Path, default=Path.cwd())
    args = parser.parse_args()
    env = prepare(args.work.resolve(), args.project.resolve())
    if args.env_file:
        import shlex
        args.env_file.write_text("".join(f"export {name}={shlex.quote(str(value))}\n" for name, value in env.items()))
    elif "GITHUB_ENV" in os.environ:
        with open(os.environ["GITHUB_ENV"], "a") as stream:
            for name, value in env.items():
                print(f"{name}={value}", file=stream)
    else:
        import shlex
        for name, value in env.items():
            print(f"export {name}={shlex.quote(str(value))}")
