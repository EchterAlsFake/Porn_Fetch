"""Lifecycle and shared state for one interactive CLI session."""
from __future__ import annotations

import asyncio
import logging
from typing import Any

from rich.console import Console

from src.licensing.service import LicenseService, create_license_service, rejection_notice
from src.shared.error_reporting import report_exception
from src.shared.tor_runtime import runtime
from src.shared.tor_transport import configure as configure_tor_transport

from ..accounts import AccountService
from ..model_store import ModelStore
from ..providers import ClientPool
from ..settings import CliSettings, SettingsStore
from ..terminal import terminal_console
from ..tracker import close_cli_tracker

logger = logging.getLogger(__name__)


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
        configure_tor_transport(settings)
        self.settings_store = settings_store
        self.console = console or terminal_console()
        self.model_store = model_store or ModelStore()
        config = self.settings.to_runtime_config()
        self.pool = pool or ClientPool(config, reporting_enabled=lambda: self.settings.error_reporting)
        self.license_service = license_service or create_license_service(self.settings)
        self.account_service = AccountService(self.pool)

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
            enabled=self.settings.error_reporting,
            include_traceback=self.settings.error_reporting_full_traceback,
        )

    async def refresh_pool(self) -> None:
        """Rebuild client pool and license service when settings change."""
        await close_cli_tracker()
        old_pool = self.pool
        from src.shared.route_guard import guard_for
        if guard := guard_for(old_pool.runtime_config):
            guard.revoke()
        configure_tor_transport(self.settings)
        old_lic = self.license_service
        config = self.settings.to_runtime_config()
        self.pool = ClientPool(config, reporting_enabled=lambda: self.settings.error_reporting)
        self.license_service = create_license_service(self.settings)
        self.account_service = AccountService(self.pool)
        await old_lic.close()
        await old_pool.close()
        if old_pool.runtime_config.service_transport in ("tor", "tor_all") and self.settings.service_transport == "direct":
            await asyncio.to_thread(runtime.stop)
        await self.check_license()

    async def close(self) -> None:
        try:
            await self.license_service.close()
        except Exception:
            logger.exception("Could not close the CLI license service")
        try:
            await self.pool.close()
        except Exception:
            logger.exception("Could not close the CLI provider pool")
        try:
            await close_cli_tracker()
        except Exception:
            logger.exception("Could not close the CLI download tracker")
        if self.settings.service_transport in ("tor", "tor_all"):
            await asyncio.to_thread(runtime.stop)
