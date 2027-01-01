"""Cancellable HLS remuxing for the GUI and CLI queues."""
from __future__ import annotations

import logging
import re
import subprocess
import sys
from collections.abc import Callable
from contextlib import ExitStack
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from threading import Event, Thread

from base_api.modules.errors import DownloadCancelled

from .download_transfer import nonempty_file, successful_report
from .ffmpeg import find_ffmpeg, remux_ts_to_mp4
from .file_integrity import file_fingerprint

# Our minimal FFmpeg build only includes the file protocol. Read the regular
# stderr stats instead of requiring the pipe protocol or a separate ffprobe.
_CLOCK = re.compile(r"\s*(\d{1,8}):([0-5]\d):([0-5]\d)\.(\d{2})")


def _centiseconds(text: str) -> int:
    match = _CLOCK.match(text)
    if not match:
        return 0
    hours, minutes, seconds, fraction = map(int, match.groups())
    return ((hours * 60 + minutes) * 60 + seconds) * 100 + fraction


def _remove_temporary(path: Path):
    try:
        path.unlink(missing_ok=True)
    except OSError:
        logging.getLogger(__name__).warning("Could not remove a temporary remux file")


async def replace_existing_remux(configuration, transfer):
    """Keep the original outside BaseCore's automatic cleanup on HLS failure."""
    original = configuration.path
    target = Path(original)
    if target.is_symlink():
        raise ValueError("A remux destination cannot be a symbolic link")
    previous = file_fingerprint(target)
    with TemporaryDirectory(dir=target.parent, ignore_cleanup_errors=True) as folder:
        staged = Path(folder) / ("video" + target.suffix)
        configuration.path = staged
        try:
            result = await transfer(configuration)
        finally:
            configuration.path = original
        if successful_report(result):
            if not nonempty_file(staged):
                raise RuntimeError("HLS completed without producing a remuxed file")
            if file_fingerprint(target) != previous:
                raise ValueError("The destination changed during remuxing")
            staged.replace(target)
        return result


class RemuxProgress:
    """Callable for DownloadConfigHLS, including providers that copy the config."""

    def __init__(self, report: Callable[[int, int], None], stopped: Callable[[], bool]):
        self.report = report
        self.stopped = stopped

    def __deepcopy__(self, memo):
        return self

    def __call__(self, position, total):
        if self.stopped():
            raise DownloadCancelled("Remux cancelled")
        self.report(position, total)

    def convert(self, source, destination, binary, metadata, thumbnail):
        self(0, 0)
        ffmpeg = find_ffmpeg(binary)
        if not ffmpeg:
            raise FileNotFoundError("FFmpeg executable not found for remuxing")
        target = Path(destination)
        if target.is_symlink() or target.resolve() == Path(source).resolve():
            raise ValueError("Remux requires a separate regular output file")
        target.parent.mkdir(parents=True, exist_ok=True)
        with ExitStack() as files:
            with NamedTemporaryFile(dir=target.parent, suffix=target.suffix or ".mp4", delete=False) as tmp:
                staged = Path(tmp.name)
                files.callback(_remove_temporary, staged)
            if sys.platform == "ios":
                # The iOS FFmpeg path is a linked library. Use the packaged in-process adapter.
                if not remux_ts_to_mp4(source, staged, ffmpeg, metadata=metadata, thumbnail=thumbnail):
                    raise RuntimeError("Native FFmpeg remux failed")
                tagged = metadata is not None or thumbnail is not None
            else:
                tagged = self._convert_with_process(source, staged, ffmpeg, metadata, thumbnail)
            if not staged.stat().st_size:
                raise RuntimeError("FFmpeg produced an empty remux")
            if self.stopped():
                raise DownloadCancelled("Remux cancelled")
            staged.replace(target)
        self.report(1, 1)
        return tagged

    def _convert_with_process(self, source, staged, ffmpeg, metadata, thumbnail):
        tagged = False
        with ExitStack() as files:
            args = [str(ffmpeg), "-nostdin", "-y", "-hide_banner", "-stats", "-stats_period", "0.15",
                    "-i", str(Path(source).resolve())]
            if metadata is not None or thumbnail is not None:
                # Use the same tag normalization and cover selection as the provider.
                from base_api.modules.ffmpeg import _extract_metadata_fields, _extract_thumbnail_bytes

                cover = _extract_thumbnail_bytes(metadata, thumbnail)
                if cover:
                    suffix = ".png" if cover.startswith(b"\x89PNG") else ".jpg"
                    with NamedTemporaryFile(dir=staged.parent, suffix=suffix, delete=False) as tmp:
                        files.callback(_remove_temporary, Path(tmp.name))
                        tmp.write(cover)
                    args += ["-i", tmp.name, "-map", "0:v:0", "-map", "0:a?", "-map", "1:v:0",
                             "-disposition:v:1", "attached_pic"]
                fields = _extract_metadata_fields(metadata)
                tagged = bool(cover or fields)
                for key, value in fields.items():
                    args += ["-metadata", f"{key}={value}"]
            args += ["-c", "copy", "-movflags", "+faststart", str(staged)]
            self._run(args)
        return tagged

    def _run(self, args):
        duration = 0
        last = 0
        with subprocess.Popen(
            args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace",
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        ) as process:
            assert process.stderr is not None  # Always piped above.
            finished = Event()
            cancelled = Event()

            def watch_stop():
                # Reading stderr can block indefinitely during a silent input
                # or a long faststart pass. Killing the child unblocks the reader.
                while not finished.wait(.1):
                    if self.stopped():
                        cancelled.set()
                        process.kill()
                        return

            watcher = Thread(target=watch_stop, name="remux-stop")
            watcher.start()
            try:
                for line in process.stderr:
                    if self.stopped():
                        raise DownloadCancelled("Remux cancelled")
                    if not duration and line.startswith("  Duration: "):
                        duration = _centiseconds(line.removeprefix("  Duration: "))
                    elif duration and line.startswith(("frame=", "size=")) and "time=" in line:
                        position = min(_centiseconds(line.partition("time=")[2]), duration * 99 // 100)
                        if position > last:
                            self(position, duration)
                            last = position
                    elif "Starting second pass: moving the moov atom" in line:
                        self(99, 100)
                        last = duration
                code = process.wait()
                if cancelled.is_set() or self.stopped():
                    raise DownloadCancelled("Remux cancelled")
                if code:
                    raise RuntimeError(f"FFmpeg remux failed with exit code {process.returncode}")
            except BaseException:
                if not cancelled.is_set():
                    process.kill()
                raise
            finally:
                finished.set()
                watcher.join()
