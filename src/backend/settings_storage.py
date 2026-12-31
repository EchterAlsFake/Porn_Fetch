"""Conversions and checked writes for the GUI's QSettings profile."""

import math
from typing import TypeVar

from PySide6.QtCore import QSettings

T = TypeVar("T", bool, int, float, str)


def coerce(value, default: T) -> T:
    """QSettings can return native values or their INI string representations."""
    if isinstance(default, bool):
        if isinstance(value, str):
            value = value.strip().casefold()
        if value in (True, "true", "1", "yes", "on"):
            return True
        if value in (False, "false", "0", "no", "off"):
            return False
    elif isinstance(default, str):
        if isinstance(value, str):
            return value
    elif isinstance(value, (int, float, str)) and not isinstance(value, bool):
        try:
            if isinstance(default, int):
                if isinstance(value, float) and not value.is_integer():
                    return default
                number = int(value)
                if -(2**31) <= number < 2**31:
                    return number
            else:
                decimal = float(value)
                if math.isfinite(decimal):
                    return decimal
        except ValueError, OverflowError:
            pass
    return default


class SettingsStorage:
    """Share one storage handle with the QObject, including in isolated tests."""

    _settings: QSettings
    _custom_settings: QSettings | None

    def get_bool(self, key: str, default: bool = False) -> bool:
        return coerce(self._settings.value(key, default), default)

    def get_int(self, key: str, default: int = 0) -> int:
        return coerce(self._settings.value(key, default), default)

    def get_float(self, key: str, default: float = 0.0) -> float:
        return coerce(self._settings.value(key, default), default)

    def get_str(self, key: str, default: str = "") -> str:
        return coerce(self._settings.value(key, default), default)

    def sync(self) -> None:
        self._settings.sync()
        status = self._settings.status()
        if status != QSettings.Status.NoError:
            raise OSError(f"Could not persist settings ({status.name})")

    def _commit(self, values: dict, *, remove=(), clear_after_sync: str | None = None) -> None:
        """Flush a related group before publishing it. Undo Qt's cached edits on failure."""
        settings = self._settings
        # Qt retains the first error for the lifetime of a QSettings object.
        # Retry with a fresh handle once the same profile becomes writable.
        if settings.status() == QSettings.Status.AccessError and settings.isWritable():
            if settings.organizationName():
                reopened = QSettings(
                    settings.format(), settings.scope(), settings.organizationName(), settings.applicationName()
                )
            else:
                reopened = QSettings(settings.fileName(), settings.format())
            reopened.setFallbacksEnabled(settings.fallbacksEnabled())
            if self._custom_settings is settings:
                self._custom_settings = reopened
            self._settings = settings = reopened
        if settings.status() == QSettings.Status.FormatError:
            raise OSError("Invalid settings format")
        keys = set(values).union(remove)
        if clear_after_sync:
            keys.add(clear_after_sync)
        previous = {key: settings.value(key) for key in keys if settings.contains(key)}
        try:
            for key in remove:
                settings.remove(key)
            for key, value in values.items():
                settings.setValue(key, value)
            self.sync()
            if clear_after_sync:
                # A pending migration must stay blocked until its replacement is durable.
                settings.remove(clear_after_sync)
                self.sync()
        except OSError:
            for key in keys - previous.keys():
                settings.remove(key)
            for key, value in previous.items():
                settings.setValue(key, value)
            raise
