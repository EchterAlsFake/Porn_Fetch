"""Document-tree storage and picker-free Android shared Downloads exports."""
import asyncio
import json
import logging
import os
import uuid
from pathlib import Path
from threading import Event

from PySide6.QtCore import QCoreApplication, QDir, QFile, QFileSystemWatcher, QIODevice, QSaveFile, QUrl

from src.shared.android_platform import android_private
from src.shared.file_io import atomic_write

SHARED_DOWNLOADS = "mediastore:Download/Porn Fetch"
EXPORT_TIMEOUT_SECONDS = 3600
LOOKUP_TIMEOUT_SECONDS = 30


def set_downloads_active(active: bool) -> None:
    """Signal the Android service without passing titles, URLs or account data."""
    try:
        marker = android_private() / "downloads-active"
        if active:
            title = QCoreApplication.translate("DownloadsPage", "Downloading")
            atomic_write(marker, title.encode("utf-8"), durable=False)
        else:
            marker.unlink(missing_ok=True)
    except (OSError, RuntimeError):
        logging.getLogger(__name__).warning("Could not update the Android download service")


def picker_folder(value: str) -> str:
    """Normalize picker results without exposing a path or querying an Android provider."""
    value = value.strip()
    if value.startswith("/"):
        url = QUrl.fromLocalFile(value)
    else:
        # Qt can display spaces decoded. Do not silently repair a malformed
        # percent escape into a different document ID.
        url = QUrl(value.replace(" ", "%20"), QUrl.ParsingMode.StrictMode)
    if not url.isValid() or url.hasFragment() or url.hasQuery():
        return ""
    if url.scheme() == "content":
        # Android can prefix a provider authority with a numeric user ID.
        if not url.host() or not url.path().strip("/") or (url.userInfo() and not url.userInfo().isdecimal()):
            return ""
    elif not url.isLocalFile() or not Path(url.toLocalFile()).is_absolute():
        return ""
    return url.toString(QUrl.ComponentFormattingOption.FullyEncoded)


def shared_downloads_available() -> bool:
    private = os.environ.get("ANDROID_PRIVATE")
    if not private:
        return False
    try:
        return json.loads((Path(private) / "storage-capabilities.json").read_text())["sharedDownloads"] is True
    except (OSError, ValueError, KeyError, TypeError):
        return False


def _parse_result(data: bytes) -> str:
    try:
        value = json.loads(data)
    except (ValueError, RecursionError) as error:
        raise OSError("Malformed Android storage response.") from error
    if not isinstance(value, dict) or not isinstance(value.get("ok"), bool):
        raise OSError("Invalid Android storage response.")
    if not value["ok"]:
        message = value.get("error")
        raise OSError(message if isinstance(message, str) and message else "Android could not save the shared download.")
    uri = value.get("uri")
    if isinstance(uri, str) and uri.startswith("content://"):
        url = QUrl(uri, QUrl.ParsingMode.StrictMode)
        if url.isValid() and url.host() and url.path().strip("/"):
            return uri
    raise OSError("Android returned an invalid shared-download URI.")


class _ResultWatcher:
    """Share one Qt directory watch across concurrent requests on the same event loop."""

    active = {}

    def __init__(self, directory: Path):
        self.watcher = QFileSystemWatcher([str(directory)])
        if not self.watcher.directories():
            self.watcher.deleteLater()
            raise OSError("Cannot monitor Android storage results.")
        self.pending = {}
        self.watcher.directoryChanged.connect(self.read_results)

    def read_results(self, *_):
        for path, future in self.pending.items():
            if future.done():
                continue
            try:
                future.set_result(_parse_result(path.read_bytes()))
            except FileNotFoundError:
                continue  # Another request triggered this directory notification.
            except OSError as error:
                future.set_exception(error)

    @classmethod
    def subscribe(cls, path: Path):
        loop = asyncio.get_running_loop()
        key = (loop, path.parent)
        if key not in cls.active:
            cls.active[key] = cls(path.parent)
        watcher = cls.active[key]
        watcher.pending[path] = loop.create_future()
        return watcher

    def unsubscribe(self, path: Path):
        future = self.pending.pop(path)
        future.cancel()
        if not self.pending:
            del self.active[future.get_loop(), path.parent]
            self.watcher.directoryChanged.disconnect(self.read_results)
            self.watcher.deleteLater()


async def _wait_for_export(future, stop_event: asyncio.Event | None):
    # The caller owns cancellation of the native request or background writer.
    if stop_event is None:
        return await asyncio.shield(future)
    stopped = asyncio.create_task(stop_event.wait())
    try:
        await asyncio.wait((future, stopped), return_when=asyncio.FIRST_COMPLETED)
        if future.done():
            return future.result()
        raise asyncio.CancelledError
    finally:
        stopped.cancel()


async def save_shared_download(source: Path, skip_existing: bool, *, lookup_only: bool = False,
                               display_name: str | None = None, stop_event: asyncio.Event | None = None) -> str:
    """Await the native export without blocking Qt or requesting broad storage access."""
    if stop_event is not None and stop_event.is_set():
        raise asyncio.CancelledError
    if not shared_downloads_available():
        raise OSError("Android shared Downloads is unavailable. Choose an output folder instead.")
    directory = Path(os.environ["ANDROID_PRIVATE"]) / "storage-requests"
    directory.mkdir(exist_ok=True)
    identifier = uuid.uuid4().hex
    request = directory / f"{identifier}.request.json"
    response = directory / f"{identifier}.result.json"
    staged = directory / f"{identifier}.tmp"
    watcher = _ResultWatcher.subscribe(response)
    try:
        command = {"source": str(source.resolve()), "skipExisting": skip_existing}
        if display_name is not None and display_name != source.name:
            command["displayName"] = display_name
        if lookup_only:
            command["lookupOnly"] = True
        staged.write_text(json.dumps(command))
        staged.replace(request)
        # A result can arrive before the directory-change callback is dispatched.
        watcher.read_results()
        async with asyncio.timeout(LOOKUP_TIMEOUT_SECONDS if lookup_only else EXPORT_TIMEOUT_SECONDS):
            return await _wait_for_export(watcher.pending[response], stop_event)
    finally:
        watcher.unsubscribe(response)
        # The native copy checks for cancellation by looking for the request.
        for path in (request, response, staged):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                logging.getLogger(__name__).warning("Could not remove storage request file %s", path.name)


def folder_destination(folder: QUrl, filename: str) -> str:
    if folder.scheme() == "content":
        # Keep the provider's opaque document ID intact and encode the new name
        # as one URI segment (titles can contain %, #, spaces or Unicode).
        return (folder.toString(QUrl.ComponentFormattingOption.FullyEncoded).rstrip("/")
                + "/" + bytes(QUrl.toPercentEncoding(filename)).decode("ascii"))
    if folder.isLocalFile():
        return QDir(folder.toLocalFile()).filePath(filename)
    raise ValueError("Choose a folder from the system picker.")


async def copy_to_folder(source: Path, target_path: str, skip_existing: bool,
                         stop_event: asyncio.Event | None = None) -> None:
    if stop_event is not None and stop_event.is_set():
        raise asyncio.CancelledError
    stop = Event()
    worker = asyncio.create_task(asyncio.to_thread(
        copy_download_file, source, target_path, stop=stop, skip_existing=skip_existing))
    try:
        await _wait_for_export(worker, stop_event)
    except asyncio.CancelledError:
        # Cancelling to_thread alone leaves the writer running during queue cleanup.
        stop.set()
        await asyncio.gather(worker, return_exceptions=True)
        raise


def copy_download_file(source: Path, target_path: str, *, stop: Event | None = None,
                       skip_existing: bool = False) -> None:
    def check_stop():
        if stop is not None and stop.is_set():
            raise InterruptedError("Export cancelled.")

    check_stop()
    document = target_path.startswith("content://")
    existed = QFile.exists(target_path) if document else Path(target_path).exists()
    if existed and (skip_existing or (not document and source.samefile(target_path))):
        return
    with source.open("rb") as downloaded:
        # A document URI does not provide a local sibling for atomic replacement.
        target = QFile(target_path) if document else QSaveFile(target_path)
        mode = QIODevice.OpenModeFlag.WriteOnly | QIODevice.OpenModeFlag.Truncate
        check_stop()
        created = False
        if document and not existed:
            # Only delete an incomplete document after an exclusive create.
            # Some providers accept regular writes only.
            created = target.open(mode | QIODevice.OpenModeFlag.NewOnly)
            if not created:
                check_stop()
                if QFile.exists(target_path):
                    if skip_existing:
                        return
                    raise OSError(target.errorString())
        if not created and not target.open(mode):
            raise OSError(target.errorString())
        complete = False
        try:
            while chunk := downloaded.read(1024 * 1024):
                offset = 0
                while offset < len(chunk):
                    check_stop()
                    written = target.write(chunk[offset:])
                    if written <= 0:
                        raise OSError(target.errorString())
                    offset += written
            check_stop()
            if not target.flush():
                raise OSError(target.errorString())
            check_stop()
            if not document and not target.commit():
                raise OSError(target.errorString())
            complete = True
        finally:
            if document:
                target.close()
                if not complete and created and not target.remove():
                    logging.getLogger(__name__).warning("Could not remove incomplete Android document")
            elif target.isOpen():
                target.cancelWriting()
                target.commit()  # Discard the temporary file immediately.
