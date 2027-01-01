"""CLI template and paused-job adapter for shared destination selection."""
from __future__ import annotations

from pathlib import Path

from src.shared.download_options import video_file_path, video_output_path
from src.shared.download_transfer import may_save_transport_stream
from src.shared.library_export import ExportOptions
from src.shared.media import VideoObject
from src.shared.output_targets import OutputTargets as SharedTargets

from .download_state import PausedStore, has_resume_state, valid_paused_job
from .settings import CliSettings


def check_paused(paused, url: str, target: Path, kind: str) -> bool:
    if not paused:
        return False
    resolved = target.resolve()
    matched = False
    for item in paused:
        if valid_paused_job(item) and Path(item["target"]).resolve() == resolved:
            if item["url"] != url or item.get("kind", "video") != kind:
                raise ValueError("Another paused download uses this destination")
            matched = True
    return matched


class OutputTargets(SharedTargets):
    def video(self, media: VideoObject, settings: CliSettings, premium: bool, *,
              resume: Path | None = None, job_url: str | None = None) -> Path:
        original = resume or video_file_path(
            video_output_path(media, media.index or 1, settings.path_template, settings.output_path),
            media.source_video, bounded=False,
        )
        options = ExportOptions.from_settings(settings) if premium else ExportOptions()
        saved, blocked = set(), []
        for item in PausedStore().load():
            if not valid_paused_job(item):
                continue
            if item["url"] == (job_url or media.url) and item.get("kind", "video") == "video":
                saved.add(Path(item["target"]).resolve())
            else:
                blocked.append(Path(item["target"]))

        def has_state(path: Path) -> bool:
            return resume is not None or (bool(saved) and path.resolve() in saved) or has_resume_state(path)

        from src.shared.ffmpeg import has_ffmpeg

        return self.reserve_video(original, media, options, has_state, blocked=tuple(blocked),
                                  unremuxed=may_save_transport_stream(media.source_video, has_ffmpeg()),
                                  skip_existing=settings.skip_existing)


def output_path_for(media: VideoObject, settings: CliSettings, *, premium: bool = False,
                    job_url: str | None = None) -> Path:
    return OutputTargets().video(media, settings, premium, job_url=job_url)
