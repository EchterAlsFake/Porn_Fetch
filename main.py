"""Launcher for the QML desktop and Android applications."""
from __future__ import annotations

import os
import sys


def _fresh_linux_profile() -> None:
    """Isolate a source run before importing Qt. Browser discovery still needs HOME."""
    from pathlib import Path
    from tempfile import mkdtemp

    from src.database.installer import get_default_bin_dir

    if sys.platform != "linux" or "--android" in sys.argv:
        raise SystemExit("--fresh is for Linux desktop source runs.")
    binary = get_default_bin_dir() / "pocketbase"
    if binary.is_file():
        os.environ.setdefault("PORN_FETCH_POCKETBASE_BINARY", str(binary.resolve()))
    directory = Path(mkdtemp(prefix="PornFetch-test-", dir=Path.home()))
    for kind in ("CONFIG", "CACHE", "DATA", "STATE"):
        os.environ[f"XDG_{kind}_HOME"] = str(directory / kind.lower())
    os.environ["PORN_FETCH_LOG_DIR"] = str(directory / "logs")
    (directory / "Downloads").mkdir()
    (directory / "config").mkdir()
    (directory / "config" / "user-dirs.dirs").write_text(
        f'XDG_DOWNLOAD_DIR="$HOME/{directory.name}/Downloads"\n', encoding="utf-8"
    )
    # Relative database paths must be private too. A restart stays in this profile.
    sys.argv[0] = str(Path(__file__).resolve())
    sys.argv.remove("--fresh")
    os.chdir(directory)
    print(f"Fresh Porn Fetch profile: {directory}", flush=True)


# Ensure mobile flag is set on Android environments
if (
    "ANDROID_ARGUMENT" in os.environ
    or "ANDROID_BOOTSTRAP" in os.environ
    or hasattr(sys, "getandroidapilevel")
    or sys.platform == "android"
) and "--android" not in sys.argv:
    sys.argv.append("--android")

if __name__ == "__main__" and "--smoke-test" in sys.argv:
    from src.backend.packaging_smoke import run_isolated_smoke

    raise SystemExit(run_isolated_smoke())

if __name__ == "__main__" and "--fresh" in sys.argv:
    _fresh_linux_profile()

from src.backend.application_startup import main  # noqa: E402

if __name__ == "__main__":
    main()
else:
    # Preserve the Python API without loading GUI dependencies for command-line flags.
    from src.backend.application import Backend, ProcessVideos

    __all__ = ["Backend", "ProcessVideos", "main"]
