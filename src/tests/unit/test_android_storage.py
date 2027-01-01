"""Offline storage regressions; device SAF permissions still need an Android smoke test."""
import asyncio
import json
import os
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtCore import QIODevice, QSaveFile, QUrl

from scripts.android_storage_hook import (
    before_apk_assemble,
    before_apk_build,
    patch_activity,
    prepare_activity_manifest,
    prepare_native_libraries,
    stage_arm_environment,
    stage_cached_qt_plugins,
    stage_pocketbase,
)
from src.backend import android_storage
from src.backend.android_storage import copy_download_file, copy_to_folder, folder_destination, save_shared_download
from src.shared.file_io import media_export_name

ACTIVITY = '''public class PythonActivity extends QtActivity {
    public void onCreate(Bundle savedInstanceState) { super.onCreate(savedInstanceState); }
    protected void onActivityResult(int requestCode, int resultCode, Intent intent) {
        if (this.activityResultListeners == null) return;
        listener.onActivityResult(requestCode, resultCode, intent);
    }
}'''


class AndroidActivityTests(unittest.TestCase):
    def test_activity_allows_background_transfer_with_a_private_data_sync_service(self):
        source = """<manifest xmlns:android="http://schemas.android.com/apk/res/android">
          <application><activity android:name="org.kivy.android.PythonActivity">
            <meta-data android:name="android.app.background_running" android:value="false"/>
          </activity></application></manifest>"""
        result = prepare_activity_manifest(source)
        self.assertEqual(prepare_activity_manifest(result), result)
        root = ET.fromstring(result)
        android = "{http://schemas.android.com/apk/res/android}"
        option, = root.findall("application/activity/meta-data")
        self.assertEqual(option.get(android + "name"), "android.app.background_running")
        self.assertEqual(option.get(android + "value"), "true")
        service, = root.findall("application/service")
        self.assertEqual(service.get(android + "foregroundServiceType"), "dataSync")
        self.assertEqual(service.get(android + "exported"), "false")
        self.assertEqual(service.get(android + "stopWithTask"), "true")
        self.assertEqual({p.get(android + "name") for p in root.findall("uses-permission")},
                         {"android.permission.FOREGROUND_SERVICE", "android.permission.FOREGROUND_SERVICE_DATA_SYNC"})

    def test_arm_translation_gets_the_bootstrap_environment_even_on_warm_builds(self):
        source = """public void setEnvironmentVariable(String key, String value) {
            android.system.Os.setenv(key, value, true);
        }"""
        with patch("scripts.android_storage_hook.subprocess.run") as build:
            for abi in ("x86", "x86_64"):
                self.assertEqual(stage_arm_environment(source, Path("dist"), abi, Path("ndk")), source)
            build.assert_not_called()
            for abi in ("arm64-v8a", "armeabi-v7a"):
                patched = stage_arm_environment(source, Path("dist"), abi, Path("ndk"))
                self.assertIn('System.loadLibrary("pfenv")', patched)
                self.assertLess(patched.index("Os.setenv"), patched.index("setNativeEnvironment(key, value)"))
                self.assertEqual(stage_arm_environment(patched, Path("dist"), abi, Path("ndk")), patched)
                self.assertEqual(build.call_args.args[0][-1], Path("dist/libs") / abi / "libpfenv.so")
            self.assertEqual(build.call_count, 4)

    def test_warm_build_stages_the_new_network_backend_for_the_current_abi(self):
        abi = "arm64-v8a"
        plugin = "networkinformation_qandroidnetworkinformation"
        name = f"libplugins_{plugin}_{abi}.so"
        with tempfile.TemporaryDirectory() as directory:
            dist = Path(directory)
            source = (dist / f"_python_bundle__{abi}" / "_python_bundle/site-packages/PySide6/Qt"
                      / "plugins/networkinformation" / name)
            source.parent.mkdir(parents=True)
            source.write_bytes(b"wheel plugin")
            target = dist / "libs" / abi / name
            target.parent.mkdir(parents=True)
            stage_cached_qt_plugins(dist, "x86", plugin)
            self.assertFalse(target.exists())
            stage_cached_qt_plugins(dist, abi, "platforms_qtforandroid, " + plugin)
            self.assertEqual(target.read_bytes(), b"wheel plugin")
            target.write_bytes(b"already staged")
            stage_cached_qt_plugins(dist, abi, plugin)
            self.assertEqual(target.read_bytes(), b"already staged")

    def test_embedded_pocketbase_staging_requires_the_selected_architecture_and_notices(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            build = root / "build/android-pocketbase/x86"
            (build / "legal").mkdir(parents=True)
            (build / "libpornfetch_pocketbase.so").write_bytes(b"source-built runtime")
            (build / "legal/modules.json").write_text("[]")
            (build / "build.json").write_text('{"abi":"x86"}')
            dist = root / "dist"
            stage_pocketbase(root, dist, "x86")
            self.assertEqual((dist / "libs/x86/libpornfetch_pocketbase.so").read_bytes(), b"source-built runtime")
            self.assertTrue((dist / "src/main/assets/pocketbase-legal/modules.json").is_file())
            with self.assertRaisesRegex(FileNotFoundError, "arm64-v8a"):
                stage_pocketbase(root, dist, "arm64-v8a")

    def test_qt_preloads_use_extractable_names_for_every_android_abi(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            libraries = root / "libs"
            resources = root / "res/values"
            resources.mkdir(parents=True)
            abis = ("arm64-v8a", "armeabi-v7a", "x86", "x86_64")
            entries = []
            for abi in abis:
                native = libraries / abi
                native.mkdir(parents=True)
                (native / "QtCore.abi3.so").write_bytes(b"qt binding")
                (native / "libpyside6.abi3.so").write_bytes(b"pyside")
                entries.append(f"<item>{abi};QtCore.abi3.so</item><item>{abi};libpyside6.abi3.so</item>")
            loader = resources / "libs.xml"
            original = '<resources><array name="load_local_libs">' + ''.join(entries) + '</array></resources>'
            loader.write_text(original)
            prepare_native_libraries(libraries, resources.parent)
            for abi in abis:
                self.assertEqual((libraries / abi / "libQtCore.abi3.so").read_bytes(), b"qt binding")
                self.assertFalse((libraries / abi / "QtCore.abi3.so").exists())
                self.assertIn(f"{abi};libQtCore.abi3.so", loader.read_text())
                self.assertEqual((libraries / abi / "libpyside6.abi3.so").read_bytes(), b"pyside")
            first = loader.read_bytes()
            prepare_native_libraries(libraries, resources.parent)
            self.assertEqual(loader.read_bytes(), first)
            loader.write_text(original)  # p4a regenerates resources on an incremental build.
            prepare_native_libraries(libraries, resources.parent)
            self.assertEqual(loader.read_bytes(), first)

    def test_result_forwarded_before_listener_early_return_and_write_grant_retained(self):
        source = patch_activity(ACTIVITY)
        self.assertLess(source.index('super.onActivityResult('), source.index('if (this.activityResultListeners'))
        self.assertIn('Intent.FLAG_GRANT_WRITE_URI_PERMISSION', source)
        self.assertIn('takePersistableUriPermission(intent.getData(), grants)', source)
        self.assertEqual(patch_activity(source), source)

    def test_update_permission_result_forwarded_on_fresh_and_incremental_builds(self):
        call = 'org.kivy.android.PornFetchPlatform.onActivityResult(this, requestCode);'
        source = patch_activity(ACTIVITY)
        self.assertEqual(source.count(call), 1)
        self.assertLess(source.index(call), source.index('if (this.activityResultListeners'))
        # Previously patched distributions must also receive the new bridge.
        previous = source.replace(call, '')
        upgraded = patch_activity(previous)
        self.assertEqual(upgraded.count(call), 1)
        self.assertEqual(patch_activity(upgraded), upgraded)

    def test_existing_super_call_is_not_duplicated(self):
        source = ACTIVITY.replace('listener.onActivityResult', 'super.onActivityResult')
        self.assertEqual(patch_activity(source).count('super.onActivityResult('), 1)

    @patch("scripts.android_storage_hook.stage_arm_environment", new=lambda source, *_: source)
    def test_hook_updates_generated_distribution(self):
        with tempfile.TemporaryDirectory() as directory, patch("scripts.android_storage_hook.stage_pocketbase"):
            activity = Path(directory) / 'src/main/java/org/kivy/android/PythonActivity.java'
            activity.parent.mkdir(parents=True)
            activity.write_text(ACTIVITY)
            before_apk_assemble(SimpleNamespace(_dist=SimpleNamespace(dist_dir=directory)))
            self.assertIn('PornFetchDisplay.install(this);', activity.read_text())
            self.assertTrue((activity.parent / 'PornFetchDisplay.java').exists())
            self.assertTrue((activity.parent / 'PornFetchStorage.java').exists())
            self.assertTrue((activity.parent / 'PornFetchDownloadService.java').exists())
            self.assertIn('PornFetchStorage.install(this);', activity.read_text())
            self.assertLess(activity.read_text().index('PornFetchStorage.install(this);'),
                            activity.read_text().index('super.onCreate(savedInstanceState);'))
            self.assertTrue((activity.parent / 'PornFetchVault.java').exists())
            self.assertLess(activity.read_text().index('PornFetchVault.install(this);'),
                            activity.read_text().index('super.onCreate(savedInstanceState);'))
            first = activity.read_text()
            before_apk_assemble(SimpleNamespace(_dist=SimpleNamespace(dist_dir=directory)))
            self.assertEqual(activity.read_text(), first)

    def test_hook_patches_build_py_adaptive_icon(self):
        with tempfile.TemporaryDirectory() as directory:
            build_py = Path(directory) / 'build.py'
            build_py.write_text("shutil.copy(args.icon_bg, join(res_dir, 'mipmap/icon_background.png'))\n")
            before_apk_build(SimpleNamespace(_dist=SimpleNamespace(dist_dir=directory)))
            self.assertIn("ensure_dir(join(res_dir, 'mipmap-anydpi-v26'))", build_py.read_text())


class StorageCopyTests(unittest.TestCase):
    def test_export_name_identifies_transport_streams_without_changing_the_queue_file(self):
        source = Path(self.enterContext(tempfile.TemporaryDirectory())) / "clip #1.MP4"
        packet = b"\x47\x40\x00\x10" + bytes(184)
        for data in (b"", b"\x00\x00\x00\x18ftypisom" + bytes(1100), packet * 4, b"G" + bytes(939),
                     (b"G" + bytes(187)) * 5):
            source.write_bytes(data)
            self.assertEqual(media_export_name(source), source.name)
        source.write_bytes(packet * 5)
        self.assertEqual(media_export_name(source), "clip #1.ts")
        self.assertEqual(source.read_bytes(), packet * 5)

    def test_picker_preserves_document_ids_and_rejects_malformed_destinations(self):
        for value in ("", "content://", "content://provider", "content:///tree/id", "content://provider/tree/%broken",
                      "https://example.test/other", "file:relative", "content://provider/tree/id?query=1"):
            with self.subTest(value=value):
                self.assertEqual(android_storage.picker_folder(value), "")
        folder = "content://10@provider/tree/primary%3AA%2FB%20C%23"
        self.assertEqual(android_storage.picker_folder(folder.replace("%20", " ")), folder)
        with tempfile.TemporaryDirectory() as directory:
            local = QUrl.fromLocalFile(directory).toString()
            self.assertEqual(QUrl(android_storage.picker_folder(local)), QUrl.fromLocalFile(directory))

    def test_uri_preserves_tree_id_and_encodes_filename(self):
        tree = 'content://com.android.externalstorage.documents/tree/primary%3AMovies%2FTest'
        destination = folder_destination(QUrl(tree), '100% #é.mp4')
        self.assertEqual(destination, tree + '/100%25%20%23%C3%A9.mp4')

    def test_copy_and_same_file_preserve_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'source.mp4'
            source.write_bytes(b'video' * 300000)
            destination = folder_destination(QUrl.fromLocalFile(directory), 'copy.mp4')
            copy_download_file(source, destination)
            self.assertEqual(Path(destination).read_bytes(), source.read_bytes())
            copy_download_file(source, str(source))
            self.assertEqual(source.stat().st_size, 1500000)

    def test_flush_failure_is_reported(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'source.mp4'
            source.write_bytes(b'video')
            with patch('src.backend.android_storage.QFile') as file_type:
                target = file_type.return_value
                target.open.return_value = True
                target.write.return_value = 5
                target.flush.return_value = False
                target.errorString.return_value = 'write failed'
                with self.assertRaisesRegex(OSError, 'write failed'):
                    copy_download_file(source, 'content://provider/document/1')
                target.close.assert_called_once()

    def test_hard_link_to_source_is_not_truncated_or_replaced(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        source, alias = root / "source.mp4", root / "alias.mp4"
        source.write_bytes(b"finished")
        alias.hardlink_to(source)
        copy_download_file(source, str(alias))
        self.assertTrue(source.samefile(alias))
        self.assertEqual(source.read_bytes(), b"finished")

    def test_interrupted_document_copy_closes_writer_and_only_removes_new_file(self):
        source = Path(self.enterContext(tempfile.TemporaryDirectory())) / "video.mp4"
        source.write_bytes(b"finished")
        for existed in (False, True):
            with self.subTest(existed=existed), patch.object(android_storage, "QFile") as file_type:
                stop = Event()
                file_type.exists.return_value = existed
                target = file_type.return_value
                target.open.return_value = True

                def partial_write(data):
                    stop.set()
                    return 2

                target.write.side_effect = partial_write
                with self.assertRaises(InterruptedError):
                    copy_download_file(source, "content://provider/document/1", stop=stop)
                target.write.assert_called_once()
                target.close.assert_called_once()
                self.assertEqual(bool(target.open.call_args.args[0] & QIODevice.OpenModeFlag.NewOnly), not existed)
                self.assertEqual(target.remove.call_count, int(not existed))

    def test_document_provider_without_exclusive_create_never_deletes_unverified_target(self):
        source = Path(self.enterContext(tempfile.TemporaryDirectory())) / "video.mp4"
        source.write_bytes(b"finished")
        with patch.object(android_storage, "QFile") as file_type:
            file_type.exists.return_value = False
            target = file_type.return_value
            target.open.side_effect = [False, True]
            target.write.return_value = -1
            target.errorString.return_value = "interrupted"
            with self.assertRaisesRegex(OSError, "interrupted"):
                copy_download_file(source, "content://provider/document/1")
            self.assertFalse(target.open.call_args.args[0] & QIODevice.OpenModeFlag.NewOnly)
            target.close.assert_called_once()
            target.remove.assert_not_called()

    def test_interrupted_local_write_preserves_destination_and_removes_staging_file(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        source, destination = root / "source.mp4", root / "output.mp4"
        source.write_bytes(b"x" * (1024 * 1024 + 1))
        destination.write_bytes(b"previous")
        stop = Event()

        class InterruptedCopy(QSaveFile):
            def write(self, data):
                result = super().write(data)
                stop.set()
                return result

        with patch.object(android_storage, "QSaveFile", InterruptedCopy), self.assertRaises(InterruptedError):
            copy_download_file(source, str(destination), stop=stop)
        self.assertEqual(destination.read_bytes(), b"previous")
        self.assertEqual(set(root.iterdir()), {source, destination})
        copy_download_file(source, str(destination), skip_existing=True)
        self.assertEqual(destination.read_bytes(), b"previous")
        copy_download_file(source, str(destination))
        self.assertEqual(destination.read_bytes(), source.read_bytes())

    def test_failed_flush_discards_local_staging_file(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        source = root / "source.mp4"
        source.write_bytes(b"finished")

        class FailedFlush(QSaveFile):
            def flush(self):
                return False

        with patch.object(android_storage, "QSaveFile", FailedFlush), self.assertRaises(OSError):
            copy_download_file(source, str(root / "output.mp4"))
        self.assertEqual(list(root.iterdir()), [source])


class CopyCancellationTests(unittest.IsolatedAsyncioTestCase):
    async def test_stop_and_task_cancellation_wait_for_writer_exit(self):
        loop = asyncio.get_running_loop()
        for cancel_task in (False, True):
            started, exited = asyncio.Event(), Event()
            stop_event = asyncio.Event()

            def copy(*args, stop, **kwargs):
                loop.call_soon_threadsafe(started.set)
                if stop.wait(3):
                    exited.set()

            with self.subTest(cancel_task=cancel_task), patch.object(android_storage, "copy_download_file", copy):
                task = asyncio.create_task(copy_to_folder(Path("source"), "target", False, stop_event))
                await asyncio.wait_for(started.wait(), 2)
                if cancel_task:
                    task.cancel()
                else:
                    stop_event.set()
                with self.assertRaises(asyncio.CancelledError):
                    await task
                self.assertTrue(exited.is_set())


class SharedDownloadsTests(unittest.IsolatedAsyncioTestCase):
    uri = "content://media/external_primary/downloads/7"

    def setUp(self):
        private = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        (private / "storage-capabilities.json").write_text('{"sharedDownloads": true}')
        self.source = private / "video.mp4"
        self.source.write_bytes(b"completed download")
        self.directory = private / "storage-requests"
        self.enterContext(patch.dict(os.environ, {"ANDROID_PRIVATE": str(private)}))
        self.watcher_type = self.enterContext(patch.object(android_storage, "QFileSystemWatcher"))
        self.watcher = self.watcher_type.return_value

    def tearDown(self):
        self.assertFalse(android_storage._ResultWatcher.active)
        self.assertEqual(list(self.directory.iterdir()), [])
        self.assertEqual(self.source.read_bytes(), b"completed download")

    def reply(self, request, data):
        response = request.with_name(request.name.replace(".request.json", ".result.json"))
        response.write_bytes(data)
        self.watcher.directoryChanged.connect.call_args.args[0]()

    async def test_native_export_and_lookup_use_the_same_display_name(self):
        for lookup in (False, True):
            task = asyncio.create_task(save_shared_download(self.source, True, lookup_only=lookup, display_name="video.ts"))
            await asyncio.sleep(0)
            request, = self.directory.glob("*.request.json")
            command = json.loads(request.read_text())
            self.assertEqual(command["source"], str(self.source))
            self.assertEqual(command["displayName"], "video.ts")
            self.assertEqual(command.get("lookupOnly", False), lookup)
            self.reply(request, json.dumps({"ok": True, "uri": self.uri}).encode())
            self.assertEqual(await task, self.uri)

    async def test_native_result_is_awaited_and_export_errors_propagate(self):
        for result in ({"ok": True, "uri": self.uri}, {"ok": False, "error": "Storage unavailable"}):
            with self.subTest(result=result):
                task = asyncio.create_task(save_shared_download(self.source, True))
                await asyncio.sleep(0)
                request, = self.directory.glob("*.request.json")
                self.assertEqual(json.loads(request.read_text()), {"source": str(self.source), "skipExisting": True})
                self.reply(request, json.dumps(result).encode())
                if result["ok"]:
                    self.assertEqual(await task, self.uri)
                else:
                    with self.assertRaisesRegex(OSError, "Storage unavailable"):
                        await task
                self.assertEqual(list(self.directory.iterdir()), [])

    async def test_malformed_results_fail_immediately_and_release_the_watcher(self):
        invalid = [b"{", b"[]", b"null", b'{"ok":true}', b'{"ok":1}', b'{"ok":false,"error":2}']
        for uri in (None, "file:///tmp/a", "content://", "content:///x", "content://media/", "content://bad host/id"):
            invalid.append(json.dumps({"ok": True, "uri": uri}).encode())
        for data in invalid:
            with self.subTest(data=data):
                task = asyncio.create_task(save_shared_download(self.source, False))
                await asyncio.sleep(0)
                request, = self.directory.glob("*.request.json")
                self.reply(request, data)
                with self.assertRaises(OSError) as raised:
                    await asyncio.wait_for(task, 1)
                self.assertNotIsInstance(raised.exception, TimeoutError)
                self.assertEqual(list(self.directory.iterdir()), [])

    async def test_lookup_and_copy_timeouts_are_independent(self):
        self.assertLess(android_storage.LOOKUP_TIMEOUT_SECONDS, android_storage.EXPORT_TIMEOUT_SECONDS)
        for lookup, name in ((True, "LOOKUP_TIMEOUT_SECONDS"), (False, "EXPORT_TIMEOUT_SECONDS")):
            with self.subTest(lookup=lookup), patch.object(android_storage, name, 0):
                async with asyncio.timeout(1):
                    with self.assertRaises(TimeoutError):
                        await save_shared_download(self.source, True, lookup_only=lookup)
                self.assertEqual(list(self.directory.iterdir()), [])

    async def test_parallel_requests_share_watcher_and_one_can_be_cancelled(self):
        stop = asyncio.Event()
        export = asyncio.create_task(save_shared_download(self.source, False, stop_event=stop))
        lookup = asyncio.create_task(save_shared_download(self.source, True, lookup_only=True))
        await asyncio.sleep(0)
        self.watcher_type.assert_called_once()
        requests = {json.loads(p.read_bytes()).get("lookupOnly", False): p for p in self.directory.glob("*.request.json")}
        self.assertEqual(len(requests), 2)
        stop.set()
        with self.assertRaises(asyncio.CancelledError):
            await asyncio.wait_for(export, 1)
        self.assertFalse(requests[False].exists())
        self.watcher.deleteLater.assert_not_called()
        self.reply(requests[True], json.dumps({"ok": True, "uri": self.uri}).encode())
        self.assertEqual(await lookup, self.uri)
        self.watcher.deleteLater.assert_called_once()

    async def test_task_cancellation_removes_pending_native_request(self):
        task = asyncio.create_task(save_shared_download(self.source, False))
        await asyncio.sleep(0)
        self.assertTrue(list(self.directory.glob("*.request.json")))
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.watcher.deleteLater.assert_called_once()

    async def test_unavailable_watcher_fails_before_submitting_request(self):
        self.watcher.directories.return_value = []
        with self.assertRaisesRegex(OSError, "monitor"):
            await save_shared_download(self.source, False)
        self.watcher.deleteLater.assert_called_once()
