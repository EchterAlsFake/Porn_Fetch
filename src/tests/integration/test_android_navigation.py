"""Offline touch and Back navigation checks with unrelated services stubbed out."""
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")
os.environ["QML_DISABLE_DISK_CACHE"] = "1"

from PySide6.QtCore import QDeadlineTimer, QMetaObject, QObject, QPoint, Qt, QUrl
from PySide6.QtGui import QGuiApplication, QWheelEvent
from PySide6.QtQml import QQmlApplicationEngine, QQmlComponent
from PySide6.QtQuick import QQuickItem
from PySide6.QtTest import QTest

from src.backend.qml_lifecycle import destroy_qml_engine
from src.frontend.navigation_gestures import NavigationGestures
from src.frontend.UI import resources  # noqa: F401

_app = QGuiApplication.instance() or QGuiApplication([])
UI = Path(__file__).resolve().parents[2] / "frontend/UI"


class AndroidNavigationTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="android-navigation-")
        self.addCleanup(self.directory.cleanup)
        root = Path(self.directory.name)
        for name in ("AndroidMain.qml", "ApplicationStartup.qml", "ApplicationShutdown.qml", "UpdateNotes.qml",
                     "BackSwipeArea.qml", "RemoteNavigation.qml", "NavigationHistory.qml"):
            (root / name).write_text((UI / name).read_text())
        (root / "qmldir").write_text("singleton Theme 1.0 Theme.qml\n")
        (root / "Theme.qml").write_text((UI / "Theme.qml").read_text())
        stubs = {
            "NetworkMigration": """objectName: "migration"; property var settings; property bool pending: false
                visible: false; signal saved(); signal quitRequested(); function open() { visible = true }""",
            "ServiceTorFailureDialog": "property bool presentationBlocked: false",
            "GuestLicenseCheck": """property bool automatic: false; property bool presentationBlocked: false
                property bool managingLicense: false""",
            "ActivityEdge": '''property var outline; property bool active: false
                property color accentColor; property bool animationAllowed: false''',
            "FirstRunSetup": '''objectName: "setup"; property var settings; property string licenseText
                property string reportDisclosure; property bool fullScreen; property bool requireOutputFolder
                property bool active: false; property bool keyboardNavigation; property bool importAfterSetup: false
                signal finished(); signal quitRequested()
                function begin() { active = !settings.setup_completed; return active }''',
            "NotificationPanel": "property bool blocked; function openActivity() {}",
            "AndroidDownloadsPage": 'objectName: "downloadsPage"; property bool cleanupOnStop: false; signal openManager()',
            "AndroidAccountPage": '''Flickable {
                objectName: "accountScroll"; anchors.fill: parent; contentHeight: 1600
                Rectangle { width: parent.width; height: 1600; color: "white" }
                Button { objectName: "accountButton"; x: 40; y: 200; text: "Account action" }
            }''',
            "AndroidSettingsPage": '''property bool tablet: false; property int section: -1
                property var titles: ["Downloads", "Performance"]
                function goBack() { section = -1 }
                ComboBox { objectName: "settingsCombo"; x: 120; y: 180; width: 220
                    model: ["First", "Second"]; visible: parent.section >= 0
                }''',
            "InfoPage": "property bool mobile: false",
            "SupportedWebsitesPage": '''objectName: "supportedWebsitesPage"; property bool showBackButton: true
                property bool showHeading: true; signal backRequested()''',
            "AndroidMorePage": "signal openActivity(); signal openPage(int index)",
            "DownloadManagerPage": '''objectName: "downloadManagerPage"; property bool cleanupOnStop: false
                property bool showHeading: true; signal queueRequested()''',
            "CreatorsPage": 'objectName: "creatorsPage"; property bool showBackButton: true; property string selectedId: ""; readonly property bool detailOpen: selectedId !== ""; function restoreSource(id) { selectedId = id }',
        }
        for name, body in stubs.items():
            (root / f"{name}.qml").write_text("import QtQuick\nimport QtQuick.Controls\nItem { " + body + " }")
        (root / "AppButton.qml").write_text("import QtQuick.Controls\nButton {}")
        (root / "ContrastPopupBackground.qml").write_text("import QtQuick\nItem { property var popup }")
        self.engine = QQmlApplicationEngine()
        self.addCleanup(destroy_qml_engine, self.engine)
        self.warnings = []
        self.engine.warnings.connect(lambda errors: self.warnings.extend(e.toString() for e in errors))
        self.context_objects = []
        definitions = {
            "appSettings": '''property int font_size: 12; property bool dark_mode: false
                property string accent_color: "blue"; property bool activity_glow_enabled: false
                property bool reduced_motion: false; property bool anonymous_mode: false
                signal anonymousModeChanged()
                property bool smoke_test: true; property bool setup_completed: true
                property bool update_checks: false; property bool update_prompts: true
                property string service_transport: "direct"''',
            "backend": '''property bool activityActive: false; property string errorReportDisclosure: ""
                signal shutdown_complete(); signal updateAvailable(var details)
                signal updateStatus(string status); signal updateProgress(real current, real total)
                signal updateCheckStarted(); signal updateFinished()
                property int shutdownRequests: 0; property bool shuttingDown: false
                function initiate_shutdown() { ++shutdownRequests; shuttingDown = true }
                property int services: 0; property int checks: 0
                function start_configured_services() { ++services }
                function check_for_updates_background() { ++checks }''',
            "androidDisplay": '''property var outline: []; property bool keyboardNavigation: true
                property bool television: false; property bool carMode: false
                property bool systemNavigation: false; property bool interactionBlocked: false
                property bool restrictionsKnown: true; property bool foreground: true
                property int pauseGeneration: 0
                signal webLinkRequested(string address); signal carStateChanged()''',
            "torStatus": "property string text: ''",
        }
        for name, body in definitions.items():
            component = QQmlComponent(self.engine)
            component.setData(("import QtQuick\nQtObject { " + body + " }").encode(), QUrl())
            obj = component.create()
            self.assertIsNotNone(obj, component.errors())
            obj.setParent(self.engine)
            self.context_objects.append(obj)
            self.engine.rootContext().setContextProperty(name, obj)
        self.engine.rootContext().setContextProperty("applicationLicenseText", "test")
        self.engine.load(QUrl.fromLocalFile(str(root / "AndroidMain.qml")))
        self.assertTrue(self.engine.rootObjects(), self.warnings)
        self.window = self.engine.rootObjects()[0]
        NavigationGestures(self.window)
        QTest.qWait(50)
        self.device = QTest.createTouchDevice()

    def tearDown(self):
        self.window.setProperty("safeToClose", True)
        self.window.close()

    def visual_item(self, name):
        def find(item):
            if item.objectName() == name:
                return item
            for child in item.childItems():
                found = find(child)
                if found is not None:
                    return found
            return None
        result = find(self.window.contentItem())
        if result is None:
            self.fail(f"Missing visual item: {name}")
        return result

    def test_selected_navigation_caption_stays_legible_on_light_and_dark_surfaces(self):
        settings = self.context_objects[0]
        settings.setProperty("accent_color", "#ff9800")
        selected = self.visual_item("mobileNavigation-0")
        caption = next(child for child in selected.property("contentItem").childItems() if child.property("text"))
        self.assertEqual(caption.property("color").name(), "#202431")
        settings.setProperty("dark_mode", True)
        self.assertEqual(caption.property("color").name(), "#ff9800")
        self.assertEqual(self.warnings, [])

    def test_websites_uses_one_heading_and_the_shell_back_action(self):
        self.window.setProperty("pageIndex", 5)
        self.window.setProperty("pageIndex", 4)
        sites = self.visual_item("supportedWebsitesPage")
        self.assertTrue(sites.isVisible())
        self.assertTrue(self.visual_item("androidBackButton").isVisible())
        self.assertFalse(sites.property("showBackButton"))
        self.assertFalse(sites.property("showHeading"))
        self.context_objects[2].setProperty("systemNavigation", True)
        self.assertTrue(sites.property("showHeading"))
        self.assertFalse(sites.property("showBackButton"))
        sites.backRequested.emit()
        self.assertEqual(self.window.property("pageIndex"), 5)
        self.assertEqual(self.warnings, [])

    def test_transfer_manager_inherits_current_cleanup_setting_and_returns_to_queue(self):
        downloads = self.visual_item("downloadsPage")
        manager = self.visual_item("downloadManagerPage")
        downloads.setProperty("cleanupOnStop", True)
        downloads.openManager.emit()
        self.assertTrue(manager.isVisible())
        self.assertTrue(manager.property("cleanupOnStop"))
        self.assertFalse(manager.property("showHeading"))
        self.context_objects[2].setProperty("systemNavigation", True)
        self.assertTrue(manager.property("showHeading"))
        downloads.setProperty("cleanupOnStop", False)
        self.assertFalse(manager.property("cleanupOnStop"))
        manager.queueRequested.emit()
        self.assertTrue(downloads.isVisible())
        self.assertEqual(self.warnings, [])

    def test_setup_follows_migration_and_only_starts_services_once(self):
        settings, backend = self.context_objects[:2]
        startup = self.window.findChild(QObject, "applicationStartup")
        migration = self.window.findChild(QObject, "migration")
        wizard = self.window.findChild(QObject, "setup")
        settings.setProperty("smoke_test", False)
        settings.setProperty("setup_completed", False)
        settings.setProperty("update_checks", True)
        migration.setProperty("pending", True)
        startup.begin()
        self.assertTrue(migration.property("visible"))
        self.assertFalse(wizard.property("active"))
        migration.setProperty("pending", False)
        migration.setProperty("visible", False)
        migration.saved.emit()
        self.assertTrue(wizard.property("active"))
        self.assertEqual(backend.property("services"), 0)
        settings.setProperty("setup_completed", True)
        wizard.setProperty("active", False)
        wizard.finished.emit()
        wizard.finished.emit()
        startup.begin()
        self.assertEqual(backend.property("services"), 1)
        self.assertEqual(backend.property("checks"), 1)
        dialog = self.window.findChild(QObject, "updateDialog")
        backend.updateAvailable.emit({"version": "1", "automatic": True})
        self.assertFalse(dialog.property("visible"))
        backend.updateAvailable.emit({"version": "1", "automatic": False})
        self.assertTrue(dialog.property("visible"))
        self.assertEqual(self.warnings, [])

    def test_repeated_close_and_quit_share_one_request_and_block_late_startup(self):
        settings, backend = self.context_objects[:2]
        settings.setProperty("smoke_test", False)
        settings.setProperty("update_checks", True)
        self.window.findChild(QObject, "setup").quitRequested.emit()
        self.window.close()
        self.window.close()
        self.assertTrue(self.window.isVisible())
        self.assertEqual(backend.property("shutdownRequests"), 1)
        self.window.findChild(QObject, "applicationStartup").begin()
        self.assertEqual(backend.property("services"), 0)
        self.assertEqual(backend.property("checks"), 0)
        backend.shutdown_complete.emit()
        self.assertFalse(self.window.isVisible())
        self.assertTrue(self.window.property("safeToClose"))
        self.assertEqual(self.warnings, [])

    def test_private_history_retains_creators_and_transfers_but_skips_info(self):
        settings = self.context_objects[0]
        for page in (7, 3, 5, 6):
            self.window.setProperty("pageIndex", page)
        settings.setProperty("anonymous_mode", True)
        settings.anonymousModeChanged.emit()
        self.assertEqual(self.window.property("pageIndex"), 6)
        self.back()
        self.assertEqual(self.window.property("pageIndex"), 7)
        self.back()
        self.assertEqual(self.window.property("pageIndex"), 0)
        self.assertEqual(self.warnings, [])

    def test_tablet_sidebar_displays_full_website_label(self):
        for width in (680, 900):
            with self.subTest(width=width):
                self.window.resize(width, 630)
                QTest.qWait(50)
                caption = self.visual_item("sidebarCaption-4")
                self.assertTrue(caption.isVisible())
                self.assertFalse(caption.property("truncated"))
                self.assertLessEqual(caption.property("paintedHeight"), caption.height() + 1)
        self.assertEqual(self.warnings, [])

    def back(self):
        QMetaObject.invokeMethod(self.window, "goBack")
        QTest.qWait(10)

    def swipe(self, start, end):
        QTest.touchEvent(self.window, self.device).press(0, QPoint(*start), self.window).commit()
        for part in (.2, .5, .8, 1):
            point = QPoint(round(start[0] + (end[0] - start[0]) * part),
                           round(start[1] + (end[1] - start[1]) * part))
            QTest.touchEvent(self.window, self.device).move(0, point, self.window).commit()
            QTest.qWait(10)
        QTest.touchEvent(self.window, self.device).release(0, QPoint(*end), self.window).commit()
        QTest.qWait(10)

    def two_finger_swipe(self, dx, dy=0, x=190, y=320, staggered=False, before_release=None):
        points = [QPoint(x, y), QPoint(x + 24, y + 70)]
        sequence = QTest.touchEvent(self.window, self.device)
        sequence.press(0, points[0], self.window)
        if staggered:
            sequence.commit()
            sequence.stationary(0)
        sequence.press(1, points[1], self.window)
        sequence.commit()
        for step in range(1, 6):
            offset = QPoint(round(dx * step / 5), round(dy * step / 5))
            for i, p in enumerate(points):
                sequence.move(i, p + offset, self.window)
            sequence.commit()
            QTest.qWait(8)
        if before_release:
            before_release()
        for i, p in enumerate(points):
            sequence.release(i, p + QPoint(dx, dy), self.window)
        sequence.commit()
        QTest.qWait(20)

    def test_two_finger_history_includes_sections_and_discards_forward_branch(self):
        self.window.setProperty("pageIndex", 2)
        settings = self.window.findChild(QQuickItem, "androidSettingsPage")
        settings.setProperty("section", 1)
        self.two_finger_swipe(130)
        self.assertEqual(settings.property("section"), -1)
        self.two_finger_swipe(-130)
        self.assertEqual(settings.property("section"), 1)
        self.two_finger_swipe(130, x=10)
        self.assertEqual(self.window.property("pageIndex"), 2)
        self.assertEqual(settings.property("section"), -1)
        self.window.setProperty("pageIndex", 1)
        self.two_finger_swipe(-130)
        self.two_finger_swipe(25, 140)
        self.assertEqual(self.window.property("pageIndex"), 1)
        dialog = self.window.findChild(QObject, "updateDialog")
        QMetaObject.invokeMethod(dialog, "open")
        QTest.qWait(100)
        self.two_finger_swipe(130)
        self.assertEqual(self.window.property("pageIndex"), 1)
        self.assertEqual(self.warnings, [])

    def test_swiping_over_a_combo_box_does_not_open_it(self):
        self.window.setProperty("pageIndex", 2)
        settings = self.window.findChild(QQuickItem, "androidSettingsPage")
        settings.setProperty("section", 1)
        combo = self.window.findChild(QQuickItem, "settingsCombo")
        origin = combo.mapToScene(combo.boundingRect().center()).toPoint()
        for dx, expected in ((-100, 1), (100, -1), (-100, 1)):
            self.two_finger_swipe(dx, x=origin.x(), y=origin.y(), staggered=True)
            self.assertEqual(settings.property("section"), expected)
            self.assertFalse(combo.property("down"))

    def test_swipe_indicator_tracks_progress_and_clears_after_release(self):
        self.window.setProperty("pageIndex", 2)
        indicator = self.visual_item("historySwipeIndicator")

        def verify(back, ready):
            self.assertTrue(indicator.property("showing"))
            self.assertEqual(indicator.property("ready"), ready)
            self.assertEqual(indicator.property("back"), back)
            self.assertEqual(indicator.x() < self.window.width() / 2, back)

        self.two_finger_swipe(40, before_release=lambda: verify(True, False))
        self.assertFalse(indicator.property("showing"))
        self.assertEqual(self.window.property("pageIndex"), 2)
        self.two_finger_swipe(130, before_release=lambda: verify(True, True))
        self.assertEqual(self.window.property("pageIndex"), 0)
        self.context_objects[0].setProperty("reduced_motion", True)
        self.two_finger_swipe(-130, before_release=lambda: verify(False, True))
        self.assertEqual(self.window.property("pageIndex"), 2)
        self.assertAlmostEqual(indicator.x() + indicator.width(), self.window.width())
        QTest.qWait(320)
        self.assertFalse(indicator.isVisible())
        self.two_finger_swipe(15, 120, before_release=lambda: self.assertFalse(indicator.property("showing")))

    def test_touchpad_swipe_navigates_once_per_scroll_sequence(self):
        self.window.setProperty("pageIndex", 1)
        self.window.setProperty("pageIndex", 2)
        pos = QPoint(180, 400)

        def wheel(dx, dy, phase, inverted=True, pixels=True):
            event = QWheelEvent(pos, self.window.mapToGlobal(pos), QPoint(dx, dy) if pixels else QPoint(),
                                QPoint(dx, dy), Qt.NoButton, Qt.NoModifier, phase, inverted)
            QGuiApplication.sendEvent(self.window, event)

        def stroke(dx, dy, inverted=True, pixels=True):
            wheel(0, 0, Qt.ScrollBegin, inverted, pixels)
            for _ in range(10):
                wheel(dx, dy, Qt.ScrollUpdate, inverted, pixels)
            wheel(0, 0, Qt.ScrollEnd, inverted, pixels)

        stroke(-30, 0)  # No forward history yet.
        stroke(15, 35)
        stroke(120, 0, pixels=False)
        self.assertEqual(self.window.property("pageIndex"), 2)
        indicator = self.visual_item("historySwipeIndicator")
        wheel(0, 0, Qt.ScrollBegin)
        wheel(24, 0, Qt.ScrollUpdate)
        self.assertTrue(indicator.property("showing"))
        first_x = indicator.x()
        wheel(32, 0, Qt.ScrollUpdate)
        QTest.qWait(80)
        self.assertGreater(indicator.x(), first_x)
        wheel(0, 0, Qt.ScrollEnd)
        self.assertFalse(indicator.property("showing"))
        stroke(30, 2)
        self.assertEqual(self.window.property("pageIndex"), 1)
        QTest.qWait(270)
        self.assertTrue(indicator.property("showing"))
        QTest.qWait(480)
        self.assertFalse(indicator.isVisible())
        stroke(30, 0, inverted=False)
        self.assertEqual(self.window.property("pageIndex"), 2)
        dialog = self.window.findChild(QObject, "updateDialog")
        QMetaObject.invokeMethod(dialog, "open")
        QTest.qWait(100)
        stroke(30, 0)
        self.assertEqual(self.window.property("pageIndex"), 2)
        self.assertEqual(self.warnings, [])

    def test_creator_detail_returns_to_library_before_leaving_page(self):
        self.window.setProperty("pageIndex", 7)
        page = self.window.findChild(QObject, "creatorsPage")
        page.setProperty("selectedId", "example")
        self.back()
        self.assertEqual(self.window.property("pageIndex"), 7)
        self.assertFalse(page.property("detailOpen"))
        self.back()
        self.assertEqual(self.window.property("pageIndex"), 0)

    def test_tv_sidebar_and_web_link_dialog_use_remote_controls(self):
        self.context_objects[2].setProperty("television", True)
        self.window.resize(1280, 720)
        QTest.qWait(60)
        sidebar = self.visual_item("sidebarNavigation-0")
        sidebar.forceActiveFocus(Qt.TabFocusReason)
        QTest.keyClick(self.window, Qt.Key_Down)
        account = self.visual_item("sidebarNavigation-1")
        self.assertTrue(account.hasActiveFocus())
        QTest.keyClick(self.window, Qt.Key_Select)
        QTest.qWait(30)
        self.assertEqual(self.window.property("pageIndex"), 1)
        button = self.window.findChild(QQuickItem, "accountButton")
        self.assertTrue(button.hasActiveFocus())
        self.context_objects[2].webLinkRequested.emit("https://pornfetch.to/")
        QTest.qWait(100)
        dialog = self.window.findChild(QObject, "tvWebLinkDialog")
        self.assertTrue(dialog.property("visible"))
        self.assertEqual(dialog.property("address"), "https://pornfetch.to/")
        QTest.keyClick(self.window, Qt.Key_Back)
        QTest.qWait(350)
        self.assertFalse(dialog.property("visible"))
        self.assertTrue(button.hasActiveFocus())
        self.assertEqual(self.window.property("pageIndex"), 1)
        self.assertEqual(self.warnings, [])

    def test_car_layout_provides_exit_and_defers_to_system_navigation(self):
        display = self.context_objects[2]
        display.setProperty("carMode", True)
        self.window.resize(1080, 600)
        QTest.qWait(50)
        close = self.window.findChild(QQuickItem, "androidCloseButton")
        self.assertTrue(close.isVisible())
        self.window.setProperty("pageIndex", 1)
        QTest.qWait(30)
        back = self.window.findChild(QQuickItem, "androidBackButton")
        self.assertTrue(back.isVisible())
        display.setProperty("systemNavigation", True)
        QTest.qWait(30)
        self.assertFalse(back.isVisible())
        self.assertFalse(close.isVisible())
        self.assertEqual(self.warnings, [])

    def test_vehicle_restrictions_block_the_current_page_and_preserve_history(self):
        display = self.context_objects[2]
        display.setProperty("carMode", True)
        self.window.setProperty("pageIndex", 1)
        QTest.qWait(50)
        button = self.window.findChild(QQuickItem, "accountButton")
        button.forceActiveFocus(Qt.TabFocusReason)
        display.setProperty("interactionBlocked", True)
        display.carStateChanged.emit()
        QTest.qWait(100)
        dialog = self.window.findChild(QObject, "vehicleRestrictionDialog")
        self.assertTrue(dialog.property("visible"))
        self.assertFalse(button.isEnabled())
        QTest.keyClick(self.window, Qt.Key_Back)
        self.assertEqual(self.window.property("pageIndex"), 1)
        self.assertTrue(dialog.property("visible"))
        display.setProperty("interactionBlocked", False)
        display.carStateChanged.emit()
        QTest.qWait(350)
        self.assertFalse(dialog.property("visible"))
        self.assertTrue(button.isEnabled())
        self.assertTrue(button.hasActiveFocus())
        navigator = next(item for item in self.window.findChildren(QObject)
                         if item.metaObject().className().startswith("RemoteNavigation"))
        navigator.setProperty("editingItem", button)
        display.setProperty("pauseGeneration", 1)
        display.carStateChanged.emit()
        self.assertIsNone(navigator.property("editingItem"))
        self.assertEqual(self.warnings, [])

    def test_back_retraces_pages_and_settings_detail(self):
        self.window.setProperty("pageIndex", 1)
        QTest.qWait(10)
        button = self.window.findChild(QQuickItem, "accountButton")
        button.forceActiveFocus()
        self.window.setProperty("pageIndex", 2)
        settings = self.window.findChild(QQuickItem, "androidSettingsPage")
        settings.setProperty("section", 1)
        self.back()
        self.assertEqual(settings.property("section"), -1)
        self.assertEqual(self.window.property("pageIndex"), 2)
        self.back()
        self.assertEqual(self.window.property("pageIndex"), 1)
        self.assertTrue(button.hasActiveFocus())
        back_button = self.window.findChild(QQuickItem, "androidBackButton")
        back_button.forceActiveFocus()
        QTest.keyClick(self.window, Qt.Key_Return)
        self.assertEqual(self.window.property("pageIndex"), 0)
        self.assertFalse(self.window.property("canGoBack"))
        self.assertEqual(self.warnings, [])

    def test_edge_swipes_and_escape_share_back_history(self):
        self.window.setProperty("pageIndex", 1)
        self.window.setProperty("pageIndex", 2)
        self.swipe((390, 400), (240, 400))
        self.assertEqual(self.window.property("pageIndex"), 1)
        self.swipe((10, 400), (160, 400))
        self.assertEqual(self.window.property("pageIndex"), 0)
        self.window.setProperty("pageIndex", 1)
        QTest.keyClick(self.window, Qt.Key_Escape)
        self.assertEqual(self.window.property("pageIndex"), 0)
        self.window.setProperty("pageIndex", 1)
        QTest.keyClick(self.window, Qt.Key_Back)
        self.assertEqual(self.window.property("pageIndex"), 0)
        self.assertEqual(self.warnings, [])

    def test_touch_navigation_does_not_force_control_focus(self):
        self.context_objects[2].setProperty("keyboardNavigation", False)
        self.window.setProperty("pageIndex", 1)
        QTest.qWait(20)
        button = self.window.findChild(QQuickItem, "accountButton")
        self.assertFalse(button.hasActiveFocus())
        back_button = self.window.findChild(QQuickItem, "androidBackButton")
        back_button.forceActiveFocus()
        QTest.keyClick(self.window, Qt.Key_Down)
        self.assertTrue(button.hasActiveFocus())
        self.assertEqual(self.warnings, [])

    def test_short_vertical_and_modal_swipes_do_not_navigate(self):
        self.window.setProperty("pageIndex", 1)
        self.swipe((390, 550), (390, 250))
        scroll = self.window.findChild(QQuickItem, "accountScroll")
        # Wayland can deliver the first Flickable update after touch release.
        deadline = QDeadlineTimer(1000)
        while scroll.property("contentY") <= 0 and not deadline.hasExpired():
            QTest.qWait(10)
        self.assertGreater(scroll.property("contentY"), 0)
        self.assertEqual(self.window.property("pageIndex"), 1)
        self.window.setProperty("pageIndex", 2)
        for start, end in [((390, 400), (350, 400)), ((390, 400), (250, 650)),
                           ((200, 400), (50, 400))]:
            self.swipe(start, end)
            self.assertEqual(self.window.property("pageIndex"), 2)
        dialog = self.window.findChild(QObject, "updateDialog")
        QMetaObject.invokeMethod(dialog, "open")
        QTest.qWait(100)
        self.swipe((390, 400), (240, 400))
        self.assertEqual(self.window.property("pageIndex"), 2)
        self.assertEqual(self.warnings, [])
