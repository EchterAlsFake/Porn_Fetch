"""Premium NFO/artwork exports, with ownership checks and independent retry."""
from __future__ import annotations

import hashlib
import json
import logging
import math
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

from .access import LibraryAccessRequired, require_library_export
from .download_options import MEDIA_NAME_BYTES, filename_component
from .file_integrity import file_sha256
from .file_io import atomic_write as _atomic_write
from .file_io import image_extension, run_worker
from .library_metadata import LibraryMetadata
from .media_identity import public_video_id
from .provider_metadata import collect_library_metadata
from .provider_metadata import value as provider_value
from .provider_routing import ContentKind, route_url

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ExportOptions:
    mode: str = "off"
    layout: str = "alongside"
    genres: bool = False
    studio_fallback: bool = False

    @classmethod
    def from_settings(cls, settings) -> ExportOptions:
        return cls(getattr(settings, "metadata_export", "off"), getattr(settings, "metadata_layout", "alongside"),
                   getattr(settings, "metadata_genres", False), getattr(settings, "metadata_studio_fallback", False))

    def validate(self):
        if self.mode not in {"off", "jellyfin"} or self.layout not in {"alongside", "scene-folder"}:
            raise ValueError("Invalid media library export mode or layout")


@dataclass(slots=True)
class ExportResult:
    files: list[Path] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    notification_error: str | None = None
    retryable: bool = False

    @property
    def needs_retry(self) -> bool:
        return self.retryable or bool(self.notification_error)


def snapshot_for(video) -> LibraryMetadata:
    if video.library_metadata is None:
        provider = route_url(video.url).provider
        video.library_metadata = collect_library_metadata(provider, video.source_video, video)
    return video.library_metadata


def library_video_path(original: Path, video, options: ExportOptions) -> Path:
    """Only choose an organized destination before starting a new download."""
    if options.mode != "jellyfin" or options.layout != "scene-folder":
        return original
    metadata = snapshot_for(video)
    year = f" ({metadata.publication_date[:4]})" if metadata.publication_date else ""
    # Keep enough room for the identity even for long provider titles.
    title = filename_component(metadata.title).encode("utf-8")[:150].decode("utf-8", errors="ignore")
    name = filename_component(f"{title}{year} - {metadata.provider}-{metadata.media_kind}-{metadata.source_id}",
                              max_bytes=MEDIA_NAME_BYTES - 5)
    if original.parent.name == name and original.stem == name:
        return original
    return original.parent / name / (name + original.suffix)


def export_paths(video_path: Path, layout: str) -> tuple[Path, Path, str]:
    if layout == "scene-folder":
        return video_path.parent / "movie.nfo", video_path.parent / "pornfetch.json", "poster"
    return video_path.with_suffix(".nfo"), video_path.with_name(video_path.stem + ".pornfetch.json"), video_path.stem + "-poster"


def nfo_bytes(metadata: LibraryMetadata, options: ExportOptions) -> bytes:
    root = ET.Element("movie")

    def add(name, content):
        if content is not None and str(content).strip():
            ET.SubElement(root, name).text = str(content)

    add("title", metadata.title)
    add("plot", metadata.description)
    if metadata.publication_date:
        add("premiered", metadata.publication_date)
        add("year", metadata.publication_date[:4])
    if metadata.duration_seconds and math.isfinite(metadata.duration_seconds):
        add("runtime", max(1, round(metadata.duration_seconds / 60)))
    for credit in metadata.performers:
        ET.SubElement(ET.SubElement(root, "actor"), "name").text = credit.name
    studios = list(metadata.producers)
    if options.studio_fallback:
        studios += metadata.content_providers + metadata.publishers + metadata.channels
    for name in dict.fromkeys(credit.name for credit in studios):
        add("studio", name)
    for tag in metadata.tags:
        add("tag", tag)
    if options.genres:
        for category in metadata.categories:
            add("genre", category)
    ET.SubElement(root, "uniqueid", type="pornfetch", default="true").text = metadata.identity
    ET.indent(root)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def load_export(video_path: Path, layout="alongside") -> tuple[LibraryMetadata, dict]:
    _, manifest, _ = export_paths(video_path, layout)
    payload = json.loads(manifest.read_text(encoding="utf-8"))
    if (not isinstance(payload, dict) or type(payload.get("schema")) is not int or payload["schema"] != 1
            or payload.get("video") != video_path.name or not isinstance(payload.get("generated", {}), dict)):
        raise ValueError("The saved metadata does not describe this video file")
    metadata = LibraryMetadata.from_portable(payload.get("metadata"))
    if route_url(metadata.source_url).provider != metadata.provider:
        raise ValueError("The saved source URL and metadata provider disagree")
    return metadata, payload


def plan_export(video_path: Path, metadata: LibraryMetadata, options: ExportOptions) -> dict:
    options.validate()
    nfo, manifest, poster = export_paths(video_path, options.layout)
    return {"identity": metadata.identity, "video": str(video_path), "nfo": str(nfo), "json": str(manifest),
            "artwork_basename": poster, "metadata": metadata.portable()}


async def prepare_existing_export(video_path, source_url, settings, *, premium, resolve_source):
    """Resolve descriptive fields without preparing streams or selecting quality."""
    require_library_export(premium)
    path = Path(video_path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError("Choose an existing completed video file")
    options = ExportOptions.from_settings(settings)
    options = ExportOptions("jellyfin", "alongside", options.genres, options.studio_fallback)
    if source_url.strip():
        route = route_url(source_url)
        if route.kind != ContentKind.VIDEO:
            raise ValueError("Enter a supported video source URL")
        source = await resolve_source(source_url)
        prepared = SimpleNamespace(url=str(provider_value(source, "url") or route.url),
                                   title=str(provider_value(source, "title") or path.stem))
        return collect_library_metadata(route.provider, source, prepared), getattr(source, "core", None), options
    return await run_worker(_prepare_saved_export, path, options)


def _prepare_saved_export(path: Path, options: ExportOptions):
    for layout in ("alongside", "scene-folder"):
        _, manifest, _ = export_paths(path, layout)
        if manifest.exists():
            metadata, _ = load_export(path, layout)
            return metadata, None, ExportOptions("jellyfin", layout, options.genres, options.studio_fallback)
    raise ValueError("Enter the original video URL, or choose a file with saved Porn Fetch metadata")


def _same_source(previous: LibraryMetadata, current: LibraryMetadata) -> bool:
    if previous.identity == current.identity:
        return True
    # Older manifests hashed some embed URLs or kept RedGIFs capitalization.
    # Verify both public pages before accepting either legacy form.
    if previous.provider != current.provider or previous.media_kind != current.media_kind:
        return False
    old_hash = "url-" + _digest(previous.source_url.encode())[:24]
    old_case = previous.provider == "redgifs" and previous.source_id.lower() == current.source_id
    return ((previous.source_id == old_hash or old_case)
            and public_video_id(previous.provider, previous.source_url) == current.source_id
            and public_video_id(current.provider, current.source_url) == current.source_id)


def _owned_sidecar(path: Path, owned: dict) -> bool:
    # Never read an unrelated file just to decide whether to preserve it.
    expected = owned.get(path.name)
    return bool(expected and not path.is_symlink() and path.is_file() and file_sha256(path) == expected)


def _write_bundle(video_path, metadata, options, image, force) -> ExportResult:
    result = ExportResult()
    nfo, manifest, poster = export_paths(video_path, options.layout)
    old = {}
    if manifest.exists():
        try:
            old_metadata, old = load_export(video_path, options.layout)
            if not _same_source(old_metadata, metadata):
                raise ValueError("Existing export describes a different source")
        except (ValueError, KeyError, TypeError):
            if not force:
                raise ValueError("Existing Porn Fetch JSON was preserved; review it before replacing metadata") from None
    owned = old.get("generated", {})
    payloads = {nfo: nfo_bytes(metadata, options)}
    old_artwork = []
    target = None
    created_artwork = False
    if image:
        extension = image_extension(image)
        if extension in (".jpg", ".png", ".webp"):
            target = video_path.parent / (poster + extension)
            old_artwork = [video_path.parent / (poster + suffix) for suffix in (".jpg", ".jpeg", ".png", ".webp")
                           if suffix != extension and (video_path.parent / (poster + suffix)).exists()]
            if not force and any(not _owned_sidecar(path, owned) for path in old_artwork):
                result.warnings.append("Preserved existing or edited primary artwork.")
                old_artwork = []
            else:
                payloads[target] = image
        else:
            result.warnings.append("Artwork was not a supported JPEG, PNG or WebP image.")
    if video_path == manifest or video_path in payloads or video_path in old_artwork:
        raise ValueError("A metadata file cannot replace the selected video")
    generated = dict(owned)
    for path, data in payloads.items():
        existed = path.is_symlink() or path.exists()
        if existed and not force and not _owned_sidecar(path, owned):
            result.warnings.append(f"Preserved existing or edited sidecar: {path.name}")
            continue
        _atomic_write(path, data)
        if path == target:
            created_artwork = not existed
        generated[path.name] = _digest(data)
        result.files.append(path)
    if target not in result.files:
        old_artwork = []
    for path in old_artwork:
        generated.pop(path.name, None)
    # Preserve only safe relative filenames in the ownership record.
    generated = {name: digest for name, digest in generated.items()
                 if isinstance(name, str) and Path(name).name == name and name not in {".", ".."}}
    payload = {"schema": 1, "video": video_path.name, "exported_at": datetime.now(UTC).isoformat(),
               "metadata": metadata.portable(), "generated": generated,
               "options": {"layout": options.layout, "genres": options.genres, "studio_fallback": options.studio_fallback}}
    try:
        _atomic_write(manifest, (json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode())
    except Exception:
        # A retry must not mistake our unpublished new poster for a user edit.
        if created_artwork and target is not None:
            try:
                if _owned_sidecar(target, generated):
                    target.unlink()
            except OSError:
                logger.warning("Could not remove unpublished artwork.")
        raise
    result.files.append(manifest)
    for path in old_artwork:
        try:
            if force or _owned_sidecar(path, owned):
                path.unlink()
            else:
                result.warnings.append("Preserved artwork edited during export.")
        except FileNotFoundError:
            pass
        except OSError:
            result.warnings.append("The replacement was saved, but previous artwork could not be removed.")
    return result


async def notify_library_export(video_path: Path, settings, *, premium: bool) -> None:
    """Retry a notification without touching sidecars or contacting the provider."""
    from .jellyfin import notify_jellyfin

    require_library_export(premium)
    if not video_path.is_file():
        raise FileNotFoundError("The completed video file was not found")
    if not getattr(settings, "jellyfin_url", "").strip():
        raise ValueError("Configure a Jellyfin server before retrying")
    await notify_jellyfin(video_path, settings)


async def export_library_bundle(video_path: Path, metadata: LibraryMetadata, options: ExportOptions, *,
                                premium: bool, core=None, thumbnail=None, force=False, dry_run=False,
                                notify_settings=None):
    require_library_export(premium)
    options.validate()
    video_path = Path(video_path)
    if not video_path.is_file():
        raise FileNotFoundError("Choose an existing completed video file")
    if dry_run:
        return plan_export(video_path, metadata, options)
    warnings = []
    image = thumbnail
    if not image and metadata.image_url and core:
        try:
            image = await core.fetch_bytes(metadata.image_url)
        except Exception:
            warnings.append("Artwork could not be downloaded. Video metadata was exported; retry to add artwork.")
    result = await run_worker(_write_bundle, video_path, metadata, options, image, force)
    result.warnings[:0] = warnings
    result.retryable = bool(warnings)
    if getattr(notify_settings, "jellyfin_url", ""):
        try:
            await notify_library_export(video_path, notify_settings, premium=premium)
        except Exception:
            result.notification_error = "Metadata was saved, but Jellyfin could not be notified. Retry the notification."
    return result


@dataclass(slots=True)
class FinalizationResult:
    export: ExportResult | None = None
    warnings: list[str] = field(default_factory=list)
    embedded_written: bool = False


async def finalize_video(video_path, video, settings, *, premium, metadata_written=False,
                         write_embedded=True, notify=True, options: ExportOptions | None = None) -> FinalizationResult:
    """A saved video's status is independent from tagging/export/notification."""
    result = FinalizationResult()
    if (write_embedded and getattr(settings, "write_metadata", True) and not metadata_written
            and Path(video_path).suffix.casefold() == ".mp4" and Path(video_path).is_file()):
        try:
            from .metadata import write_tags
            result.embedded_written = bool(await run_worker(write_tags, str(video_path), video))
        except Exception:
            result.warnings.append("The video was saved, but embedded metadata could not be written.")
    # A running download owns only the paths it reserved at the start.
    options = options or ExportOptions.from_settings(settings)
    if getattr(settings, "metadata_export", "off") == "off":
        return result
    try:
        require_library_export(premium)
        if options.mode == "off":
            return result
        source = video.source_video
        core = getattr(source, "core", None)
        exported = await export_library_bundle(
            Path(video_path), snapshot_for(video), options, premium=premium, core=core,
            thumbnail=video.thumbnail_data, notify_settings=settings if notify else None,
        )
        result.export = exported
        result.warnings.extend(exported.warnings)
        if exported.notification_error:
            result.warnings.append(exported.notification_error)
    except LibraryAccessRequired:
        result.warnings.append("Media Library Export requires an active Premium license. The video was saved.")
        return result
    except Exception as error:
        logger.warning("Library export failed (%s)", type(error).__name__)
        result.warnings.append("The video was saved, but library export failed. Retry metadata export for this file.")
        return result
    return result
