"""Account control wiring and deterministic GUI recovery contracts.

Live data/list checks live in account_gui. This module never submits credentials
or fabricates provider responses: its recording bridge checks QML arguments,
and explicit exceptions exercise backend recovery without real failed logins.
"""
from __future__ import annotations

import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import ANY, AsyncMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("PORN_FETCH_TEST_ENV", "1")
os.environ["QML_DISABLE_DISK_CACHE"] = "1"

from PySide6.QtCore import Property, QObject, QPointF, QSettings, Qt, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtQml import QQmlEngine, QQmlExpression
from PySide6.QtTest import QTest

_app = QGuiApplication.instance() or QGuiApplication([])

from src.backend.application import Backend
from src.backend.download_manager import DownloadListModel
from src.shared.account_capabilities import ACCOUNT_PROVIDERS
from src.tests.support.account_gui import COLLECTIONS, PROVIDERS, AccountWindow, check_account_collection
from src.tests.support.backend import make_account_backend


class RecordingAccountBridge(QObject):
    loginStateChanged = Signal()
    accountStateChanged = Signal()
    accountFetchStateChanged = Signal()
    busyChanged = Signal()

    def __init__(self):
        super().__init__()
        self.model = DownloadListModel(self)
        self.logins, self.fetches = [], []
        self.status = {provider: False for provider in PROVIDERS}
        self.login_busy, self.fetch_busy = False, False

    def has_premium_access(self):
        return self.model.has_premium_access()

    @Property(QObject, constant=True)
    def downloads(self):
        return self.model

    @Property("QVariantList", constant=True)
    def accountProviders(self):
        return Backend.accountProviders.fget(self)

    @Property("QVariantMap", notify=accountStateChanged)
    def accountStates(self):
        return {key.lower(): {"phase": "connected" if logged else "disconnected", "configured": logged}
                for key, logged in self.status.items()}

    @Property(str, constant=True)
    def lastAccountProvider(self):
        return ""

    @Property("QVariantMap", constant=True)
    def accountSources(self):
        return {}

    @Slot(str)
    def select_account_provider(self, key):
        pass

    @Property(bool, notify=loginStateChanged)
    def loginInProgress(self):
        return self.login_busy

    @Property(bool, notify=accountFetchStateChanged)
    def accountFetchInProgress(self):
        return self.fetch_busy

    @Property(bool, notify=busyChanged)
    def busy(self):
        return self.fetch_busy

    @Slot(str, str, str, bool)
    def login_account(self, provider, identity, secret, cookies):
        self.logins.append((provider, identity, secret, cookies))

    @Slot(str, str, str)
    def fetch_account_videos(self, provider, collection, url):
        self.fetches.append((provider, collection, url))

    @Slot(QObject, bool, bool)
    def highlight_title_format(self, document, dark, high_contrast):
        pass

    def set_state(self, *, provider=None, logged=None, login=False, fetch=False):
        if provider is not None:
            self.status = dict(self.status, **{provider: logged})
            self.accountStateChanged.emit()
        self.login_busy, self.fetch_busy = login, fetch
        self.loginStateChanged.emit()
        self.accountFetchStateChanged.emit()
        self.busyChanged.emit()
        _app.processEvents()


class AccountPageControlTests(unittest.IsolatedAsyncioTestCase):
    @staticmethod
    def prepared_row(directory, job):
        from src.tests.integration.test_download_queue import video

        item = video(job)
        item.source_video = object()
        item.thumbnail_url = "https://images.example/thumbnail.jpg"
        item.output_path = Path(directory) / f"{job}.mp4"
        item.origin_iterator_name = "Account history"
        item.is_from_account = True
        return item

    async def test_prepared_quality_matches_entitlement_video_model_and_delegate(self):
        from src.shared.library_metadata import LibraryMetadata

        for layout in ("desktop", "mobile"):
            for premium, expected in ((False, "720"), (True, "1080")):
                with self.subTest(layout=layout, premium=premium), tempfile.TemporaryDirectory() as directory:
                    backend = make_account_backend(directory, premium=premium)
                    window = AccountWindow(backend, layout)
                    try:
                        self.assertEqual(window.window.property("bridge").property("isPremium"), premium)
                        self.assertEqual(backend.downloads.has_premium_access(), premium)
                        item = self.prepared_row(directory, "video")
                        item.qualities = [480, 720, 1080]
                        backend.downloads.add_video(item, "1080")
                        self.assertEqual(item.selected_quality, expected)

                        photo = self.prepared_row(directory, "photo")
                        photo.source_video = type("Image", (), {"__module__": "porntrex_api.fixture"})()
                        photo.library_metadata = LibraryMetadata("porntrex", "image", "photo", photo.url, photo.title)
                        photo.output_path = Path(directory) / "photo.jpg"
                        photo.qualities = [1080]
                        backend.downloads.add_video(photo, "1080")
                        self.assertEqual(photo.selected_quality, "1080" if premium else None)
                        evidence = await window.verify_rows()
                        self.assertEqual(evidence["rendered_delegates_verified"], 2)

                        # The alternate value is available, but disagrees with the model.
                        item.selected_quality = "480"
                        with self.assertRaisesRegex(AssertionError, "Model selectedQuality"):
                            await window.verify_rows()
                    finally:
                        window.close()

    def test_setup_help_and_reconnect_use_named_controls(self):
        bridge = RecordingAccountBridge()
        window = AccountWindow(bridge, "desktop")
        self.addCleanup(window.close)
        window.provider("XVideos")
        window.control("accountConnect").setProperty("text", "Konto verbinden")
        window.setup()
        window.control("accountLoginHelp").setProperty("text", "Hilfe")
        window.verify_help("XVideos")
        window.click("accountCancelSetup")
        bridge.set_state(provider="XVideos", logged=True)
        window.setup()
        self.assertTrue(window.control("accountSubmit").isVisible())
        self.assertEqual(window.warnings, [])

    def test_leaving_a_form_clears_tokens_and_pasted_lists(self):
        for layout in ("desktop", "mobile"):
            bridge = RecordingAccountBridge()
            window = AccountWindow(bridge, layout)
            try:
                window.provider("XVideos")
                window.setup()
                identity = window.control("accountIdentity")
                secret = window.control("accountSecret")
                for action in (["method", "hide"] if layout == "desktop" else ["back"]):
                    window.field("accountIdentity", "fixture-token")
                    window.field("accountSecret", "   ")
                    self.assertFalse(window.control("accountSubmit").isEnabled())
                    window.field("accountSecret", "fixture-auth")
                    if action == "method":
                        window.method(True)
                        window.method(False)
                    elif action == "back":
                        window.click("accountBack")
                    else:
                        window.page.setVisible(False)
                        window.page.setVisible(True)
                    for field in (identity, secret):
                        self.assertEqual(field.property("text"), "")
                        self.assertFalse(field.property("canUndo"))
                window.provider("XVideos")
                self.assertIsNone(window.visible_control("accountSubmit"))
                bridge.set_state(provider="XNXX", logged=True)
                window.provider("XNXX")
                ids = window.control("accountVideoIds-liked")
                window.field("accountVideoIds-liked", "fixture-list")
                window.page.setVisible(False)
                self.assertEqual(ids.property("text"), "")
                self.assertEqual(bridge.logins, [])
                self.assertEqual(bridge.fetches, [])
                self.assertEqual(window.warnings, [])
            finally:
                window.close()

    def test_keyboard_focus_stays_in_the_form_after_a_resize_and_validation(self):
        for layout in ("desktop", "mobile"):
            window = AccountWindow(RecordingAccountBridge(), layout)
            try:
                window.window.requestActivate()
                window.provider("XHamster")
                window.setup()
                window.control("accountIdentity").forceActiveFocus()
                QTest.keyClick(window.window, Qt.Key_Return)
                field = window.control("accountSecret")
                details = window.control("accountDetails")
                window.window.resize(window.window.width(), 430)
                QTest.qWait(40)
                window.field("accountIdentity", "invalid")
                QTest.qWait(40)
                self.assertTrue(field.hasActiveFocus())
                self.assertGreaterEqual(field.mapToItem(details, QPointF()).y(), 0)
                self.assertLessEqual(field.mapToItem(details, QPointF(0, field.height())).y(), details.height())
                self.assertEqual(window.warnings, [])
            finally:
                window.close()

    def test_account_notice_email_and_dismissal_survive_reopening(self):
        from src.backend.config import SettingsManager

        class MailHandler(QObject):
            @Slot(QUrl)
            def capture(self, url):
                self.address = url.toString()

        mail = MailHandler()
        QDesktopServices.setUrlHandler("mailto", mail, "capture")
        self.addCleanup(QDesktopServices.unsetUrlHandler, "mailto")
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "settings.ini")
            for layout, dismissed in [("desktop", False), ("mobile", False), ("desktop", True)]:
                settings = SettingsManager(QSettings(path, QSettings.IniFormat))
                with patch("src.backend.config.app_settings", settings):
                    window = AccountWindow(RecordingAccountBridge(), layout)
                    try:
                        self.assertEqual(settings.account_notice_seen, dismissed)
                        self.assertEqual(bool(window.visible_control("accountNotice")), not dismissed)
                        if layout == "mobile":
                            window.activate(window.control("accountNoticeEmail"))
                            self.assertEqual(mail.address, "mailto:support@echteralsfake.me")
                            self.assertFalse(settings.account_notice_seen)
                            window.activate(window.control("accountNoticeDismiss"))
                            self.assertFalse(window.visible_control("accountNotice"))
                            self.assertTrue(window.control("accountSearch").isVisible())
                    finally:
                        window.close()

    async def test_prepared_account_rows_render_error_role_and_resume_action_in_both_layouts(self):
        from src.tests.support.qml_helpers import visual_items

        with tempfile.TemporaryDirectory() as directory:
            for layout in ("desktop", "mobile"):
                backend = make_account_backend(directory)
                window = AccountWindow(backend, layout)
                try:
                    empty = await window.verify_rows(limit=1, allow_empty=True)
                    self.assertEqual(empty["status"], "EMPTY")
                    self.assertTrue(empty["empty_state_verified"])
                    self.assertEqual(empty["rendered_delegates_verified"], 0)
                    item = self.prepared_row(directory, "account-row")
                    backend._downloads_model.add_video(item, "720")
                    _app.processEvents()
                    evidence = await window.verify_rows(limit=1)
                    self.assertEqual(evidence["roles_verified"], 11)
                    if layout == "desktop":
                        backend._downloads_model.set_status(item.identifier, "cancelled")
                        _app.processEvents()
                        resume = next(control for control in visual_items(window.downloads)
                                      if control.objectName() == "downloadStartButton")
                        self.assertTrue(resume.isEnabled())
                        self.assertEqual(resume.property("text"), "Resume")
                finally:
                    window.close()

    def test_every_provider_form_and_collection_action_on_both_layouts(self):
        for layout in ("desktop", "mobile"):
            bridge = RecordingAccountBridge()
            window = AccountWindow(bridge, layout)
            try:
                self.assertEqual([p["name"] for p in bridge.property("accountProviders")], list(PROVIDERS))
                for provider in PROVIDERS:
                    with self.subTest(layout=layout, provider=provider):
                        key = provider.lower()
                        window.provider(provider)
                        self.assertFalse(window.visible_control("accountIdentity"))
                        self.assertFalse(window.visible_control("accountLoad-history"))
                        window.verify_action_inventory(provider)
                        cookie_header = ACCOUNT_PROVIDERS[key].login == "cookie_header"
                        if cookie_header and layout == "desktop":
                            self.assertEqual(window.control("accountSubmit").property("text"), "Reuse sign-in")
                            window.method(False)
                        identity = "account@example.test"
                        secret = window.control("accountSecret")
                        expression = QQmlExpression(QQmlEngine.contextForObject(secret), secret, "Number(echoMode)")
                        self.assertEqual(expression.evaluate()[0], 2)
                        self.assertFalse(window.control("accountSubmit").isEnabled())
                        if not cookie_header:
                            window.field("accountIdentity", "fixture")
                        window.field("accountSecret", "fixture")
                        if provider == "XHamster":
                            self.assertTrue(window.visible_control("xhamsterEmailWarning"))
                            self.assertFalse(window.control("accountSubmit").isEnabled())
                        if cookie_header:
                            self.assertFalse(window.visible_control("accountIdentity"))
                            identity = ""
                        else:
                            window.field("accountIdentity", identity)
                        window.click("accountSubmit")
                        self.assertEqual(bridge.logins[-1], (key, identity, "fixture", False))
                        if layout == "desktop":
                            window.method(True)
                            self.assertFalse(window.visible_control("accountSecret"))
                            self.assertFalse(window.visible_control("accountIdentity"))
                            window.click("accountSubmit")
                            self.assertEqual(bridge.logins[-1], (key, "", "", True))
                        window.click("accountCancelSetup")
                        bridge.set_state(provider=provider, logged=True)
                        for collection in COLLECTIONS[provider]:
                            url = "https://xhamster.com/my/playlists/fixture" if collection == "playlist" else ""
                            if url:
                                window.field("accountPlaylist", " " + url + " ")
                            window.activate(window.collection_button(collection))
                            self.assertEqual(bridge.fetches[-1], (key, collection, url))
                        for unsupported in {"watch_later", "history", "feed", "favorites", "liked", "playlist"} - set(COLLECTIONS[provider]):
                            self.assertFalse(window.visible_control("accountLoad-" + unsupported))
                self.assertEqual(window.warnings, [])
            finally:
                window.close()


class AccountPaginationTests(unittest.TestCase):
    def test_only_missing_later_pages_are_skipped(self):
        from base_api import ErrorAction, ScrapeErrorContext
        from base_api.modules.errors import HTTPStatusError
        from base_api.modules.type_hints import ScrapeStage

        from src.shared.provider_accounts import _account_page_error, _account_video_iterator_config

        for index, status, expected in ((1, 404, ErrorAction.SKIP), (0, 404, ErrorAction.YIELD),
                                        (1, 403, ErrorAction.YIELD), (1, 500, ErrorAction.YIELD)):
            error = HTTPStatusError("HTTP failure", status_code=status, url="https://example.test/account")
            context = ScrapeErrorContext(ScrapeStage.PAGE, "https://example.test/account", error, 1, 1, index, None)
            self.assertEqual(_account_page_error(context), expected)
        config = _account_video_iterator_config(post=True)
        self.assertEqual(config._page_request_method, "POST")
        self.assertEqual(config.item_error_mode.value, "yield")


class AccountBackendRecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from src.backend import clients

        # Close provider sessions while their owning event loop is still alive.
        self.addAsyncCleanup(clients.close_all_clients)
        self.backend = make_account_backend(self.enterContext(tempfile.TemporaryDirectory()))
        old_disabled = self.backend.logger.disabled
        self.backend.logger.disabled = True
        self.addCleanup(setattr, self.backend.logger, "disabled", old_disabled)
        self.messages = []
        self.backend.showMessage.connect(self.messages.append)
        self.backend.notifications.announced.connect(lambda message, urgent: self.messages.append(message))

    def test_account_status_and_collection_checks_do_not_open_sessions(self):
        from types import SimpleNamespace

        from src.backend import clients
        from src.backend.login_manager import get_account_video_iterator, provider_is_logged_in
        from src.shared.errors import LoginError

        for client in (None, SimpleNamespace(logged=True, account=None)):
            with (patch.object(clients, "existing_account_client", return_value=client),
                  patch.object(clients, "account_client") as create):
                self.assertFalse(provider_is_logged_in("PornHub"))
                with self.assertRaises(LoginError):
                    get_account_video_iterator("PornHub", "history")
                create.assert_not_called()

    def test_vault_checks_unicode_length_and_clears_enrollment_when_hidden(self):
        from types import SimpleNamespace

        self.backend._vault = SimpleNamespace(methods=["passphrase"])
        self.backend._account_states["pornhub"] = {"configured": True, "phase": "connected"}
        window = AccountWindow(self.backend, "mobile")
        self.addCleanup(window.close)
        window.provider("PornHub")
        window.click("accountSave")
        secret, confirm = window.control("vaultSecret"), window.control("vaultConfirm")
        submit = window.control("accountVaultSubmit")
        for value, valid in (("🔑" * 8, False), ("٢" * 15, False), ("🔑" * 15, True),
                             ("🔑" * 256, True), ("a" * 257, False)):
            window.field("vaultSecret", value)
            window.field("vaultConfirm", value)
            self.assertEqual(secret.property("text"), value)
            self.assertEqual(submit.isEnabled(), valid)
        window.field("vaultSecret", "long enough for this test")
        self.assertIsNotNone(window.visible_control("vaultMismatch"))
        self.assertFalse(submit.isEnabled())
        window.click("accountBack")
        self.assertEqual(secret.property("text"), "")
        self.assertEqual(confirm.property("text"), "")
        window.provider("PornHub")
        self.assertIsNotNone(window.visible_control("accountSave"))
        self.assertEqual(window.warnings, [])

    def test_saved_account_can_retry_a_failed_connection_check(self):
        backend = self.backend
        backend._saved_methods["pornhub"] = "passphrase"
        backend._account_states["pornhub"] = {"phase": "unknown", "configured": True, "error": "unknown"}
        window = AccountWindow(backend, "desktop")
        self.addCleanup(window.close)
        window.provider("PornHub")
        with patch.object(backend, "_begin_account_operation") as begin:
            window.click("accountConnect")
            self.assertEqual(begin.call_args.args[:2], ("pornhub", "checking"))
        self.assertFalse(window.visible_control("accountSubmit"))
        self.assertEqual(backend.property("accountStates")["pornhub"]["savedMethod"], "passphrase")
        self.assertEqual(window.warnings, [])

    def test_missing_private_list_input_does_not_create_an_account_client(self):
        from src.backend import clients

        for key, source in (("youjizz", "history"), ("xnxx", "liked")):
            self.backend._account_states[key] = {"configured": True, "phase": "connected"}
            with (patch.object(clients, "existing_account_client", return_value=None),
                  patch.object(clients, "account_client") as create):
                self.backend.fetch_account_videos(key, source, "  ")
                create.assert_not_called()
                self.assertEqual(self.backend.property("accountSources")[key][source]["phase"], "input_required")
                self.assertIsNone(self.backend._account_fetch_task)

    async def test_xhamster_username_is_rejected_before_provider_login(self):
        from types import SimpleNamespace

        from src.backend.login_manager import authenticate_account
        from src.shared.provider_accounts import InvalidCredentials

        client = SimpleNamespace(login=AsyncMock(return_value=object()))
        with self.assertRaisesRegex(InvalidCredentials, "email address"):
            await authenticate_account(client, "xhamster", "profile-name", "secret", False)
        client.login.assert_not_awaited()
        self.assertTrue(await authenticate_account(client, "xhamster", " account@example.test ", "secret", False))
        client.login.assert_awaited_once_with(username="account@example.test", password="secret")

    async def finish(self, task):
        await asyncio.gather(task, return_exceptions=True)
        await asyncio.sleep(0)

    async def test_successful_login_opens_collection_actions_in_the_current_panel(self):
        from types import SimpleNamespace

        from PySide6.QtCore import QSettings

        from src.backend import clients

        for layout in ("desktop", "mobile"):
            with self.subTest(layout=layout), tempfile.TemporaryDirectory() as directory:
                backend = make_account_backend(directory)
                settings = QSettings(str(Path(directory) / "account.ini"), QSettings.IniFormat)
                client = SimpleNamespace(core=SimpleNamespace(close=AsyncMock()))
                with (patch("src.backend.application.app_settings._settings", settings),
                      patch.object(clients, "new_account_client", return_value=client),
                      patch.object(clients, "replace_account_client", return_value=client),
                      patch("src.backend.login_manager.login_account", AsyncMock(side_effect=[False, True]))):
                    window = AccountWindow(backend, layout)
                    try:
                        window.provider("XVideos")
                        window.setup()
                        for success in (False, True):
                            if layout == "desktop":
                                window.method(True)
                                window.click("accountSubmit")
                            else:
                                window.field("accountIdentity", "fixture")
                                window.field("accountSecret", "fixture")
                                window.click("accountSubmit")
                            await window.finish(backend._login_task)
                            self.assertEqual(window.page.property("selectedProvider"), "XVideos")
                            self.assertEqual(bool(window.visible_control("accountSubmit")), not success)
                            self.assertEqual(bool(window.visible_control("accountLoad-watch_later")), success)
                        self.assertTrue(window.collection_button("watch_later").isEnabled())
                    finally:
                        window.close()

    async def test_saved_account_opens_first_and_temporary_login_keeps_it_locked(self):
        from types import SimpleNamespace

        from src.backend import clients

        backend = self.backend
        backend._saved_methods["xvideos"] = "pin"
        backend._vault = SimpleNamespace(methods=["pin"])
        client = SimpleNamespace(core=SimpleNamespace(close=AsyncMock(), session=None))
        with (patch.object(clients, "new_account_client", return_value=client),
              patch.object(clients, "replace_account_client", return_value=client),
              patch("src.backend.login_manager.login_account", AsyncMock(side_effect=[False, True]))):
            window = AccountWindow(backend, "mobile")
            try:
                self.assertEqual(window.page.property("selectedProvider"), "XVideos")
                window.field("vaultSecret", "12345678")
                window.activate(window.control("accountUseCredentials"))
                window.click("accountCancelSetup")
                self.assertEqual(window.control("vaultSecret").property("text"), "")
                window.activate(window.control("accountUseCredentials"))
                for expected in ("locked", "connected"):
                    window.field("accountIdentity", "fixture")
                    window.field("accountSecret", "fixture")
                    window.click("accountSubmit")
                    await window.finish(backend._login_task)
                    self.assertEqual(backend.property("accountStates")["xvideos"]["phase"], expected)
                window.click("accountLock")
                self.assertEqual(backend.property("accountStates")["xvideos"]["phase"], "locked")
                self.assertEqual(backend.property("accountStates")["xvideos"]["savedMethod"], "pin")
            finally:
                window.close()

    async def test_biometric_prompt_once_per_visit(self):
        from types import SimpleNamespace

        backend = self.backend
        backend._saved_methods["pornhub"] = "biometric"
        backend._vault = SimpleNamespace(methods=["biometric"])
        with patch.object(backend, "_begin_account_operation") as begin:
            window = AccountWindow(backend, "desktop")
            try:
                backend.accountStateChanged.emit()
                _app.processEvents()
                self.assertEqual(begin.call_count, 1)
                self.assertEqual(begin.call_args.args[:2], ("pornhub", "unlocking"))
                window.page.setVisible(False)
                window.page.setVisible(True)
                _app.processEvents()
                self.assertEqual(begin.call_count, 2)
                backend._account_states["pornhub"] = {"phase": "locked", "configured": True,
                                                       "error": "biometric_missing"}
                backend.accountStateChanged.emit()
                _app.processEvents()
                self.assertIsNone(window.visible_control("accountVaultSubmit"))
                feedback = window.control("vaultFeedback")
                assert feedback is not None
                self.assertIn("Sign in again", feedback.property("text"))
                window.click("accountUseCredentials")
                self.assertIsNotNone(window.visible_control("accountSubmit"))
                self.assertEqual(begin.call_count, 2)
            finally:
                window.close()

    async def test_remember_lock_restart_wrong_unlock_and_forget(self):
        from types import SimpleNamespace

        from curl_cffi.requests import Cookies

        from src.backend import clients
        from src.shared.session_vault import Passphrase, SessionVault

        phrase = "offline phrase for this test"
        with tempfile.TemporaryDirectory() as directory:
            vault = SessionVault(Path(directory), {"passphrase": Passphrase()})
            self.backend._vault = vault
            self.backend._account_states["pornhub"] = {"configured": True, "phase": "connected"}
            def fresh(key):
                return SimpleNamespace(core=SimpleNamespace(session=SimpleNamespace(cookies=Cookies()), close=AsyncMock()),
                                       account=SimpleNamespace(), logged=False, credentials={}, get_user=AsyncMock())
            live = fresh("pornhub")
            live.core.session.cookies.set("session", "private-fixture", domain=".pornhub.com")
            active = {"pornhub": live}
            def replace(key, client):
                old, active[key] = active[key], client
                return old
            with (patch.object(clients, "account_client", side_effect=lambda key: active[key] if key in active else fresh(key)),
                  patch.object(clients, "new_account_client", side_effect=fresh),
                  patch.object(clients, "replace_account_client", side_effect=replace),
                  patch("src.backend.application.provider_is_logged_in", return_value=False),
                  patch("src.backend.account_session_vault.verify_account_session",
                        AsyncMock(return_value="fixture")) as verify):
                window = AccountWindow(self.backend, "desktop")
                try:
                    window.provider("PornHub")
                    window.click("accountSave")
                    window.field("vaultSecret", phrase)
                    self.assertFalse(window.control("accountVaultSubmit").isEnabled())
                    window.field("vaultConfirm", phrase)
                    window.click("accountVaultSubmit")
                    await window.finish(self.backend._login_task)
                    self.assertEqual(self.backend.property("accountStates")["pornhub"]["savedMethod"], "passphrase")
                    window.click("accountLock")
                    self.assertEqual(window.control("accountVaultSubmit").property("text"), "Unlock account")
                    self.assertFalse(window.visible_control("accountLoad-history"))
                finally:
                    window.close()
                self.assertFalse(list(live.core.session.cookies.jar))
                with patch("src.backend.application.SessionVault", return_value=vault):
                    cold = make_account_backend(self.enterContext(tempfile.TemporaryDirectory()))
                self.assertEqual(cold.property("accountStates")["pornhub"]["phase"], "locked")
                cold.fetch_account_videos("pornhub", "history")
                self.assertIsNone(cold._account_fetch_task)
                cold.unlock_account_session("pornhub", "a different test phrase")
                await self.finish(cold._login_task)
                self.assertEqual(cold.property("accountStates")["pornhub"]["error"], "vault_unlock")
                verify.assert_not_awaited()
                cold.unlock_account_session("pornhub", phrase)
                await self.finish(cold._login_task)
                self.assertEqual(cold.property("accountStates")["pornhub"]["phase"], "connected")
                self.assertEqual(cold.property("accountStates")["pornhub"]["identity"], "fixture")
                verify.assert_awaited_once()
                cold.disconnect_account("pornhub")
                self.assertFalse(vault.path("pornhub").exists())
                self.assertEqual(cold.property("accountStates")["pornhub"]["phase"], "disconnected")
                await asyncio.gather(*cold._background_tasks)

    async def test_cancel_native_save_releases_key_without_saving_session(self):
        import json
        import threading
        from unittest.mock import Mock

        from src.shared.session_vault import SessionVault
        entered, finish = threading.Event(), threading.Event()
        header = {"method": "test-key", "provider": "pornhub", "parameters": {}}
        def prepare(*args):
            entered.set()
            if not finish.wait(5):
                raise TimeoutError()
            return json.dumps({"header": header}).encode()
        with tempfile.TemporaryDirectory() as directory:
            protector = Mock()
            vault = SessionVault(Path(directory), {"test-key": protector})
            self.backend._vault = vault
            self.backend._account_states["pornhub"] = {"configured": True, "phase": "connected"}
            with (patch.object(vault, "prepare", side_effect=prepare),
                  patch("src.backend.account_session_vault.snapshot", return_value=[])):
                self.backend.save_account_session("pornhub", "test-key", "")
                task = self.backend._login_task
                try:
                    self.assertTrue(await asyncio.to_thread(entered.wait, 5))
                    self.backend.cancel_account_operation("pornhub")
                    await asyncio.sleep(0)
                    task.cancel()  # Shutdown can repeat cancellation while the native prompt exits.
                finally:
                    finish.set()
                await self.finish(task)
            protector.forget.assert_called_once_with("pornhub", {})
            self.assertFalse(vault.path("pornhub").exists())
            self.assertEqual(self.backend.property("accountStates")["pornhub"]["phase"], "connected")

    async def test_forget_during_unlock_ignores_late_provider_verification(self):
        entered, finish = asyncio.Event(), asyncio.Event()
        async def late(*args):
            entered.set()
            try:
                await finish.wait()
            except asyncio.CancelledError:
                await finish.wait()
            return "obsolete identity"
        self.backend._saved_methods["pornhub"] = "passphrase"
        with (patch.object(self.backend._vault, "open", return_value=[]),
              patch("src.backend.account_session_vault.restore", side_effect=late)):
            self.backend.unlock_account_session("pornhub", "fixture")
            task = self.backend._login_task
            try:
                await asyncio.wait_for(entered.wait(), 5)
                self.backend.disconnect_account("pornhub")
            finally:
                finish.set()
            await self.finish(task)
            self.assertEqual(self.backend.property("accountStates")["pornhub"]["phase"], "disconnected")
            self.assertFalse(self.backend.property("accountStates")["pornhub"]["savedMethod"])
            await asyncio.gather(*self.backend._background_tasks)

    async def test_selected_id_persists_without_storing_authentication(self):
        from PySide6.QtCore import QSettings

        from src.backend.config import app_settings
        with tempfile.TemporaryDirectory() as directory:
            settings = QSettings(str(Path(directory) / "settings.ini"), QSettings.IniFormat)
            with patch.object(app_settings, "_settings", settings):
                self.backend.select_account_provider("xvideos")
                self.backend.select_account_provider("missing")
                self.assertEqual(make_account_backend(directory).lastAccountProvider, "xvideos")
                self.assertEqual(settings.allKeys(), ["Accounts/selectedProvider"])
                self.assertEqual(self.backend.property("accountStates")["xvideos"]["phase"], "disconnected")

    async def test_account_page_denials_have_source_specific_outcomes(self):
        from types import SimpleNamespace

        from base_api.modules.errors import HTTPStatusError

        for code, expected in [(403, "denied"), (429, "limited"), (401, "expired")]:
            async def pages():
                error = HTTPStatusError("fixture", status_code=code, url="https://example.test/list")
                yield SimpleNamespace(stage="page", error=error)
            self.backend._account_states["pornhub"] = {"configured": True, "phase": "connected"}
            with patch("src.backend.account_controller.get_account_video_iterator", return_value=(pages(), "Fixture")):
                self.backend.fetch_account_videos("pornhub", "history")
                await self.finish(self.backend._account_fetch_task)
            self.assertEqual(self.backend.property("accountSources")["pornhub"]["history"]["phase"], expected)
            self.assertEqual(self.backend.property("accountStates")["pornhub"]["phase"], "expired" if code == 401 else "connected")
            self.assertTrue(self.backend.property("accountStates")["pornhub"]["configured"])
            self.assertEqual(self.backend.downloads.rowCount(), 0)

    async def test_empty_named_collection_finishes_the_gui_workflow(self):

        self.backend._account_states["beeg"] = {"configured": True, "phase": "connected"}
        window = AccountWindow(self.backend, "desktop")
        self.addCleanup(window.close)
        with patch("src.backend.account_controller.account_lists", AsyncMock(return_value=[])) as lists:
            evidence = await check_account_collection(window, "Beeg", "collections")
        lists.assert_awaited_once()
        self.assertEqual(evidence["status"], "EMPTY")
        self.assertTrue(evidence["empty_state_verified"])
        self.assertTrue(window.collection_button("collections").isEnabled())

    async def test_account_pagination_stops_before_requesting_an_extra_page(self):
        from types import SimpleNamespace

        from src.backend import clients
        from src.backend.config import app_settings
        from src.backend.video_processor import ProcessVideos
        from src.tests.integration.test_download_queue import video

        requested = []
        closed = asyncio.Event()

        async def history(*, pages=1, iterator_config):
            try:
                for page in range(3 if pages == "all" else pages):
                    requested.append(page)
                    yield str(page)
            finally:
                closed.set()

        account = SimpleNamespace(get_history=history)
        client = SimpleNamespace(account=account, logged=True)
        self.backend._account_states["pornhub"] = {"configured": True, "phase": "connected"}
        with (tempfile.TemporaryDirectory() as directory,
              patch.object(clients, "existing_account_client", return_value=client),
              patch.object(ProcessVideos, "process_single_video", AsyncMock(side_effect=lambda item: (None, video(item)))),
              patch.object(type(app_settings), "output_path", directory),
              patch.object(type(app_settings), "result_limit", 2),
              patch.object(type(app_settings), "processing_delay", 0)):
            self.backend.fetch_account_videos("pornhub", "history")
            await self.finish(self.backend._account_fetch_task)
        self.assertEqual(requested, [0, 1])
        self.assertTrue(closed.is_set())
        self.assertEqual(self.backend.property("accountSources")["pornhub"]["history"], {"phase": "complete", "count": 2})

    async def test_real_preparation_adds_pending_rows_and_reports_empty_lists(self):
        from src.backend.config import app_settings
        from src.backend.video_processor import ProcessVideos
        from src.tests.integration.test_download_queue import video
        async def listing(values):
            for value in values:
                yield value
        self.backend._account_states["pornhub"] = {"configured": True, "phase": "connected"}
        with tempfile.TemporaryDirectory() as directory, patch.object(ProcessVideos, "process_single_video",
                AsyncMock(return_value=(None, video("account-list-entry")))):
            for values in (["fixture"], []):
                with (patch("src.backend.account_controller.get_account_video_iterator", return_value=(listing(values), "Fixture favorites")),
                      patch.object(type(app_settings), "output_path", directory),
                      patch.object(type(app_settings), "processing_delay", 0)):
                    self.backend.fetch_account_videos("pornhub", "favorites")
                    await self.finish(self.backend._account_fetch_task)
                self.assertEqual(self.backend.property("accountSources")["pornhub"]["favorites"], {"phase": "complete", "count": len(values)})
            self.assertEqual(self.backend.downloads.rowCount(), 1)
            index = self.backend.downloads.index(0, 0)
            self.assertEqual(self.backend.downloads.data(index, self.backend.downloads.StatusRole), "pending")
            self.assertEqual(list(Path(directory).iterdir()), [])

    async def test_credentials_are_not_verified_and_login_attempts_are_provider_scoped(self):
        from src.backend import clients
        first, second = asyncio.Event(), asyncio.Event()
        async def hold(*args, **options):
            first.set()
            await second.wait()
            return False
        with (patch.dict(clients.ph_client.credentials, {"email": "fixture"}),
              patch("src.backend.login_manager.login_account", side_effect=hold) as ph):
            self.assertEqual(self.backend.property("accountStates")["pornhub"]["phase"], "pending")
            self.backend.login_account("pornhub", "fixture", "value")
            task = self.backend._login_task
            await first.wait()
            self.backend.login_account("pornhub", "ignored", "ignored")
            with patch("src.backend.login_manager.login_account", AsyncMock(return_value=False)) as xv:
                self.backend.login_account("xvideos", " a ", " b ")
                await self.finish(self.backend._login_task)
            xv.assert_awaited_once_with(ANY, "xvideos", tokens={"session_token": "a", "session_token_auth": "b"})
            self.assertEqual(self.backend.property("accountStates")["pornhub"]["phase"], "authenticating")
            self.assertEqual(self.backend.property("accountStates")["xvideos"]["error"], "rejected")
            ph.assert_awaited_once()
            self.backend.cancel_account_operation("pornhub")
            await self.finish(task)
            self.assertEqual(self.backend.property("accountStates")["pornhub"]["phase"], "pending")
            self.assertFalse(self.backend.loginInProgress)

    async def test_failed_replacement_preserves_working_session_and_redacts_error(self):
        from src.backend import clients
        original = clients.xv_client
        with (patch.object(original, "account", object()),
              patch("src.backend.login_manager.login_account", AsyncMock(side_effect=RuntimeError("private")))):
            self.assertEqual(self.backend.property("accountStates")["xvideos"]["phase"], "pending")
            with patch("src.backend.account_controller.verify_account_session", AsyncMock(return_value="")):
                self.backend.verify_account("xvideos")
                await self.finish(self.backend._login_task)
            self.backend.login_account("xvideos", "a", "b")
            await self.finish(self.backend._login_task)
            state = self.backend.property("accountStates")["xvideos"]
            self.assertIs(clients.xv_client, original)
            self.assertEqual((state["phase"], state["error"]), ("connected", "unknown"))
            self.assertNotIn("private", str(state))

    async def test_verification_distinguishes_network_error_and_confirmed_expiry(self):
        from src.shared.provider_accounts import SessionExpired
        self.backend._account_states["xvideos"] = {"configured": True, "phase": "pending"}
        for error, phase in [(OSError(), "unknown"), (SessionExpired("signed out"), "expired")]:
            with patch("src.backend.account_controller.verify_account_session", AsyncMock(side_effect=error)):
                self.backend.verify_account("xvideos")
                self.assertEqual(self.backend.property("accountStates")["xvideos"]["phase"], "checking")
                await self.finish(self.backend._login_task)
                self.assertEqual(self.backend.property("accountStates")["xvideos"]["phase"], phase)
                self.assertTrue(self.backend.property("accountStates")["xvideos"]["configured"])

    async def test_disconnect_and_new_login_win_over_a_late_result(self):
        from src.backend import clients
        for verifying in (True, False):
            with self.subTest(verifying=verifying):
                entered, late = asyncio.Event(), asyncio.Event()
                async def stubborn(*args, **kwargs):
                    entered.set()
                    try:
                        await late.wait()
                    except asyncio.CancelledError:
                        await late.wait()
                    return "stale" if verifying else True
                self.backend._account_states["xvideos"] = {"configured": True, "phase": "pending"}
                method = ("src.backend.account_controller.verify_account_session" if verifying
                          else "src.backend.login_manager.login_account")
                with patch(method, side_effect=stubborn):
                    if verifying:
                        self.backend.verify_account("xvideos")
                    else:
                        self.backend.login_account("xvideos", "a", "b")
                    old = self.backend._login_task
                    await entered.wait()
                    self.backend.disconnect_account("xvideos")
                    self.assertFalse(self.backend.property("accountStates")["xvideos"]["configured"])
                    with patch("src.backend.login_manager.login_account", AsyncMock(return_value=True)):
                        self.backend.login_account("xvideos", "c", "d")
                        await self.finish(self.backend._login_task)
                    current = clients.xv_client
                    late.set()
                    await self.finish(old)
                    self.assertIs(clients.xv_client, current)
                    self.assertEqual(self.backend.property("accountStates")["xvideos"]["identity"], "")
                    self.backend.disconnect_account("xvideos")
                    await asyncio.gather(*self.backend._background_tasks)

    async def test_fetch_scopes_results_errors_and_cancellation_to_source(self):
        from src.tests.integration.test_download_queue import video
        self.backend._account_states["pornhub"] = {"phase": "connected", "configured": True}
        async def stream():
            if False:
                yield None
        async def prepare(**kwargs):
            self.assertEqual(kwargs["origin_iterator_name"], "Fixture history")
            self.backend.video_added_signal(video("fixture"))
        with (patch("src.backend.account_controller.get_account_video_iterator", return_value=(stream(), "Fixture history")),
              patch.object(self.backend, "process_videos", side_effect=prepare)):
            self.backend.fetch_account_videos("PornHub", "history")
            task = self.backend._account_fetch_task
            self.backend.fetch_account_videos("PornHub", "favorites")
            self.assertIs(task, self.backend._account_fetch_task)
            await self.finish(task)
            self.assertEqual(self.backend.property("accountSources")["pornhub"], {"history": {"phase": "complete", "count": 1}})
            self.assertEqual(self.backend.downloads.rowCount(), 1)
            self.backend.fetch_account_videos("PornHub", "feed")
            self.backend.cancel_fetching()
            await self.finish(self.backend._account_fetch_task)
            self.assertEqual(self.backend.property("accountSources")["pornhub"]["feed"]["phase"], "cancelled")
            self.assertFalse(self.backend.busy)
        with patch("src.backend.account_controller.get_account_video_iterator", side_effect=OSError()):
            self.backend.fetch_account_videos("PornHub", "favorites")
            await self.finish(self.backend._account_fetch_task)
            self.assertEqual(self.backend.property("accountSources")["pornhub"]["favorites"]["phase"], "failed")
            self.assertEqual(self.backend.property("accountStates")["pornhub"]["phase"], "connected")


if __name__ == "__main__":
    unittest.main()
