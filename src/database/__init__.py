"""Qt-free PocketBase persistence services."""
from typing import TYPE_CHECKING

from .errors import PocketBaseError, PocketBaseStartupError

if TYPE_CHECKING:
    from .client import PocketBaseClient
    from .installer import (
        DEFAULT_POCKETBASE_VERSION,
        check_system_path,
        download_and_extract_pocketbase,
        get_default_bin_dir,
        get_pocketbase_download_url,
        install_pocketbase,
        install_pocketbase_async,
        resolve_platform,
        verify_pocketbase_binary,
    )
    from .service import PocketBaseService
    from .tracker import PocketBaseTracker

__all__ = [
    "DEFAULT_POCKETBASE_VERSION",
    "PocketBaseClient",
    "PocketBaseError",
    "PocketBaseService",
    "PocketBaseStartupError",
    "PocketBaseTracker",
    "check_system_path",
    "download_and_extract_pocketbase",
    "get_default_bin_dir",
    "get_pocketbase_download_url",
    "install_pocketbase",
    "install_pocketbase_async",
    "resolve_platform",
    "verify_pocketbase_binary",
]


def __getattr__(name: str):
    """Load only the requested service, including in Nuitka builds."""
    if name not in __all__:
        raise AttributeError(name)
    if name == "PocketBaseClient":
        from . import client as module
    elif name == "PocketBaseService":
        from . import service as module
    elif name == "PocketBaseTracker":
        from . import tracker as module
    else:
        from . import installer as module
    value = getattr(module, name)
    globals()[name] = value
    return value


def __dir__():
    return sorted(set(globals()).union(__all__))
