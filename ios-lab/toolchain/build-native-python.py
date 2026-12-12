"""Build ARM64/iOS 15 extensions without modifying simulator artifacts."""
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

name, source, output = sys.argv[1:]
source = Path(source)
native = source.parents[1]
developer = Path(os.environ["DEVELOPER_DIR"])
clang = developer / "Toolchains/XcodeDefault.xctoolchain/usr/bin/clang"
sdk = developer / "Platforms/iPhoneOS.platform/Developer/SDKs/iPhoneOS.sdk"
headers = Path(os.environ["IOS_PYTHON_XCFRAMEWORK"]) / "ios-arm64/Python.framework/Headers"
flags = [str(clang), "-target", "arm64-apple-ios15.0", "-isysroot", str(sdk), "-O2", "-fPIC", "-I", str(headers)]
link = ["-dynamiclib", "-undefined", "dynamic_lookup"]


def run(args):
    subprocess.run(args, check=True)

if name == "chompjs":
    run(flags + link + [str(source / "_chompjs" / f"{unit}.c") for unit in ("module", "parser", "buffer")]
        + ["-o", output])
    sys.exit()

if name == "curl-cffi":
    from cffi import FFI

    ffi = FFI()
    ffi.cdef((source / "ffi/cdef.c").read_text())
    ffi.set_source("curl_cffi._wrapper", '#include "shim.h"')
    generated = native / "wrapper.c"
    ffi.emit_c_code(str(generated))
    curl = native / "libcurl-ios"
    Path(output).parent.mkdir(exist_ok=True)
    run(flags + link + ["-I", str(source / "ffi"), "-I", str(curl / "include"), str(generated),
        str(source / "ffi/shim.c"), str(curl / "libcurl-impersonate.a"),
        "-lc++", "-lz", "-liconv", "-lresolv", "-framework", "Security", "-framework", "SystemConfiguration",
        "-framework", "CoreFoundation", "-framework", "Network", "-Wl,-exported_symbol,_PyInit__wrapper",
        "-o", output])
    sys.exit()

if name != "selectolax":
    raise ValueError(name)
selecto = source
selecto_build = native / "selectolax-build"
selecto_build.mkdir(exist_ok=True)
selecto_flags = flags + ["-std=c99", "-DLEXBOR_STATIC", "-I", str(selecto / "lexbor/source")]
sources = [selecto / "selectolax/lexbor.c"] + sorted(
    p for p in (selecto / "lexbor/source").rglob("*.c") if "ports" not in p.parts or "posix" in p.parts)

def compile_one(path):
    output = selecto_build / (str(path.relative_to(selecto)).replace("/", "_") + ".o")
    if not output.exists() or output.stat().st_mtime < path.stat().st_mtime:
        run(selecto_flags + ["-c", str(path), "-o", str(output)])
    return output

with ThreadPoolExecutor(max_workers=2) as pool:
    objects = list(pool.map(compile_one, sources))
response = selecto_build / "objects.txt"
response.write_text("\n".join(str(p) for p in objects))
Path(output).parent.mkdir(exist_ok=True)
run(selecto_flags + link + ["@" + str(response), "-o", output])
