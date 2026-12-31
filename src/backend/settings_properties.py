"""Small Qt property factory for preferences backed by a single profile key."""

from collections.abc import Collection
from typing import cast

from PySide6.QtCore import Property, Signal

from src.backend.settings_storage import T, coerce


def setting(
    key: str,
    default: T,
    notify: Signal,
    *,
    bounds: tuple[int, int] | None = None,
    choices: Collection | None = None,
    reload_clients: bool = False,
    shared: bool = False,
    immediate: bool = False,
) -> T:
    """Use the same conversion and limits for stored values and incoming edits."""

    def normalize(value):
        value = coerce(value, default)
        if bounds is not None:
            return type(default)(max(bounds[0], min(bounds[1], value)))
        if choices is not None and value not in choices:
            return default
        return value

    def read(manager):
        return normalize(manager._settings.value(key, default))

    def write(manager, value):
        value = normalize(value)
        if value == read(manager):
            return
        if immediate:
            if not manager._save({key: value}):
                return
        else:
            manager._settings.setValue(key, value)
        signal = notify.__get__(manager, type(manager))
        if shared:
            signal.emit()
        else:
            signal.emit(value)
        if reload_clients:
            manager.reloadClients.emit(value)

    # PySide's stubs lack the descriptor's instance value type.
    return cast(T, Property(type(default), read, write, notify=notify))
