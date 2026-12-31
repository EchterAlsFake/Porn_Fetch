"""Locked, atomic persistence for the CLI's JSON profile."""
from __future__ import annotations

import json
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from filelock import FileLock, Timeout

from src.shared.error_reporting import reporting_decided
from src.shared.file_io import atomic_write
from src.shared.paths import config_dir
from src.shared.proxy_consent import proxy_scope

if TYPE_CHECKING:
    from .settings import CliSettings

SETTINGS_VERSION = 2
_REPORTING = {"error_reporting", "error_reporting_full_traceback",
              "error_reporting_decided", "error_reporting_consent_version"}
_PROXY = {"proxy", "proxy_auth", "proxy_ca_file", "verify_ssl"}


class SettingsError(ValueError):
    """A settings failure safe to display without exposing profile contents."""


def default_settings_path() -> Path:
    return config_dir() / "settings.json"


def _normalize_consent(settings: CliSettings) -> None:
    settings.error_reporting_decided = reporting_decided(
        enabled=settings.error_reporting, decided=settings.error_reporting_decided,
        version=settings.error_reporting_consent_version,
    )
    if not settings.error_reporting_decided:
        settings.error_reporting = False
    if not settings.error_reporting:
        settings.error_reporting_full_traceback = False


class SettingsStore:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path else default_settings_path()

    @contextmanager
    def _locked(self):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            with FileLock(f"{self.path}.lock", timeout=5, mode=0o600):
                yield
        except Timeout:
            raise SettingsError("Another process is updating settings.json. Try again.") from None
        except OSError as error:
            raise SettingsError("Could not access settings.json. Check permissions and free space.") from error

    def _read(self) -> tuple[CliSettings, dict]:
        from .settings import CliSettings

        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return CliSettings(), {}
        except (ValueError, RecursionError):
            raise SettingsError("Invalid JSON in settings.json. Repair the file before retrying.") from None
        if not isinstance(raw, dict) or not isinstance(raw.get("settings", raw), dict):
            raise SettingsError("Invalid CLI settings file")
        revision = raw.get("version", SETTINGS_VERSION)
        if type(revision) is not int:
            raise SettingsError("Invalid CLI settings version")
        if revision > SETTINGS_VERSION:
            raise SettingsError("This settings file requires a newer version of Porn Fetch")
        if "settings" not in raw:
            # Flat profiles may contain extension fields we don't understand.
            raw = {"settings": {k: v for k, v in raw.items() if k not in ("version", "tls_consent")},
                   "tls_consent": raw.get("tls_consent")}
        values = raw["settings"]
        settings = CliSettings.from_preferences(values)
        try:
            settings.validate()
        except ValueError as error:
            raise SettingsError(f"Check settings.json.\n{error}") from None
        if not settings.proxy or raw.get("tls_consent") != proxy_scope(settings.proxy, settings.proxy_auth):
            settings.verify_ssl = True
        _normalize_consent(settings)
        return settings, raw

    def _write(self, settings: CliSettings, raw: dict) -> None:
        raw["version"] = SETTINGS_VERSION
        raw.setdefault("settings", {}).update(settings.preferences())
        raw["tls_consent"] = "" if settings.verify_ssl else proxy_scope(settings.proxy, settings.proxy_auth)
        try:
            data = json.dumps(raw, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
            atomic_write(self.path, data.encode("utf-8"), durable=True)
        except (ValueError, RecursionError):
            raise SettingsError("Invalid settings.json values. The previous file was left unchanged.") from None

    def load(self) -> CliSettings:
        with self._locked():
            settings, raw = self._read()
            if raw.get("version") != SETTINGS_VERSION:
                self._write(settings, raw)
            settings._original = settings.preferences()
            return settings

    def _commit(self, settings: CliSettings, changed: set[str]) -> CliSettings:
        """Merge edits under the same lock as migration. Consent groups stay together."""
        with self._locked():
            latest, raw = self._read()
            if changed & _REPORTING:
                changed |= _REPORTING
            if changed & _PROXY:
                original = settings._original
                if original and any(getattr(latest, k) != original[k] for k in _PROXY):
                    raise SettingsError("Proxy preferences changed in another session. Reload before editing them.")
                changed |= _PROXY
            merged = replace(latest, **{k: getattr(settings, k) for k in changed})
            merged.validate()
            if raw or settings._original is not None:
                merged.reset_proxy_consent(latest)
            _normalize_consent(merged)
            self._write(merged, raw)
            merged._original = merged.preferences()
            return merged

    def save(self, settings: CliSettings) -> CliSettings:
        """Save changes since this profile was loaded, or initialize a new profile."""
        original = settings._original
        changed = {key for key, value in settings.preferences().items()
                   if original is None or type(value) is not type(original[key]) or value != original[key]}
        saved = self._commit(settings, changed)
        settings._original = settings.preferences()
        return saved

    def edit(self, settings: CliSettings, **changes) -> CliSettings:
        """Preserve session overrides, publishing only the requested edits."""
        updated = replace(settings, **changes)
        saved = self._commit(updated, set(changes))
        # Refresh consent without silently switching an active session to another route.
        refresh = _REPORTING | _PROXY if _PROXY.intersection(changes) else _REPORTING
        for key in refresh:
            setattr(updated, key, getattr(saved, key))
        updated._original = updated.preferences()
        return updated

    def reset(self) -> CliSettings:
        from .settings import CliSettings

        defaults = CliSettings()
        return self._commit(defaults, set(defaults.preferences()))
