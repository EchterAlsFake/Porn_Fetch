"""Track ownership of disposable update stages across process handoffs."""
import logging
import os
import re
import shutil
import stat
import subprocess
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .file_io import atomic_write
from .update_io import require_space

logger = logging.getLogger(__name__)
CLI_PREFIX = ".pornfetch-update-"
DESKTOP_PREFIXES = ("repository-", "uninstall-")
_PREFIXES = (*DESKTOP_PREFIXES, CLI_PREFIX)
_STAGE_NAME = re.compile("(?:" + "|".join(map(re.escape, _PREFIXES)) + ")[a-z0-9_]{8}")


@dataclass(frozen=True)
class _Ownership:
    pid: int
    modified: float
    marker_id: tuple[int, int]
    stage_id: tuple[int, int]


def _directory(path: Path) -> bool:
    return stat.S_ISDIR(path.lstat().st_mode) and not path.is_junction()


def _owner(stage: Path) -> Path:
    # Bookkeeping must stay outside the verified IFW repository.
    return stage.with_name(stage.name + ".owner")


def create_stage(cache: Path, *, prefix: str, size=0) -> Path:
    if prefix not in _PREFIXES:
        raise ValueError("Invalid update stage prefix")
    cache.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not _directory(cache):
        raise ValueError("Expected an update directory without links")
    require_space(cache, size)
    stage = Path(tempfile.mkdtemp(prefix=prefix, dir=cache))
    try:
        with _owner(stage).open("x", encoding="ascii") as marker:
            marker.write(str(os.getpid()))
    except OSError:
        stage.rmdir()
        raise
    return stage


def _ownership(stage: Path) -> _Ownership | None:
    try:
        if not _STAGE_NAME.fullmatch(stage.name) or not _directory(stage.parent):
            return None
        directory = stage.lstat()
        if not stat.S_ISDIR(directory.st_mode) or stage.is_junction():
            return None
        marker = _owner(stage)
        info = marker.lstat()
        if not stat.S_ISREG(info.st_mode) or not 1 <= info.st_size <= 10:
            return None
        with marker.open("rb") as stream:
            raw = stream.read(11)
        if not re.fullmatch(rb"0|[1-9][0-9]{0,9}", raw) or int(raw) >= 2**31:
            return None
        return _Ownership(int(raw), info.st_mtime, (info.st_dev, info.st_ino), (directory.st_dev, directory.st_ino))
    except OSError:
        return None


def tracked(stage: Path) -> bool:
    return _ownership(stage) is not None


def begin_handoff(stage: Path) -> None:
    owner = _ownership(stage)
    if owner is None or owner.pid != os.getpid():
        raise ValueError("Cannot launch an update from an unowned stage")
    # If the app exits between launch and recording the child PID, keep the files.
    atomic_write(_owner(stage), b"0")


def hand_off(stage: Path, pid: int) -> None:
    """After a successful launch, never treat a tracking error as a failed launch."""
    try:
        owner = _ownership(stage)
        if type(pid) is not int or not 0 <= pid < 2**31 or owner is None:
            logger.warning("Cannot confirm update helper ownership")
            return
        if owner.pid == pid:
            return
        # A frozen CLI's bootloader can start the actual helper in a child.
        if owner.pid in (0, os.getpid()) or (pid == os.getpid() and owner.pid == os.getppid()):
            atomic_write(_owner(stage), str(pid).encode("ascii"))
    except OSError:
        logger.warning("Could not record the update helper process")


def launch_helper(stage: Path, command: list[str], **kwargs) -> None:
    """Reserve the stage before launch. Only a failed launch permits rollback."""
    begin_handoff(stage)
    try:
        process = subprocess.Popen(command, **kwargs)
    except BaseException:
        hand_off(stage, os.getpid())
        raise
    hand_off(stage, process.pid)


def _remove(stage: Path) -> None:
    try:
        shutil.rmtree(stage)
        _owner(stage).unlink(missing_ok=True)
    except OSError:
        logger.warning("Could not remove an update staging directory")


def discard_stage(stage: Path) -> None:
    """Roll back our own preparation or failed launch, never a running helper."""
    owner = _ownership(stage)
    if owner is not None and owner.pid == os.getpid():
        _remove(stage)


def owner_exited(pid: int) -> bool:
    if os.name == "nt":
        # os.kill(pid, 0) can terminate a process on Windows.
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return ctypes.get_last_error() == 87  # ERROR_INVALID_PARAMETER (no such PID)
        kernel.CloseHandle(handle)
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except OSError:
        pass
    return False


def prune_stages(cache: Path, prefix: str, *, age: int, exited=None,
                 complete: Callable[[Path], bool] | None = None) -> None:
    """Prune only expired, inactive stages still owned by the process we checked."""
    if prefix not in _PREFIXES:
        raise ValueError("Invalid update stage prefix")
    exited = exited or owner_exited
    cutoff = time.time() - age
    if cache.is_symlink() or cache.is_junction():
        return
    for marker in cache.glob(prefix + "*.owner"):
        stage = marker.with_suffix("")
        owner = _ownership(stage)
        if owner is None or not owner.pid or owner.modified > cutoff:
            continue
        try:
            if not exited(owner.pid) or (complete is not None and not complete(stage)):
                continue
            # A handoff can replace the marker while checking process or backup state.
            if _ownership(stage) == owner:
                _remove(stage)
        except (OSError, ValueError):
            logger.debug("Could not determine update stage ownership")
