"""Real GUI state with a synthetic entitlement and no application startup."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path


@dataclass(slots=True)
class DiagnosticLicense:
    """Feature entitlement for isolated diagnostics, with no licensing I/O."""
    isPremium: bool = False
    busy: bool = False

    async def close(self):
        pass


def make_test_backend(*, premium=False):
    from PySide6.QtCore import QObject

    from src.backend.application import Backend

    backend = Backend.__new__(Backend)
    QObject.__init__(backend)
    backend.logger = logging.getLogger("gui-diagnostics")
    backend._init_runtime_state()
    backend._license_bridge = DiagnosticLicense(isPremium=premium)
    return backend


def make_account_backend(directory: str | Path, *, premium=False):
    """Keep sessions under the caller's disposable test directory, including on failure."""
    backend = make_test_backend(premium=premium)
    backend._init_account_operations(Path(directory))
    return backend
