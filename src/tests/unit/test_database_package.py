"""The database API, isolated build imports and the released migration sequence."""
import hashlib
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from src import database
from src.database import constants, core, creators, installer, integrity, legacy, migrations

ROOT = Path(__file__).resolve().parents[3]


class DatabasePackageTests(unittest.TestCase):
    def test_collection_names_and_packaging_do_not_need_application_dependencies(self):
        code = """
import sys
from src.database import PocketBaseError, core
from src.database.constants import VIDEO_COLLECTION
from src.database.installer import resolve_platform
assert VIDEO_COLLECTION == "video_records"
assert core.PocketBaseError is PocketBaseError
assert resolve_platform("windows", "amd64")[2] == "pocketbase.exe"
assert "src.database.tracker" not in sys.modules
assert "sqlite3" not in sys.modules
"""
        for args in (["-c", code], ["packaging/generate_repository.py", "--help"]):
            result = subprocess.run([sys.executable, "-E", "-S", *args], cwd=ROOT, timeout=15,
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_compatibility_exports_resolve_to_the_same_implementations(self):
        for name in core.__all__:
            owner = legacy if name.startswith("_") else database
            self.assertIs(getattr(core, name), getattr(owner, name))
        self.assertIs(database.install_pocketbase_async, installer.install_pocketbase_async)
        self.assertTrue(issubclass(database.PocketBaseStartupError, database.PocketBaseError))
        for name in database.__all__:
            self.assertIsNotNone(getattr(database, name))

    def test_migrations_are_ordered_and_released_files_remain_unchanged(self):
        # PocketBase uses filenames as the migration ledger. Change schemas by
        # appending a new entry so upgrades and clean installs stay equivalent.
        released = [
            ("202608280000_create_download_tracking.js",
             "d79a65c6dc8d1a74d81b9f1c745f9334d33c8161610e040eed610e0a324fde11"),
            ("202611140000_creator_dashboard.js",
             "f9447dc52a2a433eadb3c1067c3d3e6048d4484f4f0126245b6130e143ab7701"),
            ("202611160000_creator_library.js",
             "309a7be420d8a57d6a4008deb2f93ccaa4f7a8dcc300f8f8cd6c84b10a45fb59"),
            ("202611180000_creator_scan_progress.js",
             "b3bce65ef2077078856b934afae6eb8ba30765773a6949e86bfe37ace23b06ef"),
            ("202611190000_download_integrity.js",
             "b67dd0d8f709b7159f42d827a6e93009c840a8559aeda6bf5b1bd71e6007e452"),
            ("202611200000_integrity_fingerprint.js",
             "e83f7181e3c5a2df6cb73142a02b8324384ed690112281fc326a2b1862f80753"),
        ]
        names = [name for name, _ in migrations.MIGRATIONS]
        self.assertEqual(names, sorted(set(names)))
        for name in names:
            self.assertRegex(name, r"^[0-9]{12}_[a-z0-9_]+\.js$")
        self.assertEqual([(name, hashlib.sha256(source.encode()).hexdigest())
                          for name, source in migrations.MIGRATIONS[:len(released)]], released)
        self.assertEqual((constants.MIGRATION_NAME, constants._SCHEMA_MIGRATION), migrations.HISTORY)
        self.assertEqual((constants.CREATOR_MIGRATION_NAME, constants.CREATOR_MIGRATION), migrations.CREATOR_DASHBOARD)
        self.assertEqual((creators.MIGRATION_NAME, creators.MIGRATION), migrations.CREATOR_LIBRARY)
        self.assertEqual((creators.POLISH_MIGRATION_NAME, creators.POLISH_MIGRATION), migrations.SCAN_PROGRESS)
        self.assertEqual((integrity.MIGRATION_NAME, integrity.MIGRATION), migrations.DOWNLOAD_INTEGRITY)
        self.assertEqual((integrity.FINGERPRINT_MIGRATION_NAME, integrity.FINGERPRINT_MIGRATION),
                         migrations.INTEGRITY_FINGERPRINT)

    def test_prepared_files_match_the_registry_and_are_isolated_from_callers(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            service = database.PocketBaseService(root / "data")
            service.migration_sources().clear()
            service._prepare(root)
            staged = {p.name: p.read_bytes() for p in (root / "migrations").iterdir()}
            self.assertEqual(staged, {name: source.encode() for name, source in migrations.MIGRATIONS})
