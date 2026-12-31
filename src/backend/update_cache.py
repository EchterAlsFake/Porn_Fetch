"""Desktop update retention policy for Qt Installer Framework."""
from pathlib import Path

from src.shared import update_cache
from src.shared.update_cache import begin_handoff as begin_handoff
from src.shared.update_cache import discard_stage as discard_stage
from src.shared.update_cache import hand_off as hand_off
from src.shared.update_cache import launch_helper as launch_helper
from src.shared.update_cache import owner_exited as _owner_exited


def create_stage(cache: Path, *, uninstall=False, size=0) -> Path:
    return update_cache.create_stage(cache, prefix="uninstall-" if uninstall else "repository-", size=size)


def prune_stages(cache: Path) -> None:
    # The maintenance tool can relaunch itself during an upgrade.
    for prefix in update_cache.DESKTOP_PREFIXES:
        update_cache.prune_stages(cache, prefix, age=24 * 60 * 60, exited=_owner_exited)
