"""Validate iOS native linkage and bundled startup dependencies."""

import plistlib
import runpy
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import call, patch

ROOT = Path(__file__).resolve().parents[3]
checks = runpy.run_path(str(ROOT / "packaging/check_ios_app.py"))
check_app = checks["check_app"]
check_linkage = checks["check_linkage"]


class IOSAppTests(unittest.TestCase):
    def test_linkage_uses_plist_executable_and_requires_vault_and_frameworks(self):
        libraries = "".join(f"/System/Library/Frameworks/{name}.framework/{name} (compatibility version 1.0)\n"
                            for name in ("Security", "LocalAuthentication", "UserNotifications"))
        symbol = "000000010234abcd T _pf_vault_key\n"
        with tempfile.TemporaryDirectory() as temporary, patch("subprocess.check_output") as run:
            app = Path(temporary) / "PornFetch.app"
            app.mkdir()
            binary = app / "PornFetch_bin"
            (app / "Info.plist").write_bytes(plistlib.dumps({"CFBundleExecutable": binary.name}, fmt=plistlib.FMT_BINARY))
            with self.assertRaisesRegex(ValueError, "missing iOS bundle executable"):
                check_linkage(app)
            run.assert_not_called()
            binary.touch()
            run.side_effect = [symbol, libraries]
            check_linkage(app)
            self.assertEqual(run.call_args_list, [
                call(["xcrun", "nm", "-gU", binary], text=True),
                call(["xcrun", "otool", "-L", binary], text=True),
            ])
            run.side_effect = [symbol.replace("_key", "_key_other")]
            with self.assertRaisesRegex(ValueError, "vault entry point"):
                check_linkage(app)
            run.side_effect = [symbol, libraries.replace("Security", "Other")]
            with self.assertRaisesRegex(ValueError, "framework: Security"):
                check_linkage(app)

    def test_pyjwt_reaches_the_app_and_ipa_with_distribution_metadata(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            app = root / "Payload/PornFetch.app"
            jwt = app / "packages/jwt"
            jwt.mkdir(parents=True)
            for name in ("__init__", "api_jwt", "api_jws", "algorithms"):
                (jwt / f"{name}.py").write_text("# PyJWT module\n")
            metadata = app / "packages/PyJWT-2.15.1.dist-info/METADATA"
            metadata.parent.mkdir()
            metadata.write_text("Name: PyJWT\nVersion: 2.15.1\n")
            (app / "Info.plist").write_bytes(plistlib.dumps({"CFBundleExecutable": "PornFetch_bin"}))
            with self.assertRaisesRegex(ValueError, "iOS Tor framework"):
                check_app(app)
            tor = app / "Frameworks/_ios_tor.framework/_ios_tor"
            tor.parent.mkdir(parents=True)
            tor.write_bytes(b"_PyInit__ios_tor")
            marker = app / "packages/_ios_tor.cpython-315-iphoneos.fwork"
            marker.write_text("Frameworks/_ios_tor.framework/_ios_tor")
            with self.assertRaisesRegex(ValueError, "Missing iOS Tor notice"):
                check_app(app)
            legal = app / "packages/tor-legal"
            legal.mkdir()
            for name in ("tor.txt", "iCepa.txt", "libevent.txt", "openssl.txt", "sources.json"):
                (legal / name).write_text(name)
            check_app(app)
            ipa = root / "app.ipa"
            with zipfile.ZipFile(ipa, "w") as archive:
                for path in app.rglob("*"):
                    if path.is_file():
                        archive.write(path, path.relative_to(root).as_posix())
            check_app(ipa)
            metadata.unlink()
            with self.assertRaisesRegex(ValueError, "PyJWT distribution metadata"):
                check_app(app)

    def test_snapshot_without_jwt_fails_even_when_the_host_has_pyjwt(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            app = root / "Payload/PornFetch.app"
            packages = app / "packages"
            packages.mkdir(parents=True)
            (app / "Info.plist").write_bytes(plistlib.dumps({"CFBundleExecutable": "PornFetch_bin"}))
            with self.assertRaisesRegex(ValueError, "jwt.*PyJWT"):
                check_app(app)
            ipa = root / "app.ipa"
            with zipfile.ZipFile(ipa, "w") as archive:
                archive.write(app / "Info.plist", "Payload/PornFetch.app/Info.plist")
            with self.assertRaisesRegex(ValueError, "jwt.*PyJWT"):
                check_app(ipa)


if __name__ == "__main__":
    unittest.main()
