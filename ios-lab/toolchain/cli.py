"""Command line entry point for pyside6-ios."""

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import zipfile
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from . import apple, github, kit, project, stage, verify


def parser():
    cli = argparse.ArgumentParser(
        prog="pyside6-ios",
        description="Build a PySide6 app for iPhone or try it in Simulator.",
        epilog="No Mac? Run pyside6-ios init --github in your app folder, then pyside6-ios check.",
    )
    try:
        release = version("pyside6-ios-toolchain")
    except PackageNotFoundError:
        release = "source tree"
    cli.add_argument("--version", action="version", version="%(prog)s " + release)
    commands = cli.add_subparsers(dest="command", required=True, metavar="command")
    init = commands.add_parser("init", help="create a sample app or fill in missing project files")
    init.add_argument("folder", type=Path, nargs="?", default=Path.cwd())
    init.add_argument(
        "--github", action="store_true", help="add a manual GitHub Actions build for this repository"
    )
    init.add_argument("--bundle-id", help="identifier for a new project, e.g. com.example.Hello")
    commands.add_parser("doctor", help="check this computer's Python, uv and Xcode setup")
    for cmd, help_text in [
        ("check", "resolve dependencies and check compatibility without Xcode"),
        ("github", "build on GitHub and download the result with GitHub CLI"),
        ("build", "compile and verify an .app with Xcode"),
        ("run", "build and launch in an Apple Silicon iPhone simulator"),
        ("package", "build, verify and package a device IPA for re-signing"),
    ]:
        sub = commands.add_parser(cmd, help=help_text, description=help_text[0].upper() + help_text[1:])
        folder = sub.add_mutually_exclusive_group()
        folder.add_argument("folder", type=Path, nargs="?", help="app directory (default is here)")
        folder.add_argument("--project", type=Path, help="another way to specify the app directory")
        if cmd == "github":
            sub.epilog = (
                "Run gh auth login, then push your app and .github/workflows/iphone.yml to GitHub. "
                "Builds the current branch on origin. Downloads go to dist/github/."
            )
            sub.add_argument(
                "--simulator", action="store_true", help="download a startup screenshot instead of an IPA"
            )
            continue
        sub.add_argument(
            "--smoke",
            type=Path,
            help="run a trusted Python test file with the staged packages on this computer",
        )
        if cmd in ("check", "build"):
            sub.add_argument("--simulator", action="store_true", help="target the ARM64 iOS simulator")
        if cmd == "run":
            sub.add_argument("--device", help="simulator name or UDID")
            sub.add_argument(
                "--expect-file", help="require a file written by the app in its Documents folder"
            )
    check = commands.add_parser("verify", help="compare a built .app or .ipa with its dependency manifest")
    check.add_argument("app", type=Path)
    check.add_argument("--manifest", type=Path, help="defaults to dependencies.json beside the app or IPA")
    return cli


def doctor():
    print(f"Python {sys.version.split()[0]} (kit needs {project.PYTHON})", flush=True)
    subprocess.run(["uv", "--version"], check=True)
    if sys.version.split()[0] != project.PYTHON:
        raise ValueError(f"Reinstall this tool with --python {project.PYTHON}.")
    if sys.platform != "darwin":
        print(
            "Ready for init, check and verify. Run pyside6-ios init --github to build with GitHub Actions."
        )
        if not shutil.which("gh"):
            print(
                "For terminal builds, install GitHub CLI and run gh auth login. The web workflow also works."
            )
        return
    apple.require_mac()
    subprocess.run(["xcodebuild", "-version"], check=True)
    print("Ready to build for iPhone.")
    if not shutil.which("rustup"):
        print("Install Rust via rustup if you use cryptography.")


def show_report(report):
    if not report.is_file():
        return
    for package in json.loads(report.read_text())["packages"]:
        print(f"  {package['name']} {package['version']}  ·  {package['method']}")
    print(f"Compatibility report saved to {report}", flush=True)


def check_result(app, count, simulator, missing):
    if count:
        print(f"Checked {count} extra package{'s' if count != 1 else ''}.")
    else:
        print("Qt is included. No extra packages were selected.")
    if missing:
        print("Review the missing imports above before building.")
        return
    folder = "" if app.root == Path.cwd().resolve() else f' "{app.root}"'
    if (github.repository(app.root) / github.WORKFLOW).is_file():
        command = "pyside6-ios github" + (" --simulator" if simulator else "") + folder
        print(f"Push your changes, then run {command} or open Actions → iPhone → Run workflow.")
    elif sys.platform == "darwin":
        print(f"Run pyside6-ios {'run' if simulator else 'package'}{folder} on this Mac.")
    else:
        print(f"Run pyside6-ios init --github{folder} to build without a Mac.")


def execute(args):
    if args.command == "init":
        project.initialize(args.folder.resolve(), args.bundle_id, args.github)
        return
    if args.command == "doctor":
        doctor()
        return
    if args.command == "verify":
        verify.check_app(args.app, args.manifest or args.app.parent / "dependencies.json")
        return
    app = project.Project((args.folder or args.project or Path.cwd()).resolve())
    simulator = args.command == "run" or getattr(args, "simulator", False)
    if args.command == "github":
        with tempfile.TemporaryDirectory(prefix="pyside6-ios-") as tmp:
            app.copy_app(Path(tmp) / "payload")
        github.dispatch(app, simulator)
        return
    target = "ios_arm64_simulator" if simulator else "ios_arm64"
    output = app.root / "dist"
    if simulator:
        output /= "simulator"
    checking = args.command == "check"
    if not checking:
        apple.require_mac()
    state = app.root / ".pyside6-ios"
    if state.resolve() != state or output.resolve() != output:
        raise ValueError("Keep .pyside6-ios and dist inside the project, without symbolic links.")
    state.mkdir(exist_ok=True)
    report = state / ("simulator.json" if simulator else "device.json")
    smoke = ""
    if args.smoke:
        local = args.smoke.resolve()
        inside = (app.root / args.smoke).resolve()
        if local != inside and local.is_file() and inside.is_file():
            raise ValueError(
                f"Found two smoke tests, {local} and {inside}. "
                f'Choose the trusted file explicitly, for example --smoke "{inside}".'
            )
        smoke_path = inside if inside.is_file() else local
        if not smoke_path.is_file():
            raise ValueError(f"Cannot find smoke test {args.smoke}. Pass a Python file to --smoke.")
        print(f"Using host smoke test {smoke_path}", flush=True)
        smoke = smoke_path.read_text()
    platform_name = "iPhone Simulator" if simulator else "iPhone"
    print(f"{app.title}  ·  Python {app.python}  ·  PySide6 {app.qt}  ·  {platform_name}", flush=True)
    with tempfile.TemporaryDirectory(prefix="pyside6-ios-") as tmp:
        work = Path(tmp)
        payload = work / "payload"
        modules = app.copy_app(payload)
        platform = stage.SIMULATOR if simulator else stage.TARGET
        print("Checking the latest compatible dependencies…", flush=True)
        report.unlink(missing_ok=True)
        try:
            packages = stage.resolve(app.root, work, platform)
            selection = stage.split(packages, target=platform, recipes=app.recipes, report=report)
        finally:
            show_report(report)
        env = None
        if not checking:
            if "cryptography" in selection[1] and not shutil.which("rustup"):
                raise ValueError("Install Rust via rustup to build cryptography for iPhone.")
            print("Preparing the verified Python and Qt downloads…", flush=True)
            env = kit.prepare(work / "kit", app.root, target=target, qt=app.qt)
        versions = stage.install(
            work,
            packages,
            selection,
            target=platform,
            recipes=app.recipes,
            smoke_code=smoke,
            kit=work / "kit" if env else None,
            cache=state / "native-cache",
        )
        if smoke:
            print("Host smoke test passed.")
        missing = app.missing_imports(payload, work / "vendor")
        if missing:
            print(
                f"Warning — {app.entry} imports {', '.join(missing)}. These names are missing from the app. "
                "Check [project] dependencies and [tool.pyside6-ios] include in pyproject.toml."
            )
        if checking:
            check_result(app, len(versions), simulator, missing)
            return
        manifest = work / "dependencies.json"
        inventory = stage.manifest(work / "vendor", versions)
        inventory.update(target=target, qt=app.qt, bundle=app.bundle)
        manifest.write_text(json.dumps(inventory, indent=2, sort_keys=True) + "\n")
        built = apple.build(app, work, payload, modules, env, target, manifest)
        output.mkdir(exist_ok=True, parents=True)
        if args.command == "package":
            result = apple.package(env, built, manifest, output)
        else:
            result = output / built.name
            if result.exists():
                if not (output / "dependencies.json").exists() or result.is_symlink():
                    raise ValueError(f"Move the existing {result} before building.")
                shutil.rmtree(result)
            subprocess.run(["ditto", built, result], check=True)
        for file in (manifest, work / "pylock.ios.toml"):
            shutil.copyfile(file, output / file.name)
        print(f"Built {result}", flush=True)
        if args.command == "package":
            print("Re-sign the IPA with your sideloader before installing it on an iPhone.")
        if args.command == "run":
            marker = stage.relative(args.expect_file) if args.expect_file else None
            apple.run_simulator(result, app.bundle, args.device, output / "screen.png", marker)


def main():
    cli = parser()
    if len(sys.argv) == 1:
        cli.print_help()
        return 0
    args = cli.parse_args()
    try:
        execute(args)
    except subprocess.CalledProcessError as error:
        print(
            f"Error running {Path(error.cmd[0]).name} (exit {error.returncode}). See the output above.",
            file=sys.stderr,
        )
        return 1
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        SyntaxError,
        zipfile.BadZipFile,
        subprocess.TimeoutExpired,
    ) as error:
        print(f"Error in {args.command} — {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        if args.command == "github":
            print(
                "Stopped waiting. A dispatched build can still be running. Check GitHub Actions.",
                file=sys.stderr,
            )
        else:
            print("Cancelled.", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
