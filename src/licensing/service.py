"""Shared schema-2 licensing service used by both frontends."""
from __future__ import annotations

import json
import time
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

from src.shared.paths import shared_data_dir
from src.shared.translation_markers import QT_TRANSLATE_NOOP

from .client import LicenseClient, LicenseError, LicenseStatus

GUEST_NOTICE = QT_TRANSLATE_NOOP(
    "LicenseStatus",
    "This HTTPS check uses system DNS and bypasses all app network settings, including Tor, proxies and Strict mode.\n\n"
    "The license server and any backup used can see your IP address, license key and installation ID. "
    "This may activate your device.\n\n"
    "Only a signed permit renews Premium. Your settings stay unchanged.",
)

REASONS = {
    "unlicensed": QT_TRANSLATE_NOOP("LicenseStatus", "No production license is installed."),
    "valid": QT_TRANSLATE_NOOP("LicenseStatus", "Lifetime Premium is active. Every future Porn Fetch update and feature I release is included."),
    "activation_required": QT_TRANSLATE_NOOP("LicenseStatus", "Connect to activate this installation."),
    "reactivation_required": QT_TRANSLATE_NOOP("LicenseStatus", "The license was imported, but this installation was previously deactivated. The licensing server is unavailable, so reactivation could not finish. Restore the connection or retry when my emergency licensing service is enabled."),
    "activation_incomplete": QT_TRANSLATE_NOOP("LicenseStatus", "The server was reached but activation did not complete. Please retry or contact support."),
    "activation_failed": QT_TRANSLATE_NOOP("LicenseStatus", "This installation could not be activated. Check that your date, time and time zone are correct and synchronize your device clock, then refresh. If activation still fails, contact support."),
    "initial_offline_grace": QT_TRANSLATE_NOOP("LicenseStatus", "The license server cannot be reached. Initial access is available for up to 3 days from first import; online validation is still required."),
    "initial_grace_expired": QT_TRANSLATE_NOOP("LicenseStatus", "The initial 3-day grace period has ended. Connect to validate your license."),
    "emergency_access": QT_TRANSLATE_NOOP("LicenseStatus", "My licensing server is unavailable. Temporary Premium access is active through my emergency licensing service."),
    "offline_grace": QT_TRANSLATE_NOOP("LicenseStatus", "License server unavailable. Using the last successful validation."),
    "expired_grace": QT_TRANSLATE_NOOP("LicenseStatus", "Please connect to validate your license; the 7-day offline grace has ended."),
    "suspended_or_denied": QT_TRANSLATE_NOOP("LicenseStatus", "License authentication was denied. The license may be suspended; please contact support."),
    "suspended": QT_TRANSLATE_NOOP("LicenseStatus", "This license is suspended. Please contact support."),
    "revoked": QT_TRANSLATE_NOOP("LicenseStatus", "The licensing server has revoked this license."),
    "installation_limit": QT_TRANSLATE_NOOP("LicenseStatus", "This license has reached its activation limit."),
    "rejected": QT_TRANSLATE_NOOP("LicenseStatus", "The licensing server rejected this license."),
    "not_found": QT_TRANSLATE_NOOP("LicenseStatus", "The licensing server could not find this license or machine."),
    "deactivated": QT_TRANSLATE_NOOP("LicenseStatus", "This installation has been deactivated."),
    "deactivation_pending": QT_TRANSLATE_NOOP("LicenseStatus", "Deactivation is pending network access."),
    "deactivation_failed": QT_TRANSLATE_NOOP("LicenseStatus", "Deactivation failed. Please try again."),
    "clock_invalid": QT_TRANSLATE_NOOP("LicenseStatus", "Please correct the system clock and validate again."),
    "clock_mismatch": QT_TRANSLATE_NOOP("LicenseStatus", "The signed license validation is dated in the future. Check your date, time and time zone, enable automatic time synchronization, then refresh. If your clock is correct, the licensing server clock may be incorrect; please contact support."),
    "local_state_invalid": QT_TRANSLATE_NOOP("LicenseStatus", "Local licensing data could not be read. Contact support before resetting it to preserve your installation identity."),
    "invalid_signature": QT_TRANSLATE_NOOP("LicenseStatus", "The installed license or cached validation could not be verified. Please validate online again."),
    "network_unavailable": QT_TRANSLATE_NOOP("LicenseStatus", "Network unavailable. Connect to complete license activation."),
    "server_unavailable": QT_TRANSLATE_NOOP("LicenseStatus", "License server unavailable. Please try again shortly."),
    "malformed_response": QT_TRANSLATE_NOOP("LicenseStatus", "The license server returned an unreadable response. Please try again."),
    "beta_license": QT_TRANSLATE_NOOP("LicenseStatus", "This beta license belongs to an older licensing system and is no longer valid for the production release."),
}


def rejection_notice(state: str, translate=str) -> str:
    support = QT_TRANSLATE_NOOP("LicenseStatus", "For help, contact support@echteralsfake.me.")
    return translate(REASONS.get(state, REASONS["rejected"])) + "\n\n" + translate(support)


class LicenseService:
    def __init__(self, client: LicenseClient, core: Any | None = None) -> None:
        self.client = client
        self.core = core
        self.status = LicenseStatus("unlicensed", False)

    @property
    def status(self) -> LicenseStatus:
        # Frontend feature gates must not retain access after the offline deadline
        # while the user leaves the application open between asynchronous checks.
        status = self._status
        clock = getattr(self.client, "clock", time.time)
        if status.allowed and status.expires_at is not None and clock() >= status.expires_at:
            return replace(status, state="initial_grace_expired" if status.state == "initial_offline_grace" else "expired_grace", allowed=False)
        return status

    @status.setter
    def status(self, status: LicenseStatus) -> None:
        self._status = status

    @property
    def reason(self) -> str:
        return self.describe_status()

    def describe_status(self, translate=str) -> str:
        reason = translate(REASONS.get(self.status.state, self.status.state.replace("_", " ").capitalize()))
        if self.status.state != "emergency_access" and getattr(self.core, "tor_enabled", False) is True:
            if (getattr(self.client, "emergency_public_key", None) is not None
                    and self.status.failure in {"network_unavailable", "server_unavailable"}):
                fallback = QT_TRANSLATE_NOOP(
                    "LicenseStatus", "The backup at fallback.echteralsfake.me can only be reached without Tor. "
                    "A guest check connects directly once.")
                reason += "\n\n" + translate(fallback)
            failure = getattr(getattr(self.core, "policy", None), "last_failure", "")
            if isinstance(failure, str) and failure and (
                self.status.failure in {"network_unavailable", "server_unavailable"}
                or self.status.state in {"network_unavailable", "server_unavailable"}
            ):
                reason += "\n\n" + failure
        return reason

    async def check(self, *, force: bool = False) -> LicenseStatus:
        try:
            self.status = await self.client.check(force=force)
        except LicenseError:
            self.status = LicenseStatus("local_state_invalid", False)
            raise
        return self.status

    async def check_as_guest(self, *, consent: bool) -> LicenseStatus | None:
        if consent is not True or not self.status.can_check_as_guest:
            return None
        result = await self.client.check_as_guest(consent=consent)
        if result is not None:
            self.status = result
            return self.status
        return None

    async def import_file(self, path: str | Path) -> LicenseStatus:
        source = Path(path)
        if source.stat().st_size > 32 * 1024:
            raise ValueError("License files may not exceed 32 KiB")
        blob = source.read_bytes()
        self.status = await self.client.import_license(blob)
        return self.status

    async def deactivate(self) -> LicenseStatus:
        self.status = await self.client.deactivate()
        return self.status

    async def close(self) -> None:
        await self.client.close()
        if self.core is not None:
            await self.core.close()


def create_license_service(
    runtime_config: Any,
    state_path: str | Path | None = None,
    *,
    production_config: Mapping[str, str] | None = None,
) -> LicenseService:
    from .transport import LicensingCore

    if production_config is None:
        production_path = Path(__file__).with_name("production.json")
        production = json.loads(production_path.read_text(encoding="utf-8"))
    else:
        production = dict(production_config)
    core = LicensingCore(runtime_config)
    client = LicenseClient(
        state_path or shared_data_dir(), core=core,
        public_key=production["public_key"], account_id=production["account_id"],
        product_id=production["product_id"], policy_id=production["policy_id"],
        base_url=production["base_url"],
        emergency_public_key=production.get("emergency_public_key"),
    )
    return LicenseService(client, core)
