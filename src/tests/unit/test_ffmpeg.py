"""Offline media checks, explicitly enabled for freshly built FFmpeg executables."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from src.shared.ffmpeg import remux_ts_to_mp4, write_metadata_tags

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures/ffmpeg"
TEST_BINARY = os.environ.get("PORN_FETCH_TEST_FFMPEG")


@unittest.skipUnless(TEST_BINARY, "Set PORN_FETCH_TEST_FFMPEG to check a freshly built executable")
class MinimalFFmpegTests(unittest.TestCase):
    def setUp(self):
        self.binary = Path(TEST_BINARY).resolve()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.output = Path(self.temp.name) / "video.mp4"
        remux_ts_to_mp4(FIXTURES / "sample.ts", self.output, self.binary)

    def inspect(self):
        result = subprocess.run([str(self.binary), "-hide_banner", "-i", str(self.output)],
                                capture_output=True, text=True)
        return result.stderr

    @unittest.skipUnless(sys.platform == "win32", "Requires Windows standard handles")
    def test_remux_and_tags_without_an_inherited_console(self):
        script = r'''
import ctypes
import sys
from ctypes import wintypes
from pathlib import Path
from src.shared.ffmpeg import remux_ts_to_mp4, write_metadata_tags

kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
kernel32.SetStdHandle.argtypes = [wintypes.DWORD, wintypes.HANDLE]
kernel32.SetStdHandle.restype = wintypes.BOOL
if not kernel32.SetStdHandle(wintypes.DWORD(-10), wintypes.HANDLE(-1)):
    raise ctypes.WinError(ctypes.get_last_error())
binary, source, destination = map(Path, sys.argv[1:])
assert remux_ts_to_mp4(source, destination, binary)
assert write_metadata_tags(destination, {'title': 'Windowless remux'}, binary)
assert destination.stat().st_size > 0
print('Windowless remux and metadata passed')
'''
        result = subprocess.run(
            [sys.executable, "-c", script, str(self.binary), str(FIXTURES / "sample.ts"),
             str(Path(self.temp.name) / "windowless.mp4")],
            stdin=subprocess.DEVNULL, capture_output=True, text=True,
            creationflags=subprocess.CREATE_NO_WINDOW, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Windowless remux and metadata passed", result.stdout)

    def test_ts_remux_preserves_audio_and_video_with_faststart(self):
        description = self.inspect()
        self.assertIn("Video: h264", description)
        self.assertIn("Audio: aac", description)
        data = self.output.read_bytes()
        self.assertLess(data.index(b"moov"), data.index(b"mdat"))

    def test_metadata_and_jpeg_png_covers(self):
        for name in ("cover.jpg", "cover.png"):
            with self.subTest(cover=name), patch.dict(os.environ, {"PORN_FETCH_FFMPEG_BINARY": str(self.binary)}):
                metadata = SimpleNamespace(title="Tiny remux sample", author="Test artist",
                                           thumbnail_data=(FIXTURES / name).read_bytes())
                self.assertTrue(write_metadata_tags(self.output, metadata))
                description = self.inspect()
                self.assertIn("Tiny remux sample", description)
                self.assertIn("Test artist", description)
                self.assertIn("attached pic", description)
                self.assertIn("Audio: aac", description)

    def test_cli_callback_remux_keeps_metadata_and_thumbnail(self):
        from base_api.modules.config import RuntimeConfig

        from src.shared.tor_transport import MediaCore

        core = MediaCore(RuntimeConfig())
        core.configuration.ffmpeg_path = str(self.binary)
        source = FIXTURES / "sample.ts"
        self.output = self.output.with_name("cli.mp4")
        events = []
        self.assertTrue(core._convert_ts_to_mp4(
            source, self.output, lambda done, total: events.append((done, total)),
            metadata={"title": "CLI remux"}, thumbnail=(FIXTURES / "cover.png").read_bytes(),
        ))
        size = source.stat().st_size
        self.assertIn((size, size), events)
        info = self.inspect()
        self.assertIn("CLI remux", info)
        self.assertIn("attached pic", info)
        self.assertIn("Audio: aac", info)

    def test_progress_remux_keeps_single_pass_metadata_cover_and_faststart(self):
        from base_api.modules.config import RuntimeConfig

        from src.shared.remux import RemuxProgress
        from src.shared.tor_transport import MediaCore

        core = MediaCore(RuntimeConfig())
        core.configuration.ffmpeg_path = str(self.binary)
        events = []
        callback = RemuxProgress(lambda *event: events.append(event), lambda: False)
        data = SimpleNamespace(title="Remux progress", thumbnail_data=(FIXTURES / "cover.png").read_bytes())
        self.assertTrue(core._convert_ts_to_mp4(FIXTURES / "sample.ts", self.output, callback, metadata=data))
        self.assertEqual(events[0], (0, 0))
        self.assertEqual(events[-1], (1, 1))
        info = self.inspect()
        self.assertIn("Remux progress", info)
        self.assertIn("attached pic", info)
        self.assertIn("Audio: aac", info)
        output = self.output.read_bytes()
        self.assertLess(output.index(b"moov"), output.index(b"mdat"))
        self.assertEqual(list(self.output.parent.iterdir()), [self.output])

    def test_single_pass_ts_remux_with_metadata_and_covers(self):
        for name in ("cover.jpg", "cover.png"):
            with self.subTest(cover=name):
                single_pass_out = Path(self.temp.name) / f"single_{name}.mp4"
                metadata = SimpleNamespace(
                    title="Single-pass HLS remux",
                    author="Test artist",
                    tags=["hls", "single-pass"],
                    publish_date="2026-10-16",
                    url="https://example.com/v/42",
                    thumbnail_data=(FIXTURES / name).read_bytes(),
                )
                metadata_written = remux_ts_to_mp4(
                    FIXTURES / "sample.ts",
                    single_pass_out,
                    self.binary,
                    metadata=metadata,
                )
                self.assertTrue(metadata_written)
                result = subprocess.run(
                    [str(self.binary), "-hide_banner", "-i", str(single_pass_out)],
                    capture_output=True,
                    text=True,
                )
                description = result.stderr
                self.assertIn("Single-pass HLS remux", description)
                self.assertIn("Test artist", description)
                self.assertIn("attached pic", description)
                self.assertIn("Video: h264", description)
                self.assertIn("Audio: aac", description)
                data = single_pass_out.read_bytes()
                self.assertLess(data.index(b"moov"), data.index(b"mdat"))


class RemuxStatsTests(unittest.TestCase):
    def test_live_timestamps_and_cancellation_terminate_the_worker(self):
        from base_api.modules.errors import DownloadCancelled

        from src.shared.remux import RemuxProgress

        events = []
        callback = RemuxProgress(lambda *event: events.append(event), lambda: bool(events))
        with patch("src.shared.remux.subprocess.Popen") as popen:
            process = popen.return_value.__enter__.return_value
            process.stderr = iter(["  Duration: 00:01:30.25, start: 1.4\n",
                                   "frame= 323 size=123KiB time=00:00:12.50 bitrate=0\n",
                                   "frame= 342 size=456KiB time=00:00:14.25 bitrate=0\n"])
            with self.assertRaises(DownloadCancelled):
                callback._run(["ffmpeg"])
            process.kill.assert_called_once()
        self.assertEqual(events, [(1250, 9025)])


if __name__ == "__main__":
    unittest.main()
