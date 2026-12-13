"""Verified updates for standalone, frozen CLI builds."""

from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from collections.abc import Callable, Iterator
from pathlib import Path

import certifi
from platformdirs import user_cache_dir
from rich.filesize import decimal
from tuf.api.exceptions import DownloadHTTPError
from tuf.api.metadata import TargetFile
from tuf.ngclient import Updater
from tuf.ngclient.urllib3_fetcher import Urllib3Fetcher

from src.shared.release import release_time
from src.shared.update_channels import eligible_channels, validate_release, version_parts

from .terminal import make_download_progress, terminal_console

UPDATE_REPO_URL = "https://api.pornfetch.to/repo/cli"
REPOSITORY_URL = os.environ.get("PORNFETCH_CLI_UPDATE_REPO_URL", UPDATE_REPO_URL).rstrip("/") + "/"
ROOT_FILE = Path(__file__).with_name("update_root.json")
BUILD_FILE = Path(__file__).with_name("update_build.json")


class _ProgressFetcher(Urllib3Fetcher):
    on_chunk: Callable[[int], None] | None = None

    def _fetch(self, url: str) -> Iterator[bytes]:
        return self._track_chunks(super()._fetch(url))

    def _track_chunks(self, chunks: Iterator[bytes]) -> Iterator[bytes]:
        for chunk in chunks:
            if self.on_chunk is not None:
                self.on_chunk(len(chunk))
            yield chunk


def _download_update(updater: Updater, target: TargetFile, fetcher: _ProgressFetcher) -> Path:
    with make_download_progress(terminal_console(stderr=True)) as progress:
        task = progress.add_task("Downloading update", total=target.length, unit="bytes")
        fetcher.on_chunk = lambda size: progress.advance(task, size)
        try:
            return Path(updater.download_target(target))
        finally:
            fetcher.on_chunk = None


def target_name(system: str | None = None, machine: str | None = None) -> str:
    system = (system or platform.system()).lower()
    machine = (machine or platform.machine()).lower()
    if system == "darwin":
        system = "darwin"
    elif system not in {"linux", "windows"}:
        raise ValueError(f"No CLI update target for {system}/{machine}")
    aliases = {"x86_64": "amd64", "x64": "amd64", "aarch64": "arm64", "i386": "x86", "i686": "x86"}
    machine = aliases.get(machine, machine)
    if system == "linux" and machine == "x86":
        machine = "x32"
    allowed = {
        "linux": {"amd64", "arm64", "x32", "riscv64", "s390x", "ppc64le"},
        "windows": {"amd64", "arm64", "x86"},
        "darwin": {"amd64", "arm64"},
    }
    if machine not in allowed[system]:
        raise ValueError(f"No CLI update target for {system}/{machine}")
    return f"{system}/{machine}.zip"



def _installation_path() -> Path:
    if not getattr(sys, "frozen", False):
        raise RuntimeError("Source and package-manager installations must be updated with their original installer")
    executable = Path(sys.executable).resolve()
    restricted = ("/usr/", "/bin/", "/sbin/", "/opt/", "/Applications/", "/System/")
    if sys.platform == "win32":
        program_files = [os.environ.get("ProgramFiles", "C:\\Program Files"), os.environ.get("ProgramFiles(x86)", "C:\\Program Files (x86)")]
        if any(executable.is_relative_to(Path(directory).resolve()) for directory in program_files):
            raise RuntimeError("This installation is managed by an installer; update it with that installer")
    elif str(executable).startswith(restricted):
        raise RuntimeError("This installation is managed by the system; update it with the system package manager")
    if not os.access(executable.parent, os.W_OK):
        raise RuntimeError(f"The install directory is not writable: {executable.parent}")
    return executable


def _safe_name(name: str) -> str:
    if name in {"", ".", ".."} or Path(name).name != name or "/" in name or "\\" in name:
        raise ValueError(f"Unsafe update archive filename: {name}")
    return name


def _stage_bundle(archive: Path, destination: Path, expected_target: str, expected_version: str, executable: Path, expected_release: int | None = None, expected_channel: str | None = None) -> Path:
    with zipfile.ZipFile(archive) as bundle:
        names = bundle.namelist()
        if len(names) != len(set(names)) or "manifest.json" not in names:
            raise ValueError("Invalid CLI update archive")
        manifest = json.loads(bundle.read("manifest.json"))
        if expected_channel is not None and manifest.get("channel") != expected_channel:
            raise ValueError("CLI archive channel does not match signed metadata")
        if expected_release is not None and manifest.get("release_timestamp") != expected_release:
            raise ValueError("CLI archive release date does not match signed metadata")
        files = manifest.get("files")
        if (manifest.get("target") != expected_target or manifest.get("version") != expected_version
                or not isinstance(files, list) or set(names) != set(files) | {"manifest.json"}
                or manifest.get("executable") not in files):
            raise ValueError("CLI update archive does not match signed target metadata")
        if not all(isinstance(name, str) and _safe_name(name) for name in files):
            raise ValueError("Invalid CLI update archive filenames")
        new_dir = destination / "new"
        new_dir.mkdir()
        install_files = []
        for name in files:
            item = bundle.getinfo(name)
            if item.is_dir() or (item.external_attr >> 16) & 0o170000 == 0o120000:
                raise ValueError("CLI update archive contains a directory or link")
            installed_name = executable.name if name == manifest["executable"] else name
            _safe_name(installed_name)
            if installed_name in install_files:
                raise ValueError("CLI update archive contains conflicting file names")
            install_files.append(installed_name)
            with bundle.open(item) as source, (new_dir / installed_name).open("wb") as output:
                shutil.copyfileobj(source, output)
            if name == manifest["executable"] and sys.platform != "win32":
                (new_dir / installed_name).chmod(0o755)
        plan = {"executable": executable.name, "files": install_files, "version": expected_version}
        plan_path = destination / "plan.json"
        plan_path.write_text(json.dumps(plan), encoding="utf-8")
        return plan_path


def _apply_update(stage: Path, executable: Path) -> int:
    plan = json.loads((stage / "plan.json").read_text(encoding="utf-8"))
    files = plan["files"]
    if not files or not all(isinstance(name, str) and _safe_name(name) for name in files):
        raise ValueError("Invalid staged update plan")
    if plan["executable"] != executable.name or stage.parent.resolve() != executable.parent.resolve():
        raise ValueError("Staged update does not match installation")

    backup = stage / "previous"
    backup.mkdir(exist_ok=True)
    installed: list[Path] = []
    moved: list[Path] = []
    deadline = time.monotonic() + 60
    try:
        for name in files:
            old = executable.parent / name
            new = stage / "new" / name
            if not new.is_file():
                raise FileNotFoundError(new)
            if old.exists():
                while True:
                    try:
                        os.replace(old, backup / name)
                        moved.append(old)
                        break
                    except PermissionError:
                        if time.monotonic() >= deadline:
                            raise
                        time.sleep(0.2)
            os.replace(new, old)
            installed.append(old)
        (stage / "result.txt").write_text(f"Installed {plan['version']}; previous files: {backup}\n", encoding="utf-8")
        return 0
    except Exception as exc:
        for path in reversed(installed):
            path.unlink(missing_ok=True)
        for path in reversed(moved):
            os.replace(backup / path.name, path)
        (stage / "result.txt").write_text(f"Update failed and was rolled back: {exc}\n", encoding="utf-8")
        return 1


def apply_from_helper(stage_arg: str, executable_arg: str) -> int:
    stage = Path(stage_arg).resolve()
    executable = Path(executable_arg).resolve()
    return _apply_update(stage, executable)


def run_self_update(*, check_only: bool, assume_yes: bool, on_staged: Callable[[], None] | None = None,
                    channel: str | None = None, pq_mode: str | None = None) -> int:
    try:
        from src.cli.settings import SettingsStore
        from src.shared.service_transport import ServiceFetcher
        settings = SettingsStore().load()
        if pq_mode is not None:
            settings = settings.overridden(pq_mode=pq_mode)
        build = json.loads(BUILD_FILE.read_text(encoding="utf-8"))
        current = build["version"]
        name = build.get("target") or target_name()
        selected = channel or settings.update_channel
        if getattr(sys, "frozen", False) and not (
            os.environ.get("SSL_CERT_FILE") or os.environ.get("SSL_CERT_DIR")
        ):
            os.environ["SSL_CERT_FILE"] = certifi.where()
        offers = []
        for feed in eligible_channels(selected):
            cache = Path(user_cache_dir("PornFetch")) / "cli-update" / feed
            metadata_dir, target_dir = cache / "metadata", cache / "targets"
            metadata_dir.mkdir(parents=True, exist_ok=True)
            target_dir.mkdir(parents=True, exist_ok=True)
            fetcher = ServiceFetcher(settings)
            repository = (REPOSITORY_URL + feed + "/" if REPOSITORY_URL == UPDATE_REPO_URL + "/"
                          else REPOSITORY_URL.replace("{channel}", feed))
            updater = Updater(
                metadata_dir=str(metadata_dir), metadata_base_url=repository + "metadata/",
                target_dir=str(target_dir), target_base_url=repository + "targets/",
                bootstrap=ROOT_FILE.read_bytes(), fetcher=fetcher,
            )
            try:
                target = updater.get_targetinfo(name)
            except DownloadHTTPError as error:
                if error.status_code == 404:
                    continue
                raise
            if target is not None:
                validate_release(target.custom or {}, feed)
                offers.append((target, updater, fetcher))
        if not offers:
            print(f"No signed CLI update is published for {name} on {selected}.")
            return 0
        target, updater, fetcher = max(offers, key=lambda item: (
            version_parts(item[0].custom["version"]), item[0].custom["channel"] == "stable"))
        latest = target.custom.get("version")
        if not isinstance(latest, str):
            raise ValueError("Signed CLI target has no version")
        if version_parts(latest) <= version_parts(current):
            print(f"No newer {selected} update is available (installed: {current}). Stable subscribers receive only newer Stable releases.")
            return 0
        print(f"Porn Fetch CLI {latest} {target.custom['channel'].title()} is available for {name} (installed: {current} {build.get('channel', 'stable').title()}).")
        print(f"Download size: {decimal(target.length)}")
        released = release_time(target.custom.get("release_timestamp"))
        if check_only:
            return 0
        executable = _installation_path()
        if not assume_yes:
            if not sys.stdin.isatty() or input("Download and install this signed update? [y/N] ").strip().lower() not in {"y", "yes"}:
                print("Update cancelled.")
                return 0
        archive = _download_update(updater, target, fetcher)
        stage = Path(tempfile.mkdtemp(prefix=".pornfetch-update-", dir=executable.parent))
        _stage_bundle(archive, stage, name, latest, executable, released, target.custom["channel"])
        helper = stage / ("pornfetch-update-helper.exe" if sys.platform == "win32" else "pornfetch-update-helper")
        shutil.copy2(executable, helper)
        if sys.platform != "win32":
            helper.chmod(0o755)
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0
        subprocess.Popen(
            [str(helper), "--apply-update", str(stage), str(executable)],
            cwd=str(stage),
            creationflags=flags,
            start_new_session=sys.platform != "win32",
            close_fds=True,
        )
        if on_staged is not None:
            on_staged()
        next_step = "Closing the CLI to finish installation." if on_staged else "Exit now; the helper will replace the CLI."
        print(f"Update staged. {next_step} Result: {stage / 'result.txt'}")
        return 0
    except Exception as exc:
        print(f"CLI update failed: {exc}", file=sys.stderr)
        if exc.__cause__ is not None:
            print(f"Cause: {exc.__cause__}", file=sys.stderr)
        return 1
