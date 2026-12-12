"""Apply the small platform adapter to staged base_api, retaining upstream logic."""
import sys
from pathlib import Path

device = Path(__file__).resolve().parent
vendor = Path(sys.argv[1]) if len(sys.argv) > 1 else device / "vendor"
target = vendor / "base_api/modules/ffmpeg.py"
original = target.read_text()
if "from ios_ffmpeg import library_path" in original:
    if not all(name in original for name in ("as native_remux", "as native_tags")):
        raise ValueError("Incomplete iOS FFmpeg adapter")
    raise SystemExit(0)
updated = original.replace(
    '    binary_name = "ffmpeg.exe" if sys.platform == "win32" else "ffmpeg"',
    '    if sys.platform == "ios":\n'
    '        from ios_ffmpeg import library_path\n'
    '        return library_path()\n'
    '    binary_name = "ffmpeg.exe" if sys.platform == "win32" else "ffmpeg"', 1)
needle = '    ffmpeg = find_ffmpeg(ffmpeg_bin, extra_roots=extra_roots)'
updated = updated.replace(needle,
    '    if sys.platform == "ios":\n'
    '        from ios_ffmpeg import remux_ts_to_mp4 as native_remux\n'
    '        return native_remux(input_path, output_path, metadata=metadata, thumbnail=thumbnail)\n'
    + needle, 1)
index = updated.index('def write_metadata_tags(')
updated = updated[:index] + updated[index:].replace(needle,
    '    if sys.platform == "ios":\n'
    '        from ios_ffmpeg import write_metadata_tags as native_tags\n'
    '        return native_tags(path, data, thumbnail=thumbnail)\n'
    + needle, 1)
if updated.count('if sys.platform == "ios":') != 3:
    raise ValueError("Upstream base_api FFmpeg layout changed. Review the iOS adapter.")
compile(updated, str(target), "exec")
target.write_text(updated)
