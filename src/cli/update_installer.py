"""Stage verified standalone CLI bundles and recover interrupted replacements."""
from __future__ import annotations

import hashlib
import json
import ntpath
import os
import shutil
import stat
import sys
import time
import unicodedata
import zipfile
from pathlib import Path

from filelock import FileLock

from src.shared import update_cache
from src.shared.file_integrity import file_sha256
from src.shared.file_io import atomic_write
from src.shared.paths import data_dir
from src.shared.update_channels import version_parts
from src.shared.update_io import require_space

PREFIX = update_cache.CLI_PREFIX
HELPER = "pornfetch-update-helper.exe" if os.name == "nt" else "pornfetch-update-helper"
RETENTION = 7 * 24 * 60 * 60


def check_cancelled(cancel) -> None:
    if cancel is not None and cancel.is_set():
        raise InterruptedError("CLI update cancelled")


def _safe_name(name: str) -> str:
    if (not isinstance(name, str) or name in {"", ".", ".."} or "/" in name or "\\" in name
            or ntpath.isreserved(name) or not name.isprintable()):
        raise ValueError("Invalid update filename")
    return name


def _validate_names(files, executable: str) -> list[str]:
    if not isinstance(files, list) or not files or executable not in files:
        raise ValueError("Missing CLI executable in update")
    keys = {unicodedata.normalize("NFC", _safe_name(name)).casefold() for name in files}
    if len(keys) != len(files) or "manifest.json" in keys:
        raise ValueError("Conflicting update filenames")
    return files


def _directory(path: Path) -> None:
    if path.is_symlink() or path.is_junction() or not path.is_dir():
        raise ValueError("Expected a regular update directory")


def _size(path: Path) -> int | None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode) or path.is_junction():
        raise ValueError("Update requires regular files, without links or directories")
    return info.st_size


def _snapshot(path: Path, cancel=None) -> dict | None:
    if _size(path) is None:
        return None
    return {"sha256": file_sha256(path, cancel), "mode": stat.S_IMODE(path.stat().st_mode)}


def _write_json(path: Path, value: dict) -> None:
    atomic_write(path, json.dumps(value).encode(), durable=True)


def _read_json(path: Path, expected_digest: str | None = None) -> dict:
    size = _size(path)
    if not size or size > 1024 * 1024:
        raise ValueError("Missing or invalid update record")
    raw = path.read_bytes()
    if expected_digest is not None and hashlib.sha256(raw).hexdigest() != expected_digest:
        raise ValueError("Staged update plan changed")
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError("Invalid update record")
    return value


def _copy(source, destination: Path, cancel=None) -> None:
    with destination.open("xb") as output:
        while chunk := source.read(1024 * 1024):
            check_cancelled(cancel)
            output.write(chunk)
        output.flush()
        os.fsync(output.fileno())


def stage_bundle(archive: Path, destination: Path, expected_target: str, expected_version: str,
                 executable: Path, expected_release: int | None = None, expected_channel: str | None = None,
                 *, cancel=None) -> Path:
    check_cancelled(cancel)
    _directory(destination)
    if destination.parent.resolve() != executable.parent.resolve() or not _size(executable):
        raise ValueError("Update must be staged beside the installed CLI")
    with zipfile.ZipFile(archive) as bundle:
        names = bundle.namelist()
        if (len(names) != len(set(names)) or "manifest.json" not in names
                or bundle.getinfo("manifest.json").file_size > 1024 * 1024):
            raise ValueError("Invalid CLI update archive")
        for item in bundle.infolist():
            if item.is_dir() or stat.S_IFMT(item.external_attr >> 16) not in (0, stat.S_IFREG):
                raise ValueError("Update archive contains a non-file entry")
        manifest = json.loads(bundle.read("manifest.json"))
        if not isinstance(manifest, dict):
            raise ValueError("Invalid CLI update manifest")
        if expected_channel is not None and manifest.get("channel") != expected_channel:
            raise ValueError("CLI archive channel does not match signed metadata")
        if expected_release is not None and manifest.get("release_timestamp") != expected_release:
            raise ValueError("CLI archive release date does not match signed metadata")
        binary = _safe_name(manifest.get("executable"))
        files = _validate_names(manifest.get("files"), binary)
        if (manifest.get("target") != expected_target or manifest.get("version") != expected_version
                or set(names) != set(files) | {"manifest.json"} or not bundle.getinfo(binary).file_size):
            raise ValueError("CLI update archive does not match signed target metadata")
        installed = [executable.name if name == binary else name for name in files]
        _validate_names(installed, executable.name)
        parent = executable.parent
        backups = sum(_size(parent / name) or 0 for name in installed)
        expanded = sum(bundle.getinfo(name).file_size for name in files)
        require_space(destination, expanded + backups + executable.stat().st_size)
        new = destination / "new"
        new.mkdir()
        snapshots = {}
        for name, local in zip(files, installed, strict=True):
            check_cancelled(cancel)
            path = new / local
            with bundle.open(name) as source:
                _copy(source, path, cancel)
            if os.name != "nt":
                path.chmod(0o755 if name in {binary, "pocketbase"} else 0o644)
            snapshots[local] = _snapshot(path, cancel)
    # The executable is the last file committed, keeping the previous CLI runnable.
    installed.remove(executable.name)
    installed.append(executable.name)
    plan = destination / "plan.json"
    _write_json(plan, {"executable": executable.name, "version": expected_version, "files": installed,
                       "staged": snapshots, "original": _snapshot(executable, cancel)})
    return plan


def prepare_helper(stage: Path, executable: Path, cancel) -> str:
    helper = stage / HELPER
    with executable.open("rb") as source:
        _copy(source, helper, cancel)
    if os.name != "nt":
        helper.chmod(0o755)
    plan = stage / "plan.json"
    if file_sha256(helper, cancel) != _read_json(plan)["original"]["sha256"]:
        raise ValueError("The installed CLI changed during staging")
    return file_sha256(plan, cancel)


def _journal(executable: Path) -> Path:
    # Keep recovery authority in the user's data directory, outside the install folder.
    key = hashlib.sha256(os.fsencode(os.path.normcase(str(executable.parent.resolve())))).hexdigest()
    return data_dir() / "updates" / (key + ".json")


def _lock(journal: Path):
    journal.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    return FileLock(journal.with_suffix(".lock"), timeout=0, mode=0o600)


def _result(stage: Path, message: str, *, finished: bool) -> None:
    try:
        atomic_write(stage / "result.txt", (message + "\n").encode(), durable=True)
        if finished:
            atomic_write(stage / "complete", b"1")
    except OSError:
        print("Could not write the CLI update result.", file=sys.stderr)


def _rollback(stage: Path, journal: Path, record: dict) -> bool:
    """Only undo our replacements. A changed destination needs manual review."""
    failed = []
    for name in reversed(record["files"]):
        try:
            path = stage.parent / name
            old = record["previous"][name]
            current = _snapshot(path)
            if current == old:
                continue
            if current != record["staged"][name]:
                raise ValueError("Destination changed after installation")
            if old is None:
                path.unlink()
            else:
                saved = stage / "previous" / name
                if _snapshot(saved) != old:
                    raise ValueError("Backup changed")
                os.replace(saved, path)
        except (OSError, ValueError):
            failed.append(name)
    if failed:
        _result(stage, f"Rollback incomplete for {len(failed)} files. Keep the previous folder for recovery.",
                finished=False)
        return False
    journal.unlink()
    _result(stage, "Update failed. Previous files restored.", finished=True)
    return True


def recover_interrupted(executable: Path) -> str | None:
    """Finish an interrupted commit or resume a partial rollback before updating again."""
    journal = _journal(executable)
    if not journal.exists():
        return
    with _lock(journal):
        if not journal.exists():
            return
        record = _read_json(journal)
        stage = executable.parent / _safe_name(record["stage"])
        if not stage.name.startswith(PREFIX) or record["executable"] != executable.name:
            raise ValueError("Resolve the previous CLI update in this folder first")
        _directory(stage)
        _directory(stage / "previous")
        _validate_names(record["files"], executable.name)
        try:
            complete = all(_snapshot(stage.parent / name) == record["staged"][name] for name in record["files"])
        except (OSError, ValueError):
            complete = False
        if complete:
            journal.unlink()
            _result(stage, "Installation completed. Backups are in the previous folder.", finished=True)
            return "Verified the completed CLI update."
        if not _rollback(stage, journal, record):
            raise RuntimeError(f"Recovery incomplete. Check {stage.name}/result.txt beside the CLI.")
        return "Restored the previous CLI installation after an interrupted update."


def prune_stages(parent: Path) -> None:
    def finished(stage: Path) -> bool:
        marker = stage / "complete"
        return _size(marker) == 1 and marker.read_bytes() == b"1"

    update_cache.prune_stages(parent, PREFIX, age=RETENTION, complete=finished)


def _install(stage: Path, executable: Path, journal: Path, expected_digest: str) -> int:
    _directory(stage)
    _directory(stage / "new")
    if stage.parent.resolve() != executable.parent.resolve() or journal.exists():
        raise ValueError("Installation mismatch or pending recovery")
    plan_path = stage / "plan.json"
    plan = _read_json(plan_path, expected_digest)
    files = plan["files"]
    _validate_names(files, executable.name)
    version_parts(plan["version"])
    if plan["executable"] != executable.name or files[-1] != executable.name:
        raise ValueError("Staged update does not match installation")
    for name in files:
        snapshot = _snapshot(stage / "new" / name)
        if not snapshot or snapshot != plan["staged"][name]:
            raise ValueError("Staged update file changed")
    require_space(stage, sum(_size(stage.parent / name) or 0 for name in files))
    backup = stage / "previous"
    backup.mkdir()
    previous = {}
    for name in files:
        path = stage.parent / name
        previous[name] = _snapshot(path)
        if name == executable.name and previous[name] != plan["original"]:
            raise ValueError("The installed CLI changed during the update")
        if previous[name] is not None:
            with path.open("rb") as source:
                _copy(source, backup / name)
            shutil.copystat(path, backup / name)
            if _snapshot(backup / name) != previous[name]:
                raise ValueError("Could not verify the previous installation")
    record = dict(plan, previous=previous, stage=stage.name)
    _write_json(journal, record)
    try:
        for name in files:
            path = stage.parent / name
            if _snapshot(path) != previous[name]:
                raise ValueError("Installation changed during update")
            deadline = time.monotonic() + 60
            while True:
                try:
                    os.replace(stage / "new" / name, path)
                    break
                except PermissionError:
                    if os.name != "nt" or time.monotonic() >= deadline:
                        raise
                    time.sleep(0.2)
    except BaseException as error:
        _rollback(stage, journal, record)
        if not isinstance(error, Exception):
            raise
        return 1
    journal.unlink()
    _result(stage, f"Installed {plan['version']}. Backups are in the previous folder.", finished=True)
    return 0


def apply_update(stage: Path, executable: Path, expected_digest: str) -> int:
    journal = _journal(executable)
    with _lock(journal):
        return _install(stage, executable, journal, expected_digest)


def apply_from_helper(stage_arg: str, executable_arg: str, expected_digest: str) -> int:
    stage = Path(stage_arg).absolute()
    executable = Path(executable_arg).absolute()
    try:
        if (not getattr(sys, "frozen", False) or not stage.name.startswith(PREFIX)
                or not update_cache.tracked(stage)
                or Path(sys.executable).absolute() != stage / HELPER):
            raise ValueError("Invalid update helper")
        update_cache.hand_off(stage, os.getpid())
        try:
            return apply_update(stage, executable, expected_digest)
        except Exception as error:
            _result(stage, f"Installation stopped ({type(error).__name__}). Check the previous folder before retrying.",
                    finished=not _journal(executable).exists())
            return 1
    except (OSError, ValueError):
        print("Could not validate the CLI update helper.", file=sys.stderr)
        return 1
