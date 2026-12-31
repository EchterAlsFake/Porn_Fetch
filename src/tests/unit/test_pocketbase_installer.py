"""Unit tests for PocketBase installer, platform resolution, and automated installation flows."""
from __future__ import annotations

import asyncio
import hashlib
import io
import runpy
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch

from scripts.fetch_pocketbase import download_pocketbase
from src.database.errors import PocketBaseError
from src.database.installer import (
    check_system_path,
    download_and_extract_pocketbase,
    get_default_bin_dir,
    get_pocketbase_download_url,
    install_pocketbase,
    install_pocketbase_async,
    resolve_platform,
    verify_pocketbase_binary,
)
from src.shared import pocketbase_release
from src.shared.errors import SNILeak
from src.shared.pocketbase_release import DEFAULT_POCKETBASE_VERSION, release


class PocketBasePlatformResolutionTests(unittest.TestCase):
    def test_resolve_linux_amd64(self):
        os_label, arch_label, bin_name = resolve_platform("Linux", "x86_64")
        self.assertEqual(os_label, "linux")
        self.assertEqual(arch_label, "amd64")
        self.assertEqual(bin_name, "pocketbase")

    def test_resolve_linux_arm64(self):
        os_label, arch_label, bin_name = resolve_platform("linux", "aarch64")
        self.assertEqual(os_label, "linux")
        self.assertEqual(arch_label, "arm64")
        self.assertEqual(bin_name, "pocketbase")

    def test_resolve_windows_amd64(self):
        os_label, arch_label, bin_name = resolve_platform("Windows", "AMD64")
        self.assertEqual(os_label, "windows")
        self.assertEqual(arch_label, "amd64")
        self.assertEqual(bin_name, "pocketbase.exe")

    def test_resolve_windows_arm64(self):
        os_label, arch_label, bin_name = resolve_platform("win32", "arm64")
        self.assertEqual(os_label, "windows")
        self.assertEqual(arch_label, "arm64")
        self.assertEqual(bin_name, "pocketbase.exe")

    def test_resolve_macos_arm64(self):
        os_label, arch_label, bin_name = resolve_platform("Darwin", "arm64")
        self.assertEqual(os_label, "darwin")
        self.assertEqual(arch_label, "arm64")
        self.assertEqual(bin_name, "pocketbase")

    def test_resolve_macos_x64(self):
        os_label, arch_label, bin_name = resolve_platform("macos", "x86_64")
        self.assertEqual(os_label, "darwin")
        self.assertEqual(arch_label, "amd64")
        self.assertEqual(bin_name, "pocketbase")

    def test_unsupported_os_raises(self):
        with self.assertRaises(PocketBaseError):
            resolve_platform("Solaris", "x86_64")

    def test_unsupported_arch_raises(self):
        with self.assertRaises(PocketBaseError):
            resolve_platform("Linux", "mips64")

    def test_download_url_format(self):
        url, bin_name = get_pocketbase_download_url("0.40.4", "linux", "x86_64")
        expected = "https://github.com/pocketbase/pocketbase/releases/download/v0.40.4/pocketbase_0.40.4_linux_amd64.zip"
        self.assertEqual(url, expected)
        self.assertEqual(bin_name, "pocketbase")


class PocketBaseInstallerTests(unittest.TestCase):
    def test_check_system_path_found(self):
        with tempfile.NamedTemporaryFile(suffix=".exe" if sys.platform == "win32" else "", delete=False) as tmp:
            tmp_path = Path(tmp.name)
        try:
            if sys.platform != "win32":
                tmp_path.chmod(0o755)
            with patch("shutil.which", return_value=str(tmp_path)):
                found = check_system_path()
                self.assertIsNotNone(found)
                self.assertEqual(found, tmp_path.resolve())
        finally:
            tmp_path.unlink(missing_ok=True)

    def test_check_system_path_missing(self):
        with patch("shutil.which", return_value=None):
            found = check_system_path()
            self.assertIsNone(found)

    def test_get_default_bin_dir(self):
        bin_dir = get_default_bin_dir()
        self.assertIsInstance(bin_dir, Path)
        self.assertTrue(str(bin_dir).endswith("bin"))

    def test_verify_binary_missing_file_raises(self):
        with self.assertRaises(PocketBaseError):
            verify_pocketbase_binary(Path("/path/to/nonexistent/pocketbase"))

    def test_verify_binary_success(self):
        with tempfile.NamedTemporaryFile(suffix=".exe" if sys.platform == "win32" else "", delete=False) as tmp:
            tmp_path = Path(tmp.name)
        try:
            if sys.platform != "win32":
                tmp_path.chmod(0o755)
            with patch("subprocess.run") as mock_run:
                mock_run.return_value = MagicMock(returncode=0, stdout="pocketbase version 0.40.4\n", stderr="")
                ver = verify_pocketbase_binary(tmp_path)
                self.assertEqual(ver, "pocketbase version 0.40.4")
        finally:
            tmp_path.unlink(missing_ok=True)

    def test_invalid_or_incompatible_version_is_rejected(self):
        for text in ("", "other version 0.40.4", "pocketbase version 0.39.9", "pocketbase version 0.40.3"):
            with self.subTest(text=text), patch("subprocess.run", return_value=MagicMock(returncode=0, stdout=text)):
                with self.assertRaises(PocketBaseError):
                    verify_pocketbase_binary(Path(sys.executable), expected_version="0.40.4")

    def test_install_pocketbase_uses_path(self):
        with tempfile.NamedTemporaryFile(suffix=".exe" if sys.platform == "win32" else "", delete=False) as tmp:
            tmp_path = Path(tmp.name)
        try:
            if sys.platform != "win32":
                tmp_path.chmod(0o755)
            with patch("src.database.installer.check_system_path", return_value=tmp_path):
                with patch("src.database.installer.verify_pocketbase_binary", return_value="v0.40.4"):
                    path, source = install_pocketbase(force_download=False)
                    self.assertEqual(path, tmp_path)
                    self.assertEqual(source, "path")
        finally:
            tmp_path.unlink(missing_ok=True)


class UniversalBuildTests(unittest.TestCase):
    def test_universal_build_only_replaces_the_target_after_lipo_succeeds(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        target = root / "pocketbase"
        target.write_bytes(b"old")
        script = Path(__file__).resolve().parents[3] / "packaging/fetch_pocketbase.py"
        args = ["--platform", "macos", "--arch", "universal2", "--dest", str(root)]

        def download(system, arch, directory, version):
            self.assertEqual((system, version), ("darwin", DEFAULT_POCKETBASE_VERSION))
            binary = directory / "pocketbase"
            binary.write_bytes(arch.encode())
            return binary

        def combine(command, check):
            self.assertTrue(check)
            self.assertEqual(target.read_bytes(), b"old")
            Path(command[3]).write_bytes(b"+".join(Path(item).read_bytes() for item in command[4:]))

        with patch("scripts.fetch_pocketbase.download_pocketbase", side_effect=download), \
                patch("shutil.which", return_value="lipo"), patch("logging.basicConfig"), \
                patch("subprocess.run") as lipo:
            main = runpy.run_path(str(script))["main"]
            lipo.side_effect = subprocess.CalledProcessError(1, "lipo")
            with self.assertRaises(subprocess.CalledProcessError):
                main(args)
            self.assertEqual(target.read_bytes(), b"old")
            lipo.side_effect = combine
            self.assertEqual(main(args), 0)
        self.assertEqual(target.read_bytes(), b"x86_64+arm64")
        self.assertEqual(list(root.iterdir()), [target])


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.dest = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.asset = release("linux", "amd64", DEFAULT_POCKETBASE_VERSION)
        self.target = self.dest / "pocketbase"
        self.target.write_bytes(b"previous")
        self.session = self.enterContext(patch("curl_cffi.requests.Session")).return_value.__enter__.return_value
        self.response = self.session.stream.return_value.__enter__.return_value
        self.response.status_code = 200
        self.verify = self.enterContext(patch("src.database.installer.verify_pocketbase_binary"))
        self.archive = self.provide("pocketbase")

    def provide(self, name):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr(name, b"new executable")
        data = buffer.getvalue()
        self.response.headers = {"Content-Length": str(len(data))}
        self.response.iter_content.return_value = [data[:5], data[5:]]
        self.enterContext(patch.dict(pocketbase_release.CHECKSUMS, {
            self.asset.url.rsplit("/", 1)[1]: hashlib.sha256(data).hexdigest(),
        }))
        return data

    def install(self, **kwargs):
        return download_and_extract_pocketbase(self.dest, os_name="linux", machine="x64", **kwargs)

    def assert_preserved(self):
        self.assertEqual(self.target.read_bytes(), b"previous")
        self.assertEqual(list(self.dest.iterdir()), [self.target])

    def test_verify_before_replace_and_report_progress(self):
        def verify(path, *, expected_version):
            self.assertEqual(path.parent.parent, self.dest)
            self.assertEqual(self.target.read_bytes(), b"previous")
            self.assertEqual(path.read_bytes(), b"new executable")
            self.assertEqual(expected_version, DEFAULT_POCKETBASE_VERSION)
        self.verify.side_effect = verify
        progress = []
        self.assertEqual(self.install(progress_callback=lambda done, total: progress.append((done, total))), self.target)
        self.verify.assert_called_once()
        self.assertEqual(self.target.read_bytes(), b"new executable")
        self.assertEqual(progress, [(5, len(self.archive)), (len(self.archive), len(self.archive))])
        self.assertEqual(list(self.dest.iterdir()), [self.target])

    def test_checksum_failure_precedes_extraction_and_execution(self):
        self.response.iter_content.return_value = [b"x" * len(self.archive)]
        with patch("zipfile.ZipFile") as extract, self.assertRaisesRegex(PocketBaseError, "checksum"):
            self.install()
        extract.assert_not_called()
        self.verify.assert_not_called()
        self.assert_preserved()

    def test_failed_version_check_and_late_cancellation_preserve_install(self):
        stop = threading.Event()
        self.verify.side_effect = PocketBaseError("incompatible")
        with self.assertRaises(PocketBaseError):
            self.install()
        self.assert_preserved()
        self.verify.side_effect = lambda *args, **kwargs: stop.set()
        with self.assertRaises(asyncio.CancelledError):
            self.install(stop=stop)
        self.assert_preserved()

    def test_reject_declared_and_streamed_size_errors(self):
        for size in ("0", "bogus", "3", str(len(self.archive) + 1), str(1024**3)):
            self.response.headers = {"Content-Length": size}
            with self.subTest(size=size), self.assertRaises(PocketBaseError):
                self.install()
            self.assert_preserved()
        self.response.headers = {}
        with patch.object(pocketbase_release, "_MAX_ARCHIVE", 4), self.assertRaises(PocketBaseError):
            self.install()
        self.verify.assert_not_called()

    def test_invalid_archive_members_do_not_create_files(self):
        link = zipfile.ZipInfo("pocketbase")
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        for member in ("../pocketbase", "nested/pocketbase", link):
            self.provide(member)
            with self.subTest(member=member), self.assertRaises(PocketBaseError):
                self.install()
            self.assert_preserved()
        self.verify.assert_not_called()

    def test_redirect_requires_https_before_second_request(self):
        self.response.status_code = 302
        self.response.headers = {"Location": "http://example.test/asset.zip"}
        with self.assertRaises(SNILeak):
            self.install()
        self.session.stream.assert_called_once()
        self.assert_preserved()

    def test_unpinned_versions_fail_before_network_access(self):
        for version in ("0.1.1", "vv0.40.4", "../other"):
            with self.subTest(version=version), self.assertRaises(PocketBaseError):
                self.install(version=version)
        self.session.stream.assert_not_called()
        self.assert_preserved()

    def test_build_fetcher_uses_same_pins_without_running_target(self):
        with patch("urllib.request.urlopen") as open_url:
            response = open_url.return_value.__enter__.return_value
            response.headers = {}
            response.status = 200
            response.geturl.return_value = self.asset.url
            response.read.side_effect = [b"invalid", b"", self.archive, b""]
            with self.assertRaisesRegex(ValueError, "checksum"):
                download_pocketbase("linux", "x86_64", self.dest)
            self.assert_preserved()
            self.assertEqual(download_pocketbase("linux", "amd64", self.dest), self.target)
            self.assertEqual(self.target.read_bytes(), b"new executable")
        self.verify.assert_not_called()


class AsyncInstallTests(unittest.IsolatedAsyncioTestCase):
    async def test_cancel_stops_and_joins_installer(self):
        entered, finished = threading.Event(), threading.Event()

        def install(*, force_download, stop):
            entered.set()
            if stop.wait(3):
                finished.set()
            raise asyncio.CancelledError

        with patch("src.database.installer.install_pocketbase", side_effect=install):
            task = asyncio.create_task(install_pocketbase_async())
            self.assertTrue(await asyncio.to_thread(entered.wait, 2))
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            self.assertTrue(finished.is_set())


if __name__ == "__main__":
    unittest.main()
