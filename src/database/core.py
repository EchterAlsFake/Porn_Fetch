"""Compatibility imports for older callers. New code should use src.database."""
from typing import TYPE_CHECKING

from src import database

if TYPE_CHECKING:
    from . import PocketBaseClient, PocketBaseError, PocketBaseService, PocketBaseTracker
    from .legacy import _format_date, _load_json, _read_legacy_sqlite

__all__ = [
    "PocketBaseClient",
    "PocketBaseError",
    "PocketBaseService",
    "PocketBaseTracker",
    "_format_date",
    "_load_json",
    "_read_legacy_sqlite",
]


def __getattr__(name: str):
    if name not in __all__:
        raise AttributeError(name)
    if name.startswith("_"):
        from . import legacy
        return getattr(legacy, name)
    return getattr(database, name)


def __dir__():
    return sorted(set(globals()).union(__all__))
