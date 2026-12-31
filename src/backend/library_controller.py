"""Preview, apply and retry metadata exports for existing desktop files."""

from pathlib import Path

from PySide6.QtCore import QCoreApplication, QUrl

from src.backend import clients
from src.shared.access import LibraryAccessRequired, require_library_export
from src.shared.library_export import ExportOptions, ExportResult


def record_export(backend, path: Path, metadata, options: ExportOptions, result: ExportResult | None) -> bool:
    """Keep only the unfinished stage of the latest export for this destination."""
    if result is not None and not result.needs_retry:
        backend._library_pending.pop(str(path), None)
        return False
    notification_only = result is not None and not result.retryable
    backend._library_pending[str(path)] = metadata, options, notification_only
    return True


def preview(backend, settings, filename, source_url):
    if backend.libraryExportBusy:
        return
    backend.clear_library_preview()

    async def prepare():
        try:
            from src.shared.library_export import prepare_existing_export
            path = Path(QUrl(filename).toLocalFile() if filename.startswith("file:") else filename).expanduser().resolve()
            metadata, core, options = await prepare_existing_export(
                path, source_url, settings, premium=backend.has_premium_access(), resolve_source=clients.get_video)
            backend._library_selection = path, metadata, core, options
            def names(credits):
                return ", ".join(credit.name for credit in credits) or QCoreApplication.translate("Backend", "Not supplied")
            studios = metadata.producers + (metadata.content_providers + metadata.publishers + metadata.channels if options.studio_fallback else [])
            summary = [QCoreApplication.translate("Backend", "Title: ") + metadata.title,
                       QCoreApplication.translate("Backend", "Description: ") + (metadata.description or QCoreApplication.translate("Backend", "Not supplied")),
                       QCoreApplication.translate("Backend", "Platform publication date: ") + (metadata.publication_date or QCoreApplication.translate("Backend", "Unknown")),
                       QCoreApplication.translate("Backend", "Performers: ") + names(metadata.performers),
                       QCoreApplication.translate("Backend", "Producer: ") + names(metadata.producers),
                       QCoreApplication.translate("Backend", "Exported studio: ") + names(studios),
                       QCoreApplication.translate("Backend", "Credited provider: ") + names(metadata.content_providers),
                       QCoreApplication.translate("Backend", "Publisher: ") + names(metadata.publishers),
                       QCoreApplication.translate("Backend", "Channel: ") + names(metadata.channels),
                       QCoreApplication.translate("Backend", "Uploader: ") + (metadata.uploader.name if metadata.uploader else QCoreApplication.translate("Backend", "Not supplied")),
                       QCoreApplication.translate("Backend", "Tags: ") + (", ".join(metadata.tags) or QCoreApplication.translate("Backend", "Not supplied")),
                       QCoreApplication.translate("Backend", "Categories: ") + (", ".join(metadata.categories) or QCoreApplication.translate("Backend", "Not supplied")),
                       QCoreApplication.translate("Backend", "Existing or edited sidecars are preserved. Export does not download the video.")]
            backend.libraryPreviewReady.emit("\n\n".join(summary))
        except Exception as error:
            message = (QCoreApplication.translate("Backend", "Media Library Export requires an active Premium license.") if isinstance(error, LibraryAccessRequired)
                       else QCoreApplication.translate("Backend", "Could not prepare metadata. Check the file and source URL, or choose a file with saved Porn Fetch metadata."))
            backend.libraryExportFinished.emit(message)
        finally:
            backend._library_task = None
            backend.libraryExportChanged.emit()

    backend._library_task = backend._spawn(prepare(), name="library-export-preview")
    backend.libraryExportChanged.emit()


def export_selection(backend, settings):
    if backend.libraryExportBusy or backend._library_selection is None:
        return
    selection = backend._library_selection

    async def export():
        try:
            from src.shared.library_export import export_library_bundle
            path, metadata, core, options = selection
            result = await export_library_bundle(path, metadata, options, premium=backend.has_premium_access(),
                                                 core=core, notify_settings=settings)
            record_export(backend, path, metadata, options, result)
            message = QCoreApplication.translate("Backend", "Library metadata saved. The video file was kept.")
            if result.warnings:
                message += "\n" + "\n".join(result.warnings)
            if result.notification_error:
                message += "\n" + QCoreApplication.translate("Backend", "Metadata was saved, but Jellyfin notification failed. Check the connection and retry.")
            backend.libraryExportFinished.emit(message)
        except Exception as error:
            backend.libraryExportFinished.emit(QCoreApplication.translate("Backend", "Premium access is required.") if isinstance(error, LibraryAccessRequired)
                                           else QCoreApplication.translate("Backend", "Metadata export failed. The video and existing metadata were kept."))
        finally:
            backend._library_task = None
            backend.libraryExportChanged.emit()

    backend._library_task = backend._spawn(export(), name="library-export-existing")
    backend.libraryExportChanged.emit()


def retry_failed(backend, settings):
    if backend.libraryExportBusy or not backend._library_pending:
        return

    async def retry():
        try:
            from src.shared.library_export import export_library_bundle, notify_library_export

            pending = backend._library_pending
            for filename, entry in list(pending.items()):
                if pending.get(filename) is not entry:
                    continue
                metadata, options, notification_only = entry
                try:
                    require_library_export(backend.has_premium_access())
                    if not notification_only:
                        core = clients.client_for(metadata.provider).core if metadata.image_url else None
                        result = await export_library_bundle(Path(filename), metadata, options,
                                                             premium=backend.has_premium_access(), core=core)
                        if result.retryable or pending.get(filename) is not entry:
                            continue
                        if settings.jellyfin_url:
                            # A later notification failure must never rewrite the saved sidecars.
                            entry = pending[filename] = (metadata, options, True)
                            notification_only = True
                    if notification_only:
                        await notify_library_export(Path(filename), settings, premium=backend.has_premium_access())
                except Exception:
                    continue
                if pending.get(filename) is entry:
                    pending.pop(filename)
            if pending:
                backend.notifications.publish(QCoreApplication.translate("Backend", "Export or notification is still unavailable. Check Premium access, the file and connection settings."),
                                              QCoreApplication.translate("Backend", "Metadata export"), "warning", key="library-export", action="metadata")
            else:
                backend.notifications.publish(QCoreApplication.translate("Backend", "Library export and notification completed."),
                                              QCoreApplication.translate("Backend", "Metadata export"), "success", key="library-export")
        finally:
            backend._library_task = None
            backend.libraryExportChanged.emit()

    backend._library_task = backend._spawn(retry(), name="library-export-retry")
    backend.libraryExportChanged.emit()


def save_key(backend, token):
    try:
        from src.shared.jellyfin import save_api_key
        save_api_key(token)
    except (OSError, ValueError):
        backend.libraryExportFinished.emit(QCoreApplication.translate("Backend", "The API key could not be saved."))
        return False
    backend.libraryExportFinished.emit(QCoreApplication.translate("Backend", "Jellyfin API key saved locally."))
    return True
