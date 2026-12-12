"""Live HLS remux progress for the desktop and mobile queues."""
from __future__ import annotations

import re
import subprocess
import sys
from collections.abc import Callable
from contextlib import ExitStack
from pathlib import Path
from tempfile import NamedTemporaryFile

from base_api.modules.errors import DownloadCancelled

from .ffmpeg import find_ffmpeg

# Our minimal FFmpeg build only includes the file protocol. Read the regular
# stderr stats instead of requiring the pipe protocol or a separate ffprobe.
_CLOCK = re.compile(r"(\d+):(\d+):(\d+)\.(\d{2})")


def _centiseconds(text: str) -> int:
    match = _CLOCK.match(text)
    if not match:
        return 0
    hours, minutes, seconds, fraction = map(int, match.groups())
    return ((hours * 60 + minutes) * 60 + seconds) * 100 + fraction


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
        target = Path(destination).resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        with ExitStack() as files:
            args = [str(ffmpeg), "-nostdin", "-y", "-hide_banner", "-stats", "-stats_period", "0.15",
                    "-i", str(Path(source).resolve())]
            if metadata is not None or thumbnail is not None:
                # Use the same tag normalization and cover selection as the provider.
                from base_api.modules.ffmpeg import _extract_metadata_fields, _extract_thumbnail_bytes

                cover = _extract_thumbnail_bytes(metadata, thumbnail)
                if cover:
                    suffix = ".png" if cover.startswith(b"\x89PNG") else ".jpg"
                    with NamedTemporaryFile(dir=target.parent, suffix=suffix, delete=False) as tmp:
                        files.callback(Path(tmp.name).unlink, missing_ok=True)
                        tmp.write(cover)
                    args += ["-i", tmp.name, "-map", "0:v:0", "-map", "0:a?", "-map", "1:v:0",
                             "-disposition:v:1", "attached_pic"]
                for key, value in _extract_metadata_fields(metadata).items():
                    args += ["-metadata", f"{key}={value}"]
            args += ["-c", "copy", "-movflags", "+faststart", str(target)]
            self._run(args)
        return metadata is not None or thumbnail is not None

    def _run(self, args):
        duration = 0
        with subprocess.Popen(
            args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace",
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        ) as process:
            assert process.stderr is not None  # Always piped above.
            try:
                for line in process.stderr:
                    if self.stopped():
                        raise DownloadCancelled("Remux cancelled")
                    if not duration and line.startswith("  Duration: "):
                        duration = _centiseconds(line.removeprefix("  Duration: "))
                    elif duration and line.startswith(("frame=", "size=")) and "time=" in line:
                        position = _centiseconds(line.partition("time=")[2])
                        if position:
                            self(position, duration)
                    elif "Starting second pass: moving the moov atom" in line:
                        self(99, 100)
                if process.wait():
                    raise RuntimeError(f"FFmpeg remux failed with exit code {process.returncode}")
            except BaseException:
                process.kill()
                raise
        self(1, 1)
