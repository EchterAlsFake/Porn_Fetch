"""Check the APK's native libraries, startup modules and Android TLS support."""
from __future__ import annotations

import argparse
import re
import tarfile
import zipfile
from pathlib import Path


def check_elf_abi(header: bytes, abi: str, library: str) -> None:
    # ELF class and e_machine. The library name alone cannot identify a
    # leftover binary from the previous architecture in a multi-ABI build.
    expected = {"arm64-v8a": (2, 183), "armeabi-v7a": (1, 40), "x86": (1, 3), "x86_64": (2, 62)}
    if (len(header) < 20 or header[:4] != b"\x7fELF" or header[5] != 1
            or (header[4], int.from_bytes(header[18:20], "little")) != expected[abi]):
        raise ValueError(f"{library} does not match the Android {abi} ABI")


def check_python_bundle(archive: zipfile.ZipFile, abi: str) -> None:
    name = f"lib/{abi}/libpybundle.so"
    if name not in archive.namelist():
        raise ValueError(f"Missing Android Python bundle: {name}")
    jwt = wrapper = binding = cryptography = False
    guard = b"pf_require_hybrid_tls"
    with archive.open(name) as stream, tarfile.open(fileobj=stream, mode="r|*") as bundle:
        for entry in bundle:
            path = entry.name.removeprefix("./")
            if not entry.isfile() or not path.startswith("_python_bundle/site-packages/"):
                continue
            path = path.removeprefix("_python_bundle/site-packages/")
            if path in {"jwt/__init__.py", "jwt/__init__.pyc"}:
                jwt = True
            elif path == "cryptography/hazmat/bindings/_rust.so":
                check_elf_abi(bundle.extractfile(entry).read(20), abi, path)
                cryptography = True
            # A warm build can retain either half of the old curl_cffi recipe.
            # Check both markers here. Negotiation still needs an on-device test.
            elif path == "curl_cffi/_wrapper.so":
                data = bundle.extractfile(entry).read()
                check_elf_abi(data[:20], abi, path)
                wrapper = b"\0" + guard + b"\0" in data
            elif path in {"curl_cffi/curl.py", "curl_cffi/curl.pyc"}:
                binding = guard in bundle.extractfile(entry).read()
    if not jwt:
        raise ValueError("Missing Android Python startup module jwt; include PyJWT in buildozer.spec requirements")
    if not (wrapper and binding):
        missing = "curl_cffi/_wrapper.so" if not wrapper else "curl_cffi/curl.py"
        raise ValueError(f"Missing pf_require_hybrid_tls in {missing}. Rebuild the Android curl_cffi recipe.")
    if not cryptography:
        raise ValueError("Missing cryptography/hazmat/bindings/_rust.so in the Android Python bundle")


def check_apk(apk: Path, abi: str) -> None:
    with zipfile.ZipFile(apk) as archive:
        libraries = [entry for entry in archive.infolist() if entry.filename.startswith("lib/")
                     and not entry.is_dir()]
        invalid = [entry.filename for entry in libraries
                   if len(Path(entry.filename).parts) != 3
                   or Path(entry.filename).parts[1] != abi
                   or not Path(entry.filename).name.startswith("lib")
                   or not entry.filename.endswith(".so") or entry.file_size == 0]
        if invalid:
            raise ValueError(f"Invalid native libraries for Android {abi}: {', '.join(invalid)}")
        required = {f"lib/{abi}/{name}" for name in (
            "libQtCore.abi3.so", "libpyside6.abi3.so", "libshiboken6.abi3.so",
            "libpython3.so", "libpython3.15.so", "libTor.so", "libpornfetch_pocketbase.so",
            f"libQt6Svg_{abi}.so", f"libplugins_imageformats_qsvg_{abi}.so",
            f"libplugins_iconengines_qsvgicon_{abi}.so",
            f"libplugins_networkinformation_qandroidnetworkinformation_{abi}.so",
        )}
        missing = required - set(archive.namelist())
        if missing:
            raise ValueError(f"Missing native Android runtime libraries: {', '.join(sorted(missing))}")
        stable_abi = archive.read(f"lib/{abi}/libpython3.so")
        check_elf_abi(stable_abi, abi, "libpython3.so")
        if b"libpython3.15.so\x00" not in stable_abi:
            raise ValueError("libpython3.so must forward to the packaged libpython3.15.so")
        for name in ("libQtCore.abi3.so", "libpyside6.abi3.so", "libshiboken6.abi3.so"):
            references = set(re.findall(rb"libpython3\.[0-9]+\.so\x00", archive.read(f"lib/{abi}/{name}")))
            incompatible = references - {b"libpython3.15.so\x00"}
            if incompatible:
                raise ValueError(
                    f"{name} references incompatible Python runtime: "
                    + ", ".join(sorted(value.rstrip(b"\x00").decode() for value in incompatible))
                    + "; rebuild PySide6/Shiboken6 with Python 3.15 wheels and clear stale native build output"
                )
        if "assets/pocketbase-legal/modules.json" not in archive.namelist():
            raise ValueError("Missing embedded PocketBase dependency notices")
        check_python_bundle(archive, abi)
        with archive.open(f"lib/{abi}/libTor.so") as tor:
            check_elf_abi(tor.read(20), abi, "libTor.so")
    print(f"Verified {len(libraries)} extractable native libraries for {abi}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("apk", type=Path)
    parser.add_argument("--abi", required=True, choices=("arm64-v8a", "armeabi-v7a", "x86", "x86_64"))
    args = parser.parse_args()
    check_apk(args.apk, args.abi)
