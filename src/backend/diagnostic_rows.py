"""Checks shared by the GUI single-video and profile diagnostics."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QCoreApplication

from src.backend.config import app_settings
from src.shared.media import VideoObject, normalize_quality, select_allowed_quality


def check_insertions(inserted, before: int, count: int, limit: int) -> None:
    if not 1 <= count <= limit or inserted.count() != count:
        raise AssertionError(f"Expected 1..{limit} signalled list rows, got {count}")
    for offset in range(count):
        row = before + offset
        if inserted.at(offset)[1:] != [row, row]:
            raise AssertionError("rowsInserted does not match the appended video row")


def check_qualities(video: VideoObject, available, selected, premium: bool) -> str:
    from src.backend.clients import yp_Video

    if not isinstance(video.qualities, list) or available != [str(q) for q in video.qualities]:
        raise AssertionError("Displayed qualities differ from the prepared video")
    if selected != (video.selected_quality or ""):
        raise AssertionError("Displayed selection differs from the prepared video")
    if not available:
        # YouPorn's single progressive MP4 has no verifiable resolution.
        source = video.source_video
        if source is not None and isinstance(source, yp_Video) and source.is_hls is False and selected == "":
            return "Direct MP4 with unreported resolution"
        raise AssertionError("Missing video qualities")
    try:
        heights = [normalize_quality(q) for q in video.qualities]
    except (TypeError, ValueError) as error:
        raise AssertionError("Malformed video quality") from error
    if heights != sorted(set(heights)):
        raise AssertionError("Expected distinct ascending video qualities")
    preferred = app_settings.mappings_quality.get(app_settings.quality, "best")
    expected = select_allowed_quality(preferred, video.qualities, premium)
    if selected != expected:
        raise AssertionError(f"Incorrect quality selection, expected {expected or 'no permitted quality'}")
    return f"Qualities {heights}, selected {selected or 'none within the free limit'}"


def check_video_row(backend, model, row: int, directory: Path) -> tuple[VideoObject, str]:
    index = model.index(row, 0)
    job = model.data(index, model.JobIdRole)
    if not isinstance(job, str) or not job.strip():
        raise AssertionError("Missing job ID")
    video = model.get_video(job)
    if video is None or video.identifier != job or video.source_video is None or video.pending_template:
        raise AssertionError("Row has no matching prepared video")
    if not isinstance(video.title, str) or video.title.strip().casefold() in {"", "untitled", "unknown"}:
        raise AssertionError("Missing or placeholder video title")
    if not isinstance(video.author, str) or not video.author.strip():
        raise AssertionError("Missing video author")
    if model.data(index, model.TitleRole) != f"{row + 1}) {video.title}":
        raise AssertionError("Displayed title differs from the prepared video")
    if model.data(index, model.AuthorRole) != video.author:
        raise AssertionError("Displayed author differs from the prepared video")
    if model.data(index, model.StatusRole) != "pending" or model.data(index, model.ProgressRole) != 0:
        raise AssertionError("Prepared video unexpectedly started downloading")
    if video.output_path is None:
        raise AssertionError("Missing video output path")
    path = video.output_path
    if not path.resolve().is_relative_to(directory) or path.exists() or path.is_symlink():
        raise AssertionError("Expected an unused temporary output path")
    if video.length is not None and getattr(video.library_metadata, "media_kind", None) != "image":
        if model.data(index, model.DurationRole) != QCoreApplication.translate("DownloadListModel", "%d min") % video.length:
            raise AssertionError("Displayed duration differs from the prepared video")
    detail = check_qualities(video, model.data(index, model.AvailableQualitiesRole),
                             model.data(index, model.SelectedQualityRole), backend.has_premium_access())
    return video, detail
