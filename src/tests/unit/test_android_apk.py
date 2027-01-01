"""Guard Android native extraction and Python startup dependencies before publication."""
import io
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path

from src.tests.unit.test_cli_self_update import load_script

checker = load_script("check_android_apk")


def elf_header(abi):
    machine = {"arm64-v8a": 183, "armeabi-v7a": 40, "x86": 3, "x86_64": 62}[abi]
    return b"\x7fELF" + bytes([2 if "64" in abi else 1, 1]) + bytes(12) + machine.to_bytes(2, "little")


def python_bundle(*packages, abi=None, stale=None):
    files = {f"{package}/__init__.pyc": b"module" for package in packages}
    if abi:
        files["curl_cffi/_wrapper.so"] = elf_header(abi) + (b"" if stale == "native" else b"\0pf_require_hybrid_tls\0")
        files["curl_cffi/curl.pyc"] = b"module" if stale == "python" else b"pf_require_hybrid_tls"
        if stale != "missing-crypto":
            files["cryptography/hazmat/bindings/_rust.so"] = elf_header("x86" if stale == "wrong-crypto" else abi)
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w:gz") as bundle:
        for path, data in files.items():
            entry = tarfile.TarInfo(f"_python_bundle/site-packages/{path}")
            entry.size = len(data)
            bundle.addfile(entry, io.BytesIO(data))
    return output.getvalue()


def native_libraries(abi):
    return {
        "libQtCore.abi3.so": b"core",
        "libpyside6.abi3.so": b"pyside",
        "libshiboken6.abi3.so": b"shiboken",
        "libpython3.so": elf_header(abi) + b"\0libpython3.15.so\0",
        "libpython3.15.so": b"python",
        "libTor.so": elf_header(abi),
        "libpornfetch_pocketbase.so": b"pocketbase",
        f"libQt6Svg_{abi}.so": b"svg",
        f"libplugins_imageformats_qsvg_{abi}.so": b"image",
        f"libplugins_iconengines_qsvgicon_{abi}.so": b"icon",
        f"libplugins_networkinformation_qandroidnetworkinformation_{abi}.so": elf_header(abi),
    }


def write_apk(path, abi, libraries, bundle=None):
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in libraries.items():
            archive.writestr(f"lib/{abi}/{name}", data)
        archive.writestr("assets/pocketbase-legal/modules.json", b"[]")
        archive.writestr(f"lib/{abi}/libpybundle.so", bundle or python_bundle("jwt", abi=abi))


class AndroidApkTests(unittest.TestCase):
    def test_vault_startup_requires_target_cryptography_and_stable_python_abi(self):
        abi = "arm64-v8a"
        with tempfile.TemporaryDirectory() as directory:
            apk = Path(directory) / "app.apk"
            for shim, message in (
                (None, r"Missing native.*libpython3\.so"),
                (elf_header("x86"), r"libpython3\.so.*arm64-v8a"),
                (elf_header(abi) + b"libpython3.14.so\0", "must forward"),
            ):
                with self.subTest(shim=shim):
                    libraries = native_libraries(abi)
                    if shim is None:
                        del libraries["libpython3.so"]
                    else:
                        libraries["libpython3.so"] = shim
                    write_apk(apk, abi, libraries)
                    with self.assertRaisesRegex(ValueError, message):
                        checker.check_apk(apk, abi)
            for stale in ("missing-crypto", "wrong-crypto"):
                with self.subTest(stale=stale):
                    write_apk(apk, abi, native_libraries(abi), python_bundle("jwt", abi=abi, stale=stale))
                    with self.assertRaisesRegex(ValueError, "cryptography.*_rust"):
                        checker.check_apk(apk, abi)

    def test_tor_from_a_different_architecture_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "libTor.so.*x86_64"):
            checker.check_elf_abi(elf_header("x86"), "x86_64", "libTor.so")

    def test_strict_doh_needs_matching_native_and_python_bindings(self):
        abi = "armeabi-v7a"
        for wrapper, stale, message in (
            (None, None, "pf_require_hybrid_tls.*_wrapper"),
            (abi, "native", "pf_require_hybrid_tls.*_wrapper"),
            (abi, "python", "pf_require_hybrid_tls.*curl.py"),
            ("arm64-v8a", None, "_wrapper.so.*armeabi-v7a"),
        ):
            with self.subTest(wrapper=wrapper, stale=stale), zipfile.ZipFile(io.BytesIO(), "w") as archive:
                archive.writestr(f"lib/{abi}/libpybundle.so", python_bundle("jwt", abi=wrapper, stale=stale))
                with self.assertRaisesRegex(ValueError, message):
                    checker.check_python_bundle(archive, abi)

    def test_native_preloads_are_present_and_extractable(self):
        for abi in ("arm64-v8a", "armeabi-v7a", "x86", "x86_64"):
            with self.subTest(abi=abi), tempfile.TemporaryDirectory() as directory:
                apk = Path(directory) / "app.apk"
                write_apk(apk, abi, native_libraries(abi))
                checker.check_apk(apk, abi)
                with zipfile.ZipFile(apk, "a") as archive:
                    archive.writestr(f"lib/{abi}/QtCore.abi3.so", b"not extracted on Android 13")
                with self.assertRaisesRegex(ValueError, "Invalid native libraries"):
                    checker.check_apk(apk, abi)

    def test_missing_jwt_stops_publication_even_when_native_libraries_are_valid(self):
        abi = "arm64-v8a"
        with tempfile.TemporaryDirectory() as directory:
            apk = Path(directory) / "app.apk"
            write_apk(apk, abi, native_libraries(abi), python_bundle("cryptography", "tuf", abi=abi))
            with self.assertRaisesRegex(ValueError, "jwt.*PyJWT"):
                checker.check_apk(apk, abi)

    def test_required_plugins_must_be_extractable_before_publication(self):
        abi = "arm64-v8a"
        for plugin in ("imageformats_qsvg", "iconengines_qsvgicon", "networkinformation_qandroidnetworkinformation"):
            with self.subTest(plugin=plugin), tempfile.TemporaryDirectory() as directory:
                apk = Path(directory) / "app.apk"
                libraries = native_libraries(abi)
                del libraries[f"libplugins_{plugin}_{abi}.so"]
                write_apk(apk, abi, libraries)
                with self.assertRaisesRegex(ValueError, f"libplugins_{plugin}"):
                    checker.check_apk(apk, abi)

    def test_python314_bindings_rejected_with_python315_runtime_present(self):
        abi = "arm64-v8a"
        with tempfile.TemporaryDirectory() as directory:
            apk = Path(directory) / "app.apk"
            libraries = native_libraries(abi)
            libraries["libshiboken6.abi3.so"] = b"libpython3.14.so\x00"
            write_apk(apk, abi, libraries)
            with self.assertRaisesRegex(ValueError, "libshiboken6.*incompatible.*3.14"):
                checker.check_apk(apk, abi)
