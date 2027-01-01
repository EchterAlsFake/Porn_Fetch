"""Prepare native libraries and repair Qt platform bridges before Gradle packaging.

Loaded by python-for-android through p4a.hook, including on clean builds.
"""
from __future__ import annotations

import configparser
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

MARKER = "porn-fetch-storage-results-v1"


def prepare_automotive_manifest(source: str) -> str:
    """Keep the multi-device APK optional on AAOS, with system compatibility UI."""
    namespace = "http://schemas.android.com/apk/res/android"
    ET.register_namespace("android", namespace)
    android = "{" + namespace + "}"
    manifest = ET.fromstring(source)
    name = "android.hardware.type.automotive"
    feature = manifest.find(f"uses-feature[@{android}name='{name}']")
    if feature is None:
        feature = ET.SubElement(manifest, "uses-feature", {android + "name": name})
    feature.set(android + "required", "false")
    application = manifest.find("application")
    for tag, name, attribute, value in (
        ("uses-library", "android.car", "required", "false"),
        ("meta-data", "android.software.car.display_compatibility", "value", "true"),
    ):
        node = application.find(f"{tag}[@{android}name='{name}']")
        if node is None:
            node = ET.SubElement(application, tag, {android + "name": name})
        node.set(android + attribute, value)
    # This downloader has no driver-safe activity or projected Android Auto category.
    for activity in application.findall("activity"):
        for metadata in activity.findall("meta-data"):
            if metadata.get(android + "name") == "distractionOptimized":
                activity.remove(metadata)
    return ET.tostring(manifest, encoding="unicode")


def patch_automotive_activity(source: str) -> str:
    call = "org.kivy.android.PornFetchAutomotive.install(this);"
    if call not in source:
        anchor = "super.onCreate(savedInstanceState);"
        if anchor not in source:
            raise ValueError("Cannot locate Qt activity onCreate for car input")
        source = source.replace(anchor, anchor + "\n        " + call, 1)
    for method, event_type, statement in (
        ("dispatchGenericMotionEvent", "MotionEvent", "if (org.kivy.android.PornFetchAutomotive.onGenericMotion(this, event)) return true;"),
        ("dispatchKeyEvent", "KeyEvent", "if (org.kivy.android.PornFetchAutomotive.onKey(this, event)) return true;"),
        ("dispatchTouchEvent", "MotionEvent", "org.kivy.android.PornFetchAutomotive.onTouch(this, event);"),
    ):
        marker = f"// porn-fetch-car-{method}"
        if marker in source:
            continue
        pattern = rf"(public boolean {method}\((?:android\.view\.)?{event_type} (\w+)\)\s*\{{)"
        match = re.search(pattern, source)
        if match:
            source = source[:match.end()] + "\n        " + marker + "\n        " + statement.replace("event", match.group(2)) + source[match.end():]
        else:
            end = source.rfind("}")
            if end < 0:
                raise ValueError("Cannot locate activity class closing brace")
            source = source[:end] + f"""
    @Override public boolean {method}(android.view.{event_type} event) {{
        {marker}
        {statement}
        return super.{method}(event);
    }}
""" + source[end:]
    return source


def prepare_activity_manifest(source: str) -> str:
    """Configure the shared Qt activity for phones and Android TV."""
    namespace = "http://schemas.android.com/apk/res/android"
    ET.register_namespace("android", namespace)
    android = "{" + namespace + "}"
    manifest = ET.fromstring(source)
    for name in ("android.software.leanback", "android.hardware.touchscreen"):
        feature = manifest.find(f"uses-feature[@{android}name='{name}']")
        if feature is None:
            feature = ET.Element("uses-feature", {android + "name": name})
            manifest.insert(0, feature)
        feature.set(android + "required", "false")
    application = manifest.find("application")
    activity = application.find(f"activity[@{android}name='org.kivy.android.PythonActivity']")
    if activity is None:
        raise ValueError("Cannot locate Qt activity for Android TV launcher")
    # Qt otherwise blocks the QtAsyncio loop as soon as the activity is hidden.
    # Android can still suspend or reclaim the process under its normal policy.
    name = "android.app.background_running"
    background = activity.find(f"meta-data[@{android}name='{name}']")
    if background is None:
        background = ET.SubElement(activity, "meta-data", {android + "name": name})
    background.set(android + "value", "true")
    for permission in ("FOREGROUND_SERVICE", "FOREGROUND_SERVICE_DATA_SYNC"):
        name = "android.permission." + permission
        if manifest.find(f"uses-permission[@{android}name='{name}']") is None:
            manifest.insert(0, ET.Element("uses-permission", {android + "name": name}))
    service = "org.kivy.android.PornFetchDownloadService"
    if application.find(f"service[@{android}name='{service}']") is None:
        ET.SubElement(application, "service", {
            android + "name": service, android + "foregroundServiceType": "dataSync",
            android + "exported": "false", android + "stopWithTask": "true",
        })
    application.set(android + "banner", "@drawable/tv_banner")
    category = "android.intent.category.LEANBACK_LAUNCHER"
    if activity.find(f"intent-filter/category[@{android}name='{category}']") is None:
        launcher = ET.SubElement(activity, "intent-filter")
        ET.SubElement(launcher, "action", {android + "name": "android.intent.action.MAIN"})
        ET.SubElement(launcher, "category", {android + "name": category})
    return ET.tostring(manifest, encoding="unicode")


def stage_cached_qt_plugins(dist_dir: Path, abi: str, plugins: str) -> None:
    """A warm p4a build can skip PySide's recipe after the plugin list changes."""
    bundle = dist_dir / f"_python_bundle__{abi}" / "_python_bundle/site-packages/PySide6/Qt/plugins"
    for plugin in plugins.split(","):
        plugin = plugin.strip()
        group = plugin.partition("_")[0]
        filename = f"libplugins_{plugin}_{abi}.so"
        target = dist_dir / "libs" / abi / filename
        source = bundle / group / filename
        if not target.exists() and source.is_file():
            shutil.copy2(source, target)


def prepare_native_libraries(native: Path, resources: Path) -> None:
    """Give Qt's preload copies Android-extractable names, keeping wheel modules intact."""
    renamed = {}
    for library in native.glob("*/*.so"):
        if library.name.startswith("lib"):
            # A subsequent build regenerates libs.xml but can reuse the already
            # renamed files in the distribution's native directory.
            renamed[(library.parent.name, library.name[3:])] = library.name
        else:
            name = "lib" + library.name
            renamed[(library.parent.name, library.name)] = name
            library.replace(library.with_name(name))
    for resource in resources.glob("values*/*.xml"):
        xml = ET.parse(resource)
        changed = False
        for item in xml.iter("item"):
            abi, separator, name = (item.text or "").strip().partition(";")
            if separator and (abi, name) in renamed:
                item.text = abi + ";" + renamed[(abi, name)]
                changed = True
        if changed:
            xml.write(resource, encoding="utf-8", xml_declaration=True)


def patch_activity(source: str) -> str:
    update_call = "org.kivy.android.PornFetchPlatform.onActivityResult(this, requestCode);"
    if update_call not in source:
        source, count = re.subn(
            r"(protected void onActivityResult\(int requestCode, int resultCode, Intent \w+\)\s*\{)",
            lambda match: match.group(0) + "\n        " + update_call, source, count=1)
        if not count:
            raise ValueError("Cannot locate PythonActivity.onActivityResult for update permissions")
    if MARKER in source:
        return source
    if "extends QtActivity" not in source:
        raise ValueError("Storage hook requires the Qt PythonActivity")
    pattern = (
        r"(protected void onActivityResult\(int requestCode, int resultCode, Intent (\w+)\)\s*\{)"
    )
    match = re.search(pattern, source)
    if match is None:
        raise ValueError("Cannot locate PythonActivity.onActivityResult")
    intent = match.group(2)
    # Some p4a versions forward to Qt already; move that call before the early return.
    call = f"super.onActivityResult(requestCode, resultCode, {intent});"
    source = source.replace(call, "")
    match = re.search(pattern, source)
    insertion = f'''
        // {MARKER}
        // Qt's folder picker only persists read access. Retain the write grant
        // returned by ACTION_OPEN_DOCUMENT_TREE before passing the result to Qt.
        if (resultCode == android.app.Activity.RESULT_OK && {intent} != null
                && {intent}.getData() != null
                && android.provider.DocumentsContract.isTreeUri({intent}.getData())) {{
            int grants = {intent}.getFlags() & (Intent.FLAG_GRANT_READ_URI_PERMISSION
                    | Intent.FLAG_GRANT_WRITE_URI_PERMISSION);
            if (({intent}.getFlags() & Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION) != 0) {{
                try {{
                    getContentResolver().takePersistableUriPermission({intent}.getData(), grants);
                }} catch (SecurityException error) {{
                    android.util.Log.w("PornFetchStorage", "Could not retain folder access", error);
                }}
            }}
        }}
        // Qt must receive the result even when no Python listeners are registered.
        {call}
'''
    return source[:match.end()] + insertion + source[match.end():]


def before_apk_build(toolchain) -> None:
    """p4a invokes this before build.py runs parse_args_and_make_package."""
    dist_dir = Path(toolchain._dist.dist_dir)
    build_py = dist_dir / "build.py"
    if build_py.is_file():
        source = build_py.read_text(encoding="utf-8")
        target = "shutil.copy(args.icon_bg, join(res_dir, 'mipmap/icon_background.png'))"
        patch = "\n        ensure_dir(join(res_dir, 'mipmap-anydpi-v26'))"
        if target in source and patch not in source:
            source = source.replace(target, target + patch, 1)
            build_py.write_text(source, encoding="utf-8")


def stage_pocketbase(project: Path, dist_dir: Path, abi: str) -> None:
    """Stage the source-built runtime and its notices for the selected ABI."""
    pocketbase = project / "build/android-pocketbase" / abi
    library = pocketbase / "libpornfetch_pocketbase.so"
    if not library.is_file() or not (pocketbase / "legal/modules.json").is_file():
        raise FileNotFoundError(f"Embedded PocketBase is missing for {abi}. Build using scripts/build_android.py.")
    native = dist_dir / "libs" / abi
    native.mkdir(parents=True, exist_ok=True)
    shutil.copy2(library, native / library.name)
    shutil.copytree(pocketbase / "legal", dist_dir / "src/main/assets/pocketbase-legal", dirs_exist_ok=True)
    shutil.copy2(pocketbase / "build.json", dist_dir / "src/main/assets/pocketbase-legal/build.json")


def stage_arm_environment(source: str, dist: Path, abi: str, ndk: Path) -> str:
    """Mirror p4a's paths into the guest libc before Qt calls native main."""
    targets = {"arm64-v8a": "aarch64-linux-android", "armeabi-v7a": "armv7a-linux-androideabi"}
    if abi not in targets:
        return source

    setter = "android.system.Os.setenv(key, value, true);"
    if setter not in source:
        raise ValueError("Cannot locate the Qt bootstrap environment setter")
    host = "darwin-x86_64" if sys.platform == "darwin" else "linux-x86_64"
    compiler = ndk / "toolchains/llvm/prebuilt" / host / "bin" / (targets[abi] + "28-clang")
    library = dist / "libs" / abi / "libpfenv.so"
    subprocess.run([compiler, "-shared", "-fPIC", "-Os", "-Wl,-soname,libpfenv.so",
                    Path(__file__).parent / "android/environment.c", "-o", library], check=True)

    if "setNativeEnvironment(key, value);" in source:
        return source
    declaration = "public void setEnvironmentVariable("
    if declaration not in source:
        raise ValueError("Cannot locate PythonActivity.setEnvironmentVariable")
    source = source.replace(declaration, """private static native void setNativeEnvironment(String key, String value);

    """ + declaration, 1)
    return source.replace(setter, setter + """
            if (android.os.Build.SUPPORTED_ABIS[0].startsWith("x86")) {
                System.loadLibrary("pfenv");
                setNativeEnvironment(key, value);
            }""", 1)


def before_apk_assemble(toolchain) -> None:
    """p4a invokes this for APK and AAB builds, after generating Java sources."""
    dist_dir = Path(toolchain._dist.dist_dir)
    # Android 13 extracts lib*.so only. QtCore.abi3.so in APK/lib is silently
    # skipped, so QtLoader cannot preload it from nativeLibraryDir on tablets.
    prepare_native_libraries(dist_dir / "libs", dist_dir / "src/main/res")
    activity = dist_dir / "src/main/java/org/kivy/android/PythonActivity.java"
    project = Path(__file__).resolve().parents[1]
    config = configparser.ConfigParser(interpolation=None)
    config.read(project / "buildozer.spec")
    abi = config["app"]["android.archs"]
    if abi not in {"arm64-v8a", "armeabi-v7a", "x86", "x86_64"}:
        raise ValueError("Embedded PocketBase requires a single supported Android ABI")
    deploy = configparser.ConfigParser(interpolation=None)
    deploy.read(project / "packaging/pysidedeploy_android.spec", encoding="utf-8")
    stage_cached_qt_plugins(dist_dir, abi, deploy["android"]["plugins"])
    stage_pocketbase(project, dist_dir, abi)
    banner_dir = dist_dir / "src/main/res/drawable-xhdpi"
    banner_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(project / "src/frontend/graphics/android_tv_banner.png", banner_dir / "tv_banner.png")
    tor = project / "src/shared/tor/libTor.so"
    if tor.is_file():
        config = configparser.ConfigParser(interpolation=None)
        config.read(project / "buildozer.spec")
        abi = config["app"]["android.archs"]
        if abi not in {"arm64-v8a", "armeabi-v7a", "x86", "x86_64"}:
            raise ValueError("Tor native library requires a single supported Android ABI")
        native = Path(toolchain._dist.dist_dir) / "libs" / abi
        native.mkdir(parents=True, exist_ok=True)
        shutil.copy2(tor, native / "libTor.so")
    source = activity.read_text(encoding="utf-8")
    source = stage_arm_environment(source, dist_dir, abi, Path(config["app"]["android.ndk_path"]))
    patched = patch_automotive_activity(patch_activity(source))
    call = "org.kivy.android.PornFetchDisplay.install(this);"
    if call not in patched:
        anchor = "super.onCreate(savedInstanceState);"
        if anchor not in patched:
            raise ValueError("Cannot locate Qt activity onCreate for display outline")
        patched = patched.replace(anchor, anchor + "\n        " + call, 1)
    platform_call = "org.kivy.android.PornFetchPlatform.install(this);"
    if platform_call not in patched:
        patched = patched.replace(call, call + "\n        " + platform_call, 1)
    notification_call = "org.kivy.android.PornFetchNotifications.install(this);"
    if notification_call not in patched:
        patched = patched.replace(platform_call, platform_call + "\n        " + notification_call, 1)
    vault_call = "org.kivy.android.PornFetchVault.install(this);"
    if vault_call not in patched:
        anchor = "super.onCreate(savedInstanceState);"
        patched = patched.replace(anchor, vault_call + "\n        " + anchor, 1)
    storage_call = "org.kivy.android.PornFetchStorage.install(this);"
    if storage_call not in patched:
        # Publish capabilities before Qt starts Python, so QML's constant
        # availability property cannot observe a half-initialized bridge.
        anchor = "super.onCreate(savedInstanceState);"
        patched = patched.replace(anchor, storage_call + "\n        " + anchor, 1)
    helper = Path(__file__).parent / "android" / "PornFetchDisplay.java"
    (activity.parent / helper.name).write_text(helper.read_text(encoding="utf-8"), encoding="utf-8")
    for name in ("PornFetchPlatform.java", "PornFetchUpdateProvider.java", "PornFetchNotifications.java", "PornFetchStorage.java",
                 "PornFetchAutomotive.java", "PornFetchCarService.java", "PornFetchVault.java", "PornFetchDownloadService.java"):
        helper = Path(__file__).parent / "android" / name
        (activity.parent / name).write_text(helper.read_text(encoding="utf-8"), encoding="utf-8")
    for manifest in (Path(toolchain._dist.dist_dir) / "src/main/AndroidManifest.xml",
                     Path(toolchain._dist.dist_dir) / "AndroidManifest.xml"):
        if manifest.is_file():
            text = manifest.read_text(encoding="utf-8")
            if "android.permission.USE_BIOMETRIC" not in text:
                text = text.replace("<application", '<uses-permission android:name="android.permission.USE_BIOMETRIC" />\n<application', 1)
            if "android.permission.POST_NOTIFICATIONS" not in text:
                text = text.replace("<application", '<uses-permission android:name="android.permission.POST_NOTIFICATIONS" />\n<application', 1)
            if "PornFetchUpdateProvider" not in text:
                text = text.replace("</application>", '<provider android:name="org.kivy.android.PornFetchUpdateProvider" '
                                    'android:authorities="to.pornfetch.app.updates" android:exported="false" '
                                    'android:grantUriPermissions="true" /></application>')
                text = text.replace("<application", '<uses-permission android:name="android.permission.REQUEST_INSTALL_PACKAGES" />\n<application', 1)
            import re
            text = re.sub(r'android:extractNativeLibs="[^"]*"', 'android:extractNativeLibs="true"', text)
            if 'android:extractNativeLibs=' not in text:
                text = text.replace("<application", '<application android:extractNativeLibs="true"', 1)
            manifest.write_text(prepare_automotive_manifest(prepare_activity_manifest(text)), encoding="utf-8")
    # The public car API is supplied by the SDK and optional at runtime. No car-ui
    # Maven dependencies or platform signing privileges are needed for this bridge.
    gradle = dist_dir / "app/build.gradle"
    if not gradle.is_file():
        gradle = dist_dir / "build.gradle"
    if gradle.is_file():
        text = gradle.read_text(encoding="utf-8")
        block = "android { useLibrary 'android.car' }"
        if block not in text:
            gradle.write_text(text + "\n" + block + "\n", encoding="utf-8")
    if patched != source:
        activity.write_text(patched, encoding="utf-8")
