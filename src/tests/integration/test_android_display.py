"""Android window and vehicle state across native file replacements."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtTest import QSignalSpy

from src.backend.android_bridge import AndroidDisplay


class AndroidDisplayTests(unittest.TestCase):
    def setUp(self):
        self.app = QCoreApplication.instance() or QCoreApplication([])

    def test_atomic_outline_update_and_desktop_fallback(self):
        self.assertEqual(AndroidDisplay().outline, {})
        self.assertTrue(AndroidDisplay().keyboardNavigation)
        with tempfile.TemporaryDirectory() as directory:
            bridge = AndroidDisplay(directory)
            self.assertFalse(bridge.keyboardNavigation)
            geometry = dict(keyboardNavigation=True, width=1200, height=2500, corners=[
                dict(x=134, y=50, radius=134), dict(x=1066, y=50, radius=134),
                dict(x=1066, y=2450, radius=134), dict(x=134, y=2450, radius=134)])
            changes = QSignalSpy(bridge.outlineChanged)
            temporary = Path(directory) / "outline.tmp"
            temporary.write_text(json.dumps(geometry))
            temporary.replace(Path(directory) / "display-outline.json")
            self.assertTrue(changes.count() or changes.wait(3000))
            self.assertEqual(bridge.outline, geometry)
            self.assertEqual(changes.count(), 1)
            self.assertTrue(bridge.keyboardNavigation)
            bridge.refresh()
            self.assertEqual(changes.count(), 1)

    def test_touch_device_keeps_keyboard_navigation_disabled(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "display-outline.json"
            path.write_text(json.dumps(dict(width=400, height=800, keyboardNavigation=False,
                corners=[dict(x=0, y=0, radius=0)] * 4)))
            self.assertFalse(AndroidDisplay(directory).keyboardNavigation)

    def test_tv_policy_and_browser_free_web_links(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "display-outline.json"
            path.write_text(json.dumps(dict(width=1920, height=1080, keyboardNavigation=True,
                television=True, corners=[dict(x=0, y=0, radius=0)] * 4)))
            bridge = AndroidDisplay(directory)
            self.assertTrue(bridge.television)
            links = []
            bridge.webLinkRequested.connect(links.append)
            with patch("src.backend.android_bridge.QDesktopServices.openUrl") as browser:
                bridge.open_web_link(QUrl("https://pornfetch.to/"))
                browser.assert_not_called()
            self.assertEqual(links, ["https://pornfetch.to/"])
            bridge.install_url_handlers()
            try:
                self.assertTrue(QDesktopServices.openUrl(QUrl("https://pornfetch.to/download")))
                self.assertEqual(links[-1], "https://pornfetch.to/download")
            finally:
                bridge.close()
            with patch("src.backend.android_bridge.QDesktopServices.openUrl") as browser:
                AndroidDisplay().open_web_link(QUrl("https://pornfetch.to/"))
                browser.assert_called_once()

    def test_vehicle_state_arrives_before_geometry_and_switches_controller_policy(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "automotive-state.json"
            state = dict(automotive=True, carMode=True, systemNavigation=True,
                         controllerNavigation=True, foreground=True, restricted=True, restrictionsKnown=True)
            path.write_text(json.dumps(state))
            bridge = AndroidDisplay(directory)
            self.assertTrue(bridge.automotive)
            self.assertTrue(bridge.carMode)
            self.assertTrue(bridge.systemNavigation)
            self.assertTrue(bridge.interactionBlocked)
            self.assertTrue(bridge.keyboardNavigation)
            links = []
            bridge.webLinkRequested.connect(links.append)
            bridge.open_web_link(QUrl("https://pornfetch.to/"))
            self.assertEqual(links, [])
            state.update(restricted=False, controllerNavigation=False, foreground=False)
            changes = QSignalSpy(bridge.carStateChanged)
            temporary = path.with_suffix(".tmp")
            temporary.write_text(json.dumps(state))
            temporary.replace(path)
            self.assertTrue(changes.count() or changes.wait(3000))
            self.assertFalse(bridge.interactionBlocked)
            self.assertFalse(bridge.keyboardNavigation)
            self.assertFalse(bridge.foreground)
            bridge.open_web_link(QUrl("https://pornfetch.to/"))
            self.assertEqual(links, ["https://pornfetch.to/"])

    def test_manual_car_layout_does_not_claim_vehicle_restriction_support(self):
        bridge = AndroidDisplay()
        bridge.setCarControls(True)
        self.assertTrue(bridge.carMode)
        self.assertFalse(bridge.automotive)
        self.assertFalse(bridge.interactionBlocked)
        self.assertFalse(bridge.systemNavigation)
        bridge.setCarControls(False)
        self.assertFalse(bridge.carMode)

    def test_bad_vehicle_updates_preserve_restrictions_until_valid_replacement(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "automotive-state.json"
        state = dict(automotive=True, restricted=True, restrictionsKnown=True, carMode=True,
                     systemNavigation=True, controllerNavigation=True, foreground=False, pauseGeneration=2)
        path.write_text(json.dumps(state))
        bridge = AndroidDisplay(str(path.parent))
        changes = QSignalSpy(bridge.carStateChanged)
        navigation = QSignalSpy(bridge.keyboardNavigationChanged)
        path.unlink()
        bridge.refresh()
        self.assertTrue(bridge.interactionBlocked)
        invalid = ["{", "[]", "{}", '{"automotive": true}', '{"restricted": false}']
        for key, value in (("restricted", 0), ("automotive", "false"), ("controllerNavigation", 1),
                           ("foreground", None), ("pauseGeneration", -1), ("pauseGeneration", True),
                           ("pauseGeneration", 2**31)):
            invalid.append(json.dumps({**state, "restricted": False, key: value}))
        for data in invalid:
            with self.subTest(data=data):
                path.write_text(data)
                bridge.refresh()
                self.assertTrue(bridge.interactionBlocked)
                self.assertTrue(bridge.keyboardNavigation)
                self.assertFalse(bridge.foreground)
                self.assertEqual(bridge.pauseGeneration, 2)
        self.assertEqual(changes.count(), 0)
        self.assertEqual(navigation.count(), 0)
        state.update(restricted=False, controllerNavigation=False)
        path.write_text(json.dumps(state))
        bridge.refresh()
        self.assertFalse(bridge.interactionBlocked)
        self.assertEqual(changes.count(), 1)
        self.assertEqual(navigation.count(), 1)

    def test_missing_and_invalid_outlines_keep_last_geometry_and_input_mode(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "display-outline.json"
        corner = dict(x=-3, y=8, radius=12)
        geometry = dict(width=800, height=400, keyboardNavigation=True, television=True, corners=[corner] * 4)
        path.write_text(json.dumps(geometry))
        bridge = AndroidDisplay(str(path.parent))
        changes = QSignalSpy(bridge.outlineChanged)
        television = QSignalSpy(bridge.televisionChanged)
        navigation = QSignalSpy(bridge.keyboardNavigationChanged)
        path.unlink()
        bridge.refresh()
        self.assertEqual(bridge.outline, geometry)
        invalid = ["{", "null", "[]", "{}"]
        for key, value in (("width", True), ("height", 0), ("width", float("inf")), ("television", 1),
                           ("keyboardNavigation", "false"), ("corners", [corner] * 3)):
            invalid.append(json.dumps({**geometry, key: value}))
        for bad in (None, {}, dict(corner, radius=-1), dict(corner, x="nan"), dict(corner, y=float("nan")),
                    dict(corner, x=float("-inf")), dict(corner, radius=True)):
            invalid.append(json.dumps(dict(geometry, corners=[bad, corner, corner, corner])))
        for data in invalid:
            with self.subTest(data=data):
                path.write_text(data)
                bridge.refresh()
                self.assertEqual(bridge.outline, geometry)
                self.assertTrue(bridge.television)
                self.assertTrue(bridge.keyboardNavigation)
        self.assertEqual((changes.count(), television.count(), navigation.count()), (0, 0, 0))
        path.write_text(json.dumps(dict(geometry, television=False, keyboardNavigation=False)))
        bridge.refresh()
        self.assertEqual((changes.count(), television.count(), navigation.count()), (1, 1, 1))

    def test_refresh_reads_only_changed_files_and_detects_same_time_replacement(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = directory / "display-outline.json"
        car = directory / "automotive-state.json"
        state = dict(automotive=True, restricted=True, controllerNavigation=True)
        geometry = dict(width=400, height=800, corners=[dict(x=0, y=0, radius=0)] * 4)
        car.write_text(json.dumps(state))
        path.write_text(json.dumps(geometry))
        version = path.stat()
        bridge = AndroidDisplay(str(directory))
        outlines = QSignalSpy(bridge.outlineChanged)
        vehicles = QSignalSpy(bridge.carStateChanged)
        navigation = QSignalSpy(bridge.keyboardNavigationChanged)
        read = Path.read_bytes
        with patch.object(Path, "read_bytes", autospec=True, side_effect=read) as reads:
            (directory / "unrelated").touch()
            bridge.refresh()
            reads.assert_not_called()
            temporary = path.with_suffix(".tmp")
            resized = dict(geometry, width=600)
            temporary.write_text(json.dumps(resized))
            os.utime(temporary, ns=(version.st_atime_ns, version.st_mtime_ns))
            temporary.replace(path)
            bridge.refresh()
            bridge.refresh()
            reads.assert_called_once_with(path)
            self.assertEqual(bridge.outline, resized)
            self.assertEqual(outlines.count(), 1)
            reads.reset_mock()
            temporary.write_text(json.dumps(state))
            temporary.replace(car)
            bridge.refresh()
            reads.assert_called_once_with(car)
            self.assertEqual(vehicles.count(), 0)
        # A controller-to-keyboard handoff leaves effective navigation enabled.
        observed = []
        bridge.carStateChanged.connect(lambda: observed.append(bridge.keyboardNavigation))
        car.write_text(json.dumps(dict(state, controllerNavigation=False)))
        path.write_text(json.dumps(dict(geometry, keyboardNavigation=True)))
        bridge.refresh()
        self.assertEqual(observed, [True])
        self.assertEqual(navigation.count(), 0)

    def test_temporary_read_error_does_not_cache_failure_or_block_other_updates(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        car = directory / "automotive-state.json"
        car.write_text(json.dumps(dict(automotive=True, restricted=True)))
        bridge = AndroidDisplay(str(directory))
        car.write_text(json.dumps(dict(automotive=True, restricted=False)))
        geometry = dict(width=400, height=800, corners=[dict(x=0, y=0, radius=0)] * 4)
        (directory / "display-outline.json").write_text(json.dumps(geometry))
        read = Path.read_bytes

        def fail_for_car(path):
            if path == car:
                raise PermissionError
            return read(path)

        with patch.object(Path, "read_bytes", fail_for_car):
            bridge.refresh()
        self.assertTrue(bridge.interactionBlocked)
        self.assertEqual(bridge.outline, geometry)
        bridge.refresh()
        self.assertFalse(bridge.interactionBlocked)
