"""Provider download configuration and result checks common to both frontends."""
from __future__ import annotations

import stat
from pathlib import Path

from .file_integrity import stat_fingerprint
from .file_io import run_worker
from .provider_routing import PROVIDER_MODULES, media_provider

RAW_PROVIDERS = frozenset({"eporner", "porntrex", "xfreehd", "empflix", "tnaflix", "porndoe", "redgifs"})
RAW_VIDEO_MODULES = frozenset(PROVIDER_MODULES[name] for name in RAW_PROVIDERS)


def may_save_transport_stream(video, remux: bool) -> bool:
    return not remux and media_provider(video) not in RAW_PROVIDERS


def check_stop(stop_event):
    if stop_event is not None and stop_event.is_set():
        from base_api.modules.errors import DownloadCancelled
        raise DownloadCancelled("Download stopped")


def original_output(output: Path, checkpoint: Path, url: str) -> dict | None:
    """Only new or verified partial files belong to this transfer before it writes."""
    from .download_recovery import owns_partial

    try:
        info = output.lstat()
    except FileNotFoundError:
        return None
    return None if owns_partial(output, checkpoint, url) else stat_fingerprint(info)


def nonempty_file(path: Path, *, original: dict | None = None) -> bool:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    return (stat.S_ISREG(info.st_mode) and info.st_size > 0
            and (original is None or stat_fingerprint(info) != original))


def successful_report(result) -> bool:
    """RAW returns True, HLS returns a completion report."""
    return result is True or (getattr(result, "status", None) == "completed" and not getattr(result, "missing", None))


def completed_download(result, output: Path, *, original: dict | None = None, raw_state: Path | None = None) -> bool:
    return (successful_report(result) and nonempty_file(output, original=original)
            and not (raw_state or Path(f"{output}.raw-state.json")).exists())


async def transfer_media(
    video, output, quality, checkpoint_key, stop_event, *, state_path, segment_dir,
    workers, timeout, retries, remux, metadata, progress, remux_progress,
    cleanup_on_stop=False, keep_segment_dir=False, eporner_account=None, on_raw=None,
):
    """Run one provider attempt, including the same-source MP4 fallback."""
    from base_api import DownloadConfigHLS

    from .download_recovery import discard_changed_hls_quality
    from .media_fallback import can_recover_hls, download, file_config
    from .remux import RemuxProgress

    provider = media_provider(video)
    raw = file_config(
        video, checkpoint_key, quality=quality, path=output, callback=progress("bytes"), no_title=True,
        stop_event=stop_event, max_workers=workers, read_timeout=float(timeout), max_retries=retries,
    )
    check_stop(stop_event)
    if provider in RAW_PROVIDERS:
        if on_raw:
            on_raw()
        if provider == "redgifs":
            from .redgifs import refreshed_url
            source = await refreshed_url(video, quality, stop_event=stop_event)
            return await video.core.legacy_download(source, configuration=raw)
        if provider == "eporner":
            options = {"account": eporner_account} if eporner_account is not None else {}
            return await video.download(raw, mode="h264", **options)
        return await video.download(raw)

    await run_worker(discard_changed_hls_quality, state_path, segment_dir, quality)
    check_stop(stop_event)
    segment_dir.mkdir(parents=True, exist_ok=True)
    state_path.parent.mkdir(parents=True, exist_ok=True)
    hls = DownloadConfigHLS(
        quality=quality, path=output, callback=progress("segments"),
        callback_remux=RemuxProgress(remux_progress, stop_event.is_set),
        no_title=True, stop_event=stop_event, remux=remux, metadata=metadata if remux else None,
        segment_state_path=str(state_path), segment_dir=str(segment_dir), return_report=True,
        cleanup_on_stop=cleanup_on_stop, keep_segment_dir=keep_segment_dir,
    )
    if provider == "youporn":
        return await video.download(hls, backup_configuration=raw)
    if can_recover_hls(video):
        return await download(video, hls, raw, on_raw=on_raw)
    return await video.download(hls)
