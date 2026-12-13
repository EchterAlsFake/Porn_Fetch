"""Guard Android native extraction and Python startup dependencies before publication."""
import io
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path

from src.tests.unit.test_cli_self_update import load_script

checker = load_script("check_android_apk")


def python_bundle(*packages):
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w:gz") as bundle:
        for package in packages:
            entry = tarfile.TarInfo(f"_python_bundle/site-packages/{package}/__init__.pyc")
            entry.size = 6
            bundle.addfile(entry, io.BytesIO(b"module"))
    return output.getvalue()


class AndroidApkTests(unittest.TestCase):
    def test_tor_from_a_different_architecture_is_rejected(self):
        x86 = b"\x7fELF\x01\x01" + bytes(12) + b"\x03\x00"
        with self.assertRaisesRegex(ValueError, "libTor.so.*x86_64"):
            checker.check_tor_abi(x86, "x86_64")

    def test_native_preloads_are_present_and_extractable(self):
        for abi in ("arm64-v8a", "armeabi-v7a", "x86", "x86_64"):
            with self.subTest(abi=abi), tempfile.TemporaryDirectory() as directory:
                apk = Path(directory) / "app.apk"
                with zipfile.ZipFile(apk, "w") as archive:
                    for name in ("libQtCore.abi3.so", "libpyside6.abi3.so", "libshiboken6.abi3.so",
                                 "libpython3.15.so", "libTor.so", "libpornfetch_pocketbase.so", f"libQt6Svg_{abi}.so",
                                 f"libplugins_imageformats_qsvg_{abi}.so",
                                 f"libplugins_iconengines_qsvgicon_{abi}.so"):
                        data = b"native library"
                        if name == "libTor.so":
                            machine = {"arm64-v8a": 183, "armeabi-v7a": 40, "x86": 3, "x86_64": 62}[abi]
                            data = b"\x7fELF" + bytes([2 if "64" in abi else 1, 1]) + bytes(12) + machine.to_bytes(2, "little")
                        archive.writestr(f"lib/{abi}/{name}", data)
                    archive.writestr("assets/pocketbase-legal/modules.json", b"[]")
                    archive.writestr(f"lib/{abi}/libpybundle.so", python_bundle("jwt"))
                checker.check_apk(apk, abi)
                with zipfile.ZipFile(apk, "a") as archive:
                    archive.writestr(f"lib/{abi}/QtCore.abi3.so", b"not extracted on Android 13")
                with self.assertRaisesRegex(ValueError, "Invalid native libraries"):
                    checker.check_apk(apk, abi)

    def test_missing_jwt_stops_publication_even_when_native_libraries_are_valid(self):
        abi = "arm64-v8a"
        with tempfile.TemporaryDirectory() as directory:
            apk = Path(directory) / "app.apk"
            with zipfile.ZipFile(apk, "w") as archive:
                for name in ("libQtCore.abi3.so", "libpyside6.abi3.so", "libshiboken6.abi3.so",
                             "libpython3.15.so", "libTor.so", "libpornfetch_pocketbase.so", f"libQt6Svg_{abi}.so",
                             f"libplugins_imageformats_qsvg_{abi}.so",
                             f"libplugins_iconengines_qsvgicon_{abi}.so"):
                    archive.writestr(f"lib/{abi}/{name}", b"native library")
                archive.writestr("assets/pocketbase-legal/modules.json", b"[]")
                archive.writestr(f"lib/{abi}/libpybundle.so", python_bundle("cryptography", "tuf"))
            with self.assertRaisesRegex(ValueError, "jwt.*PyJWT"):
                checker.check_apk(apk, abi)

    def test_svg_plugins_are_required_before_publication(self):
        abi = "arm64-v8a"
        with tempfile.TemporaryDirectory() as directory:
            apk = Path(directory) / "app.apk"
            with zipfile.ZipFile(apk, "w") as archive:
                for name in ("libQtCore.abi3.so", "libpyside6.abi3.so", "libshiboken6.abi3.so",
                             "libpython3.15.so", "libTor.so", "libpornfetch_pocketbase.so", f"libQt6Svg_{abi}.so"):
                    archive.writestr(f"lib/{abi}/{name}", b"native library")
            with self.assertRaisesRegex(ValueError, "libplugins_imageformats_qsvg"):
                checker.check_apk(apk, abi)

    def test_python314_bindings_rejected_with_python315_runtime_present(self):
        abi = "arm64-v8a"
        with tempfile.TemporaryDirectory() as directory:
            apk = Path(directory) / "app.apk"
            with zipfile.ZipFile(apk, "w") as archive:
                for name in ("libQtCore.abi3.so", "libpyside6.abi3.so", "libshiboken6.abi3.so",
                             "libpython3.15.so", "libTor.so", "libpornfetch_pocketbase.so", f"libQt6Svg_{abi}.so",
                             f"libplugins_imageformats_qsvg_{abi}.so", f"libplugins_iconengines_qsvgicon_{abi}.so"):
                    data = b"libpython3.14.so\x00" if name == "libshiboken6.abi3.so" else b"native library"
                    archive.writestr(f"lib/{abi}/{name}", data)
            with self.assertRaisesRegex(ValueError, "libshiboken6.*incompatible.*3.14"):
                checker.check_apk(apk, abi)
