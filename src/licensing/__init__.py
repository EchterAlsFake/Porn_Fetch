"""Qt-free licensing API. Offline verification has no application transport dependency."""
from typing import TYPE_CHECKING

from .crypto import LicenseError

if TYPE_CHECKING:
    from .client import LicenseClient, LicenseStatus
    from .service import LicenseService, create_license_service

__all__ = [
    "LicenseClient",
    "LicenseError",
    "LicenseStatus",
    "LicenseService",
    "create_license_service",
]


def __getattr__(name: str):
    if name in {"LicenseClient", "LicenseStatus"}:
        from . import client as module
    elif name in {"LicenseService", "create_license_service"}:
        from . import service as module
    else:
        raise AttributeError(name)
    value = getattr(module, name)
    globals()[name] = value
    return value


def __dir__():
    return sorted(set(globals()).union(__all__))
