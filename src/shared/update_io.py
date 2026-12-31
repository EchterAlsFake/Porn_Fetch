"""File operations shared by update downloads and staging."""
import errno
import shutil

from .file_io import run_worker as run_worker


def require_space(directory, size):
    if shutil.disk_usage(directory).free < size:
        raise OSError(errno.ENOSPC, "Not enough disk space to stage the update")
