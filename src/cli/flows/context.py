"""Lifecycle and shared state for one interactive CLI session."""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from functools import partial
from typing import Any

from rich.console import Console

from src.licensing.service import LicenseService, create_license_service, rejection_notice
from src.shared.async_utils import wait_for_completion
from src.shared.error_reporting import report_exception
from src.shared.file_io import run_worker
from src.shared.route_guard import guard_for
from src.shared.tor_runtime import runtime
from src.shared.tor_transport import configure as configure_tor_transport

from ..accounts import AccountService
from ..model_store import ModelStore
from ..providers import ClientPool
from ..settings import CliSettings, SettingsStore
from ..terminal import terminal_console
from ..tracker import close_cli_tracker

logger = logging.getLogger(__name__)


class SessionRefreshError(RuntimeError):
    """Saved settings could not be activated. No more requests should be made."""


async def _release(*callbacks: Callable[[], Awaitable[None]]) -> None:
    """Finish every close even if a service or the caller cancels during shutdown."""
    async def drain() -> None:
        cancelled = False
        for close in callbacks:
            try:
                await close()
            except asyncio.CancelledError:
                cancelled = True
            except Exception as error:
                logger.warning("Could not close a CLI session resource (%s)", type(error).__name__)
        if cancelled:
            raise asyncio.CancelledError

    await wait_for_completion(asyncio.create_task(drain()))


class WizardContext:
    """Session context managing settings, active client pool, licensing, and accounts."""

    def __init__(
        self,
        settings: CliSettings,
        settings_store: SettingsStore,
        console: Console | None = None,
        *,
        model_store: ModelStore | None = None,
        pool: ClientPool | None = None,
        license_service: LicenseService | None = None,
    ) -> None:
        self.settings = settings
        self.settings_store = settings_store
        self.console = console or terminal_console()
        self.model_store = model_store or ModelStore()
        config = self.settings.to_runtime_config()
        self.pool = pool or ClientPool(config, reporting_enabled=lambda: self.settings.reporting_enabled)
        self.account_service = AccountService(self.pool)
        self.license_service = license_service or create_license_service(self.settings)
        configure_tor_transport(settings)

    async def edit_settings(self, **changes) -> None:
        self.settings = await run_worker(self.settings_store.edit, self.settings, **changes)

    async def check_license(self, force: bool = False) -> Any:
        try:
            status = await self.license_service.check(force=force)
            if getattr(status, "server_rejected", False):
                self.console.print(f"[bold red]License rejected:[/] {rejection_notice(status.state)}")
            return status
        except Exception as error:
            logger.debug("License status refresh failed: %s", type(error).__name__)
            return self.license_service.status

    async def report(
        self, error: BaseException, operation: str, location: str, **context: Any,
    ) -> str:
        return await report_exception(
            error,
            operation=operation,
            location=location,
            context=context,
            enabled=self.settings.reporting_enabled,
            include_traceback=self.settings.error_reporting_full_traceback,
        )

    async def refresh_pool(self) -> None:
        """Publish the new route and its services together or end the session."""
        old_pool, old_license = self.pool, self.license_service
        pool = None
        try:
            if guard := guard_for(old_pool.runtime_config):
                guard.revoke()
            config = self.settings.to_runtime_config()
            pool = ClientPool(config, reporting_enabled=lambda: self.settings.reporting_enabled)
            accounts = AccountService(pool)
            license_service = create_license_service(self.settings)
        except Exception as error:
            if pool is not None:
                await _release(pool.close)
            raise SessionRefreshError from error

        configure_tor_transport(self.settings)
        self.pool, self.account_service, self.license_service = pool, accounts, license_service
        callbacks = [old_pool.close, close_cli_tracker]
        if old_license is not license_service:
            callbacks.insert(0, old_license.close)
        if old_pool.runtime_config.service_transport in ("tor", "tor_all") and self.settings.service_transport == "direct":
            callbacks.append(partial(asyncio.to_thread, runtime.stop))
        await _release(*callbacks)
        await self.check_license()

    async def close(self) -> None:
        config = self.pool.runtime_config
        callbacks = [self.license_service.close, self.pool.close, close_cli_tracker]
        if config.service_transport in ("tor", "tor_all") or self.settings.service_transport in ("tor", "tor_all"):
            callbacks.append(partial(asyncio.to_thread, runtime.stop))
        try:
            if guard := guard_for(config):
                guard.revoke()
        except Exception as error:
            logger.warning("Could not revoke the CLI route (%s)", type(error).__name__)
        finally:
            await _release(*callbacks)
