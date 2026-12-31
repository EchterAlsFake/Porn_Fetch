"""Account workflow checks using the production desktop and mobile QML pages."""
from __future__ import annotations

import asyncio

from PySide6.QtCore import QMetaObject, QObject, Qt, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickItem, QQuickWindow
from PySide6.QtTest import QSignalSpy

from src.backend.qml_lifecycle import destroy_qml_engine
from src.shared.account_capabilities import ACCOUNT_PROVIDERS, account_provider_key
from src.shared.download_options import is_image
from src.shared.media import quality_requires_premium
from src.tests.support.qml_helpers import UI, require, visual_items

PROVIDERS = tuple(provider.name for provider in ACCOUNT_PROVIDERS.values())
COLLECTIONS = {p.name: tuple(source.key for source in p.collections) for p in ACCOUNT_PROVIDERS.values()}


def account_check_inventory(layouts, providers):
    checks = []
    for layout in layouts:
        for provider in providers:
            checks.append(f"{layout}.{provider}.help")
            checks.append(f"{layout}.{provider}.browser-login")
            checks.extend(f"{layout}.{provider}.{collection}" for collection in COLLECTIONS[provider])
            if provider == "XVideos":
                checks.extend((f"{layout}.{provider}.manual-tokens", f"{layout}.{provider}.token-liked"))
        checks.append(f"{layout}.validation-errors")
    return checks


class AccountWindow:
    """Load production account/download pages, including real ListView delegates."""

    def __init__(self, backend, layout):
        from src.backend.config import app_settings
        from src.frontend.UI import resources

        resources.qInitResources()
        self.backend, self.layout = backend, layout
        self.engine = QQmlApplicationEngine()
        self.warnings = []
        self.engine.warnings.connect(lambda errors: self.warnings.extend(errors))
        self.engine.rootContext().setContextProperty("backend", backend)
        self.engine.rootContext().setContextProperty("diagnosticPremium", backend.has_premium_access())
        self.engine.rootContext().setContextProperty("appSettings", app_settings)
        self.engine.rootContext().setContextProperty("androidLayout", layout == "mobile")
        account = ('AccountPage { backendController: backend;' if layout == "desktop" else 'AndroidAccountPage {')
        downloads = "DownloadsPage" if layout == "desktop" else "AndroidDownloadsPage"
        source = '''
import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Layouts
ApplicationWindow {
    visible: true
    width: pages.implicitWidth
    height: androidLayout ? 800 : 1100
    font.pointSize: androidLayout ? Math.max(12, appSettings.font_size) : appSettings.font_size
    palette.buttonText: Theme.ink
    Material.theme: appSettings.dark_mode ? Material.Dark : Material.Light
    Material.accent: Theme.accent
    Material.foreground: Theme.ink
    Material.background: Theme.background
    property QtObject bridge: QtObject { property bool isPremium: diagnosticPremium }
    RowLayout {
        id: pages
        anchors.fill: parent
        ACCOUNT objectName: "accountPage"; Layout.fillWidth: true; Layout.fillHeight: true; Layout.preferredWidth: androidLayout ? 400 : 700 }
        DOWNLOADS { objectName: "downloadsPage"; Layout.fillWidth: true; Layout.fillHeight: true; Layout.preferredWidth: androidLayout ? 400 : 1350 }
    }
}
'''.replace("ACCOUNT", account).replace("DOWNLOADS", downloads)
        self.engine.loadData(source.encode(), QUrl.fromLocalFile(str(UI / "AccountDiagnostic.qml")))
        require(bool(self.engine.rootObjects()), "The real QML account/download pages did not load")
        self.window = self.engine.rootObjects()[0]
        require(isinstance(self.window, QQuickWindow), "Account diagnostic root is not a Quick window")
        self.page = self.window.findChild(QQuickItem, "accountPage")
        self.downloads = self.window.findChild(QQuickItem, "downloadsPage")
        view_name = "downloadList" if layout == "desktop" else "mobileDownloadList"
        self.view = self.downloads.findChild(QQuickItem, view_name)
        self.empty_hint = self.downloads.findChild(QQuickItem, "queueEmptyHint")
        require(self.view is not None and self.empty_hint is not None, "Downloads list or empty state missing")
        QGuiApplication.processEvents()

    def visible_control(self, name):
        item = self.page.findChild(QQuickItem, name)
        if item is not None and item.isVisible():
            return item
        # A provider has both saved and available delegates. The visible one
        # can belong only to the visual tree, even if findChild found its twin.
        return next((item for item in visual_items(self.page)
                     if item.objectName() == name and item.isVisible()), None)

    def control(self, name) -> QQuickItem:
        item = self.visible_control(name)
        if item is None:
            raise AssertionError(f"Missing visible account control: {name}")
        return item

    def activate(self, button):
        require(button.isEnabled(), f"Disabled account control: {button.objectName()}")
        require(QMetaObject.invokeMethod(button, "clicked", Qt.ConnectionType.DirectConnection), "QML click failed")
        QGuiApplication.processEvents()

    def click(self, name):
        self.activate(self.control(name))

    def provider(self, name):
        if self.page.property("narrow") and self.page.property("showDetail"):
            self.click("accountBack")
        self.click("accountProvider-" + account_provider_key(name))
        require(self.page.property("selectedProvider") == name, "Provider selection did not update")

    def setup(self):
        if self.visible_control("accountSubmit"):
            return
        if self.visible_control("accountManage") and not self.visible_control("accountReconnect"):
            self.click("accountManage")
        self.click("accountReconnect" if self.visible_control("accountReconnect") else "accountConnect")

    def method(self, browser):
        selector = self.control("accountMethod")
        selector.setProperty("currentIndex", int(browser))
        QGuiApplication.processEvents()

    def field(self, name, text):
        self.control(name).setProperty("text", text)
        QGuiApplication.processEvents()

    def collection_button(self, collection):
        return self.control("accountLoad-" + collection)

    def verify_action_inventory(self, provider):
        definition = ACCOUNT_PROVIDERS[account_provider_key(provider)]
        require(self.page.property("selectedProvider") == provider, "Incorrect provider selection")
        self.setup()
        require(bool(self.visible_control("accountSubmit")), "Sign-in action missing")
        require(bool(self.visible_control("accountMethod")) == (self.layout == "desktop"),
                "Incorrect browser import capability")
        return len(definition.collections)

    def verify_help(self, provider):
        button = self.control("accountLoginHelp")
        require(provider in button.property("helpText"), "Help text does not describe the selected provider")
        self.activate(button)
        dialog = button.findChild(QObject, "helpDialog")
        require(dialog is not None and dialog.property("visible"), "Sign-in help did not open")
        QMetaObject.invokeMethod(dialog, "close", Qt.ConnectionType.DirectConnection)
        QGuiApplication.processEvents()

    async def finish(self, task):
        require(task is not None, "The QML action did not start a backend task")
        try:
            while not task.done():
                QGuiApplication.processEvents()
                await asyncio.sleep(.01)
            await task
            await asyncio.sleep(0)
            QGuiApplication.processEvents()
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        require(not self.warnings, "The production QML pages emitted binding errors")

    async def _rendered_rows(self, jobs):
        """Wait for ListView to create the requested delegates and index them once per layout pass."""
        self.view.setProperty("contentY", 0)
        QMetaObject.invokeMethod(self.view, "forceLayout")
        content = self.view.property("contentItem")
        row_name = "downloadRow" if self.layout == "desktop" else "downloadCard"
        try:
            async with asyncio.timeout(2):
                while True:
                    QGuiApplication.processEvents()
                    if self.view.property("count") == len(jobs):
                        if not jobs and self.empty_hint.isVisible():
                            return {}
                        if jobs:
                            rows = {item.property("jobId"): item for item in content.childItems()
                                    if item.objectName() == row_name}
                            if rows.keys() >= jobs:
                                return rows
                    await asyncio.sleep(.01)
        except TimeoutError as error:
            raise AssertionError("Downloads ListView did not render the expected rows or empty state") from error

    async def verify_rows(self, *, limit=2, allow_empty=False):
        model = self.backend._downloads_model
        count = model.rowCount()
        require((0 if allow_empty else 1) <= count <= limit, "Expected bounded, nonempty account rows in the GUI model")
        expected_roles = {"jobId", "title", "author", "duration", "availableQualities", "selectedQuality",
                          "progress", "selected", "status", "errorId", "preparation"}
        roles = {role: bytes(name).decode() for role, name in model.roleNames().items()}
        require(set(roles.values()) == expected_roles, "List role contract changed")
        jobs = set(model.job_ids())
        require(len(jobs) == count, "Downloads have duplicate job IDs")
        delegates = await self._rendered_rows(jobs)
        if count == 0:
            require(not self.warnings, "Empty account list emitted QML binding errors")
            return {"status": "EMPTY", "rows": 0, "roles_verified": 0,
                    "rendered_delegates_verified": 0, "empty_state_verified": True}
        for row in range(count):
            index = model.index(row, 0)
            job = model.data(index, model.JobIdRole)
            video = model.get_video(job)
            if video is None or video.source_video is None:
                raise AssertionError("A row lost its native video")
            require(video.title.strip() and video.author.strip(), "A row has missing title/author metadata")
            photo = is_image(video.source_video)
            if photo:
                require(video.library_metadata.media_kind == "image", "A photo lost its media type")
                require(video.output_path.suffix.lower() in {".jpg", ".jpeg"}, "A photo lost its JPEG extension")
            else:
                require(isinstance(video.length, int) and video.length > 0, "A row has no positive normalized duration")
            require(video.url.startswith("https://") and video.thumbnail_url.startswith("https://"), "A row has missing media/thumbnail URLs")
            require(bool(video.video_id) and isinstance(video.tags, list), "A row has missing identity/tags")
            require(video.output_path is not None and not video.output_path.exists(), "Account loading created a media file")
            expected = {
                "jobId": job, "title": f"{row + 1}) {video.title}", "author": video.author,
                "duration": model.tr("Image") if photo else model.tr("%d min") % video.length,
                "availableQualities": [str(q) for q in video.qualities],
                "selectedQuality": str(video.selected_quality or ""), "progress": 0, "selected": False, "status": "pending",
                "errorId": "", "preparation": "",
            }
            if photo and not model.has_premium_access() and all(map(quality_requires_premium, video.qualities)):
                require(video.qualities and not expected["selectedQuality"], "A locked image has a selected quality")
            else:
                require(expected["selectedQuality"] in expected["availableQualities"], "Selected quality is unavailable")
                require(model.has_premium_access() or not quality_requires_premium(expected["selectedQuality"]),
                        "Free account row has a restricted quality")
            delegate = delegates[job]
            for role, name in roles.items():
                require(model.data(index, role) == expected[name], f"Model {name} differs from prepared metadata")
                actual = delegate.property(name)
                if hasattr(actual, "toVariant"):
                    actual = actual.toVariant()
                require(actual == expected[name], f"Rendered {name} differs from prepared metadata")
            self._verify_display(delegate, expected)
            require(bool(video.origin_iterator_name), "Account rows lost their collection identity")
        require(not self.warnings, "Rendered account delegates emitted QML binding errors")
        return {"rows": count, "roles_verified": len(expected_roles), "rendered_delegates_verified": count}

    def _verify_display(self, delegate, expected):
        labels = [item.property("text") for item in visual_items(delegate) if item.isVisible()]
        quality = expected["selectedQuality"]
        if self.layout == "mobile":
            rendered = (expected["title"], expected["author"] + " · " + expected["duration"])
            if quality:
                require(any(isinstance(text, str) and text.endswith(" · " + quality) for text in labels),
                        "Download card does not display the selected quality")
        else:
            rendered = (expected["title"], expected["author"], expected["duration"])
            combo = delegate.findChild(QQuickItem, "downloadQualityCombo")
            require(combo is not None and combo.property("currentText") == quality,
                    "Download quality selector differs from prepared metadata")
        require(all(text in labels for text in rendered),
                "A rendered account row does not display its title, author and duration")

    def clear_rows(self):
        model = self.backend._downloads_model
        for row in reversed(range(model.rowCount())):
            self.backend.remove_video(model.data(model.index(row, 0), model.JobIdRole))
        QGuiApplication.processEvents()
        require(model.rowCount() == 0, "Removing prepared account rows did not clear the list")

    def close(self):
        self.window.close()
        destroy_qml_engine(self.engine)


async def check_account_collection(window, provider, collection, *, playlist_url="", items=2):
    backend = window.backend
    model = backend._downloads_model
    window.clear_rows()
    window.provider(provider)
    if collection == "playlist":
        window.field("accountPlaylist", playlist_url)
    inserted, errors = QSignalSpy(model.rowsInserted), QSignalSpy(backend.showMessage)
    states = QSignalSpy(backend.accountFetchStateChanged)
    window.activate(window.collection_button(collection))
    require(backend.accountFetchInProgress and backend.busy, "Fetch did not expose its loading state")
    task = backend._account_fetch_task
    require(not window.collection_button(collection).property("enabled"), "Collection controls remained enabled while loading")
    # A second request while busy must keep the same task, with no duplicate fetch.
    backend.fetch_account_videos(provider, collection, playlist_url)
    require(backend._account_fetch_task is task, "A duplicate fetch was started while busy")
    await window.finish(task)
    key = account_provider_key(provider)
    job = backend.accountSources[key][collection]
    choose_list = any(entry.key == collection and entry.choose_list for entry in ACCOUNT_PROVIDERS[key].collections)
    if choose_list and job["phase"] != "empty":
        require(job["phase"] == "listed" and job["choices"], "Expected named account lists")
        window.click("accountLoadChoice-" + collection)
        await window.finish(backend._account_fetch_task)
        job = backend.accountSources[key][collection]
    require(not backend.busy and not backend.accountFetchInProgress, "Fetch left the GUI busy")
    require(states.count() >= 2, "Loading notifications did not return to idle")
    empty = choose_list and job["phase"] == "empty" and model.rowCount() == 0
    require(errors.count() == 0 and (empty or job["phase"] == "complete"),
            "The real account pipeline reported an error")
    require(inserted.count() == model.rowCount(), "Inserted rows were not signalled individually")
    return await window.verify_rows(limit=items, allow_empty=True)
