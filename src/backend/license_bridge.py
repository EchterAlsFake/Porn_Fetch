"""Qt adapter for the shared asynchronous schema-2 licensing client."""
from __future__ import annotations

import asyncio
import logging

from PySide6.QtCore import Property, QCoreApplication, QFile, QIODevice, QObject, QUrl, Signal, Slot

from src.licensing.client import MAX_LICENSE_BYTES, LicenseStatus
from src.licensing.config import load_production_config as read_config
from src.licensing.service import GUEST_NOTICE, LicenseService, local_license_date, operation_error, rejection_notice
from src.shared.file_io import run_worker

logger = logging.getLogger(__name__)


def load_production_config() -> dict[str, str]:
    resource = QFile(":/licensing/production.json")
    if not resource.exists():
        return read_config()
    if not resource.open(QIODevice.OpenModeFlag.ReadOnly):
        raise OSError("Could not open the bundled license configuration")
    try:
        return read_config(bytes(resource.readAll()))
    finally:
        resource.close()


class LicenseBridge(QObject):
    importFinished = Signal(bool, str)
    statusChanged = Signal()
    busyChanged = Signal()
    guestCheckStateChanged = Signal()
    operationFailed = Signal(str)
    entitlementChanged = Signal()
    firstActivation = Signal()
    licenseRejected = Signal(str)

    def __init__(self, service, parent: QObject | None = None):
        super().__init__(parent)
        self._service = service if isinstance(service, LicenseService) else LicenseService(service)
        self._published = self._service.status
        self._closed = False
        self._busy = False
        self._guest_state = ""
        self._task: asyncio.Task[None] | None = None
        self._monitor_task: asyncio.Task[None] | None = None

    @Property(bool, notify=statusChanged)
    def isValid(self) -> bool:
        return self._service.status.allowed

    @Property(bool, notify=statusChanged)
    def isPremium(self) -> bool:
        return self._service.status.allowed

    @Property(str, notify=statusChanged)
    def state(self) -> str:
        return self._service.status.state

    @staticmethod
    def _translate_status(source: str) -> str:
        return QCoreApplication.translate("LicenseStatus", source)

    @Property(str, notify=statusChanged)
    def reason(self) -> str:
        return self._service.describe_status(self._translate_status)

    @Property(str, notify=statusChanged)
    def licenseExpiresAt(self) -> str:
        status = self._service.status
        if status.state in ("unlicensed", "deactivated"):
            return ""
        if status.license_expires_at is None and status.allowed:
            return self.tr("Lifetime / Never")
        return local_license_date(status.license_expires_at)

    @Property(str, notify=statusChanged)
    def nextCheckAt(self) -> str:
        status = self._service.status
        if status.state in ("unlicensed", "deactivated"):
            return ""
        return local_license_date(status.next_check_at if status.next_check_at is not None else status.expires_at)

    @Property(str, notify=statusChanged)
    def permitExpiresAt(self) -> str:
        return local_license_date(self._service.status.expires_at)

    @Property(str, notify=statusChanged)
    def expiresAt(self) -> str:
        return local_license_date(self._service.status.expires_at, iso=True)

    @Property(bool, notify=busyChanged)
    def busy(self) -> bool:
        return self._busy

    @Property(bool, notify=statusChanged)
    def canCheckAsGuest(self) -> bool:
        return self._service.status.can_check_as_guest

    @Property(str, notify=guestCheckStateChanged)
    def guestCheckState(self) -> str:
        return self._guest_state

    @Property(str, constant=True)
    def guestNotice(self) -> str:
        return self._translate_status(GUEST_NOTICE)

    def _set_guest_state(self, value: str) -> None:
        if self._guest_state != value:
            self._guest_state = value
            self.guestCheckStateChanged.emit()

    def _set_status(self, status: LicenseStatus) -> None:
        self._service.status = status
        self._sync_status()

    def _sync_status(self) -> None:
        # The service can change status before raising, or expire a permit
        # between checks. Compare with what Qt last saw, not a second live read.
        status = self._service.status
        previous = self._published
        if status == previous:
            return
        self._published = status
        self.statusChanged.emit()
        if (status.allowed, status.license_expires_at) != (previous.allowed, previous.license_expires_at):
            self.entitlementChanged.emit()
        if status.server_rejected:
            self.licenseRejected.emit(rejection_notice(status.state, self._translate_status))
        if status.state == "deactivation_failed":
            self.operationFailed.emit(self.reason)

    async def _run_check(self, *, force: bool = False) -> LicenseStatus:
        try:
            return await self._service.check(force=force)
        finally:
            if force or self._service.status != self._published:
                self._set_guest_state("")
            self._sync_status()

    @staticmethod
    def _read_content_uri(file_url: str) -> bytes:
        # Create, use and close the Android document handle on the same worker.
        source = QFile(file_url)
        if not source.open(QIODevice.OpenModeFlag.ReadOnly):
            raise OSError("License document unavailable")
        try:
            data = bytes(source.read(MAX_LICENSE_BYTES + 1))
            if source.error() != QFile.FileError.NoError:
                raise OSError("License document read failed")
            return data
        finally:
            source.close()

    async def _import_license_file(self, file_url: str) -> LicenseStatus:
        url = QUrl(file_url)
        if url.scheme() == "content":
            data = await run_worker(self._read_content_uri, file_url)
            return await self._service.import_license(data)
        return await self._service.import_file(url.toLocalFile() if url.isLocalFile() else file_url)

    def _finish_task(self, task: asyncio.Task) -> None:
        # A task cancelled before its first instruction never enters finally.
        if self._task is task:
            self._task = None
            self._busy = False
            self.busyChanged.emit()

    def _start(self, operation_factory, *, imported: bool = False) -> asyncio.Task[None] | None:
        if self._busy or self._closed:
            return None
        loop = asyncio.get_running_loop()

        async def run() -> None:
            previous = self._service.status
            message = ""
            try:
                if imported:
                    self._set_guest_state("")
                await operation_factory()
            except Exception as error:
                logger.warning("License operation failed (%s)", type(error).__name__)
                message = operation_error(error, importing=imported, translate=self._translate_status)
            finally:
                self._sync_status()
                self._finish_task(task)

            if imported:
                success = not message and self.isValid
                self.importFinished.emit(success, message or self.reason)
                if success and not previous.allowed:
                    self.firstActivation.emit()
            elif message:
                self.operationFailed.emit(self.reason if self.state == "local_state_invalid" else message)

        task = loop.create_task(run(), name="license-operation")
        self._task = task
        self._busy = True
        task.add_done_callback(self._finish_task)
        self.busyChanged.emit()
        return task

    def start(self) -> asyncio.Task[None] | None:
        """Start the initial license check from the running QtAsyncio loop."""
        if self._closed:
            return None
        if self._monitor_task is None:
            loop = asyncio.get_running_loop()

            async def monitor():
                while True:
                    await asyncio.sleep(60)
                    self._sync_status()
                    self._start(self._run_check)

            self._monitor_task = loop.create_task(monitor(), name="license-refresh")
        return self._start(lambda: self._run_check(force=True))

    @Slot(str)
    def installFromPath(self, file_url: str) -> None:
        self._start(lambda: self._import_license_file(file_url), imported=True)

    @Slot(str)
    def installFromText(self, text: str) -> None:
        self._start(lambda: self._service.import_license(text), imported=True)

    @Slot()
    def refresh(self) -> None:
        self._start(lambda: self._run_check(force=True))

    @Slot(bool)
    def verifyAsGuest(self, consent: bool) -> None:
        if consent and self.canCheckAsGuest:
            self._start(self._verify_as_guest)

    async def _verify_as_guest(self):
        self._set_guest_state("checking")
        try:
            status = await self._service.check_as_guest(consent=True)
        except asyncio.CancelledError:
            self._set_guest_state("")
            raise
        except Exception as error:
            logger.warning("Guest license check failed (%s)", type(error).__name__)
            status = None
        if status is None:
            self._set_guest_state("failed")
        else:
            self._set_guest_state("verified" if status.allowed else "")
            self._set_status(status)

    @Slot()
    def showActivationHelp(self) -> None:
        self.firstActivation.emit()

    @Slot()
    def deactivate(self) -> None:
        self._start(self._deactivate)

    async def _deactivate(self) -> LicenseStatus:
        self._set_guest_state("")
        return await self._service.deactivate()

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        tasks = [task for task in (self._monitor_task, self._task) if task is not None]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._monitor_task = None
        await self._service.close()

    async def shutdown(self) -> None:
        await self.close()
