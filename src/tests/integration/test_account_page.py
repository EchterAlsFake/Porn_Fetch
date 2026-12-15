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
from unittest.mock import AsyncMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("PORN_FETCH_TEST_ENV", "1")

from PySide6.QtCore import Property, QObject, QSettings, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtQml import QQmlEngine, QQmlExpression

_app = QGuiApplication.instance() or QGuiApplication([])

from src.backend.account_diagnostics import COLLECTIONS, PROVIDERS, AccountWindow, make_account_backend
from src.backend.application import Backend
from src.backend.download_manager import DownloadListModel
from src.shared.account_capabilities import ACCOUNT_PROVIDERS
from src.shared.errors import LoginError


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


class AccountPageControlTests(unittest.TestCase):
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
                        self.assertEqual(bool(window.controls("objectName", "accountNotice")), not dismissed)
                        if layout == "mobile":
                            window.activate(window.control("objectName", "accountNoticeEmail"))
                            self.assertEqual(mail.address, "mailto:support@echteralsfake.me")
                            self.assertFalse(settings.account_notice_seen)
                            window.activate(window.control("objectName", "accountNoticeDismiss"))
                            self.assertFalse(window.controls("objectName", "accountNotice"))
                            self.assertTrue(window.control("objectName", "accountSearch").isVisible())
                    finally:
                        window.close()

    def test_prepared_account_rows_render_error_role_and_resume_action_in_both_layouts(self):
        from src.backend.account_diagnostics import visual_items
        from src.tests.integration.test_download_queue import video

        with tempfile.TemporaryDirectory() as directory:
            for layout in ("desktop", "mobile"):
                backend = make_account_backend()
                window = AccountWindow(backend, layout)
                try:
                    empty = window.verify_rows(limit=1, allow_empty=True)
                    self.assertEqual(empty["status"], "EMPTY")
                    self.assertTrue(empty["empty_state_verified"])
                    self.assertEqual(empty["rendered_delegates_verified"], 0)
                    item = video("account-row")
                    item.source_video = object()
                    item.thumbnail_url = "https://images.example/thumbnail.jpg"
                    item.output_path = Path(directory) / "unused.mp4"
                    item.origin_iterator_name = "Account history"
                    item.is_from_account = True
                    backend._downloads_model.add_video(item, "720")
                    _app.processEvents()
                    evidence = window.verify_rows(limit=1)
                    self.assertEqual(evidence["roles_verified"], 10)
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
                self.assertEqual([p["name"] for p in bridge.accountProviders], list(PROVIDERS))
                for provider in PROVIDERS:
                    with self.subTest(layout=layout, provider=provider):
                        key = provider.lower()
                        window.provider(provider)
                        self.assertFalse(window.controls("objectName", "accountIdentity"))
                        self.assertFalse(window.controls("objectName", "accountLoad-history"))
                        window.verify_action_inventory(provider)
                        cookie_header = ACCOUNT_PROVIDERS[key].login == "cookie_header"
                        if cookie_header and layout == "desktop":
                            self.assertTrue(window.controls("text", "Reuse sign-in"))
                            window.method(False)
                        identity = "account@example.test"
                        secret = window.control("objectName", "accountSecret")
                        expression = QQmlExpression(QQmlEngine.contextForObject(secret), secret, "Number(echoMode)")
                        self.assertEqual(expression.evaluate()[0], 2)
                        self.assertFalse(window.control("objectName", "accountSubmit").isEnabled())
                        if not cookie_header:
                            window.field("accountIdentity", "fixture")
                        window.field("accountSecret", "fixture")
                        if provider == "XHamster":
                            self.assertTrue(window.controls("objectName", "xhamsterEmailWarning"))
                            self.assertFalse(window.control("objectName", "accountSubmit").isEnabled())
                        if cookie_header:
                            self.assertFalse(window.controls("objectName", "accountIdentity"))
                            identity = ""
                        else:
                            window.field("accountIdentity", identity)
                        window.click("Sign in")
                        self.assertEqual(bridge.logins[-1], (key, identity, "fixture", False))
                        if layout == "desktop":
                            window.method(True)
                            self.assertFalse(window.controls("objectName", "accountSecret"))
                            self.assertFalse(window.controls("objectName", "accountIdentity"))
                            window.click("Reuse sign-in")
                            self.assertEqual(bridge.logins[-1], (key, "", "", True))
                        window.click("Cancel")
                        bridge.set_state(provider=provider, logged=True)
                        for collection in COLLECTIONS[provider]:
                            url = "https://xhamster.com/my/playlists/fixture" if collection == "playlist" else ""
                            if url:
                                window.field("accountPlaylist", " " + url + " ")
                            window.activate(window.collection_button(provider, collection))
                            self.assertEqual(bridge.fetches[-1], (key, collection, url))
                        for unsupported in {"watch_later", "history", "feed", "favorites", "liked", "playlist"} - set(COLLECTIONS[provider]):
                            self.assertFalse(window.controls("objectName", "accountLoad-" + unsupported))
                self.assertEqual(window.warnings, [])
            finally:
                window.close()


class AccountPaginationTests(unittest.TestCase):
    def test_only_missing_later_pages_are_skipped(self):
        from base_api import ErrorAction, ScrapeErrorContext
        from base_api.modules.errors import HTTPStatusError
        from base_api.modules.type_hints import ScrapeStage

        from src.backend.login_manager import _account_page_error, _account_video_iterator_config

        for index, status, expected in ((1, 404, ErrorAction.SKIP), (0, 404, ErrorAction.YIELD),
                                        (1, 403, ErrorAction.YIELD), (1, 500, ErrorAction.YIELD)):
            error = HTTPStatusError("HTTP failure", status_code=status, url="https://example.test/account")
            context = ScrapeErrorContext(ScrapeStage.PAGE, "https://example.test/account", error, 1, 1, index, None)
            self.assertEqual(_account_page_error(context), expected)
        config = _account_video_iterator_config(post=True)
        self.assertEqual(config._page_request_method, "POST")
        self.assertEqual(config.item_error_mode.value, "yield")


class AccountAccessControlTests(unittest.IsolatedAsyncioTestCase):
    async def test_nested_cdn_request_checks_denial_and_preserves_routing_on_exit(self):
        from types import SimpleNamespace

        from base_api import BaseCore

        from src.backend.account_diagnostics import AccountAccessGuard, AccountAccessStopped

        denied = SimpleNamespace(status_code=403, headers={}, text="")
        cdn = SimpleNamespace(request=AsyncMock(return_value=denied))

        async def redirect(method, url, **kwargs):
            return await cdn.request(method, "https://cdn.example.test/media", **kwargs)

        origin = SimpleNamespace(request=redirect)
        with patch.object(BaseCore, "initialize_session", lambda _core: None), AccountAccessGuard() as guard:
            for session in (origin, cdn):
                core = BaseCore.__new__(BaseCore)
                setattr(core, "session", session)
                core.initialize_session()
            routed = AsyncMock(wraps=origin.request)
            origin.request = routed
            with self.assertRaises(AccountAccessStopped):
                await asyncio.wait_for(origin.request("GET", "https://example.test/video"), 2)
            assert guard.blocked is not None
            self.assertEqual(guard.blocked["host"], "cdn.example.test")
        self.assertIs(origin.request, routed)
        self.assertIs(await origin.request("GET", "https://example.test/video"), denied)

    def test_access_controls_stop_before_retry_or_challenge_handling(self):
        from src.backend.account_diagnostics import AccountAccessGuard, AccountAccessStopped, access_control_kind

        self.assertEqual(access_control_kind(429), "rate-limit")
        self.assertEqual(access_control_kind(403), "access-denied")
        self.assertEqual(access_control_kind(451), "regional-access-control")
        self.assertEqual(access_control_kind(200, '<body onload="go()">'), "javascript-challenge")
        self.assertEqual(access_control_kind(200, '<title>CAPTCHA verification</title>'), "interactive-challenge")
        self.assertIsNone(access_control_kind(200, '"recaptchaKey":"page configuration"'))
        self.assertIsNone(access_control_kind(403, expected_private_denial=True))
        self.assertEqual(access_control_kind(429, expected_private_denial=True), "rate-limit")
        guard = AccountAccessGuard()
        guard.blocked = {"kind": "rate-limit", "http_status": 429}
        with self.assertRaises(AccountAccessStopped):
            guard.raise_if_blocked()

    async def test_session_guard_makes_no_further_request_after_rate_limit(self):
        from types import SimpleNamespace

        from base_api import BaseCore
        from curl_cffi.requests import Response
        from curl_cffi.requests.headers import Headers

        from src.backend.account_diagnostics import AccountAccessGuard, AccountAccessStopped

        # Protocol-level failure fixture, never a fabricated account/video result.
        response = Response()
        response.status_code = 429
        response.headers = Headers({"content-type": "text/html"})
        response.content = b"Too many requests"
        transport = AsyncMock(return_value=response)
        session = SimpleNamespace(request=transport)
        core = BaseCore.__new__(BaseCore)
        setattr(core, "session", session)
        with patch.object(BaseCore, "initialize_session", lambda _core: None):
            with AccountAccessGuard(max_rate_retries=0) as guard:
                core.initialize_session()
                for _ in range(2):
                    with self.assertRaises(AccountAccessStopped):
                        await session.request("GET", "https://example.test/account")
                self.assertEqual(transport.await_count, 1)
                assert guard.blocked is not None
                self.assertEqual(guard.blocked["http_status"], 429)
            self.assertIs(session.request, transport)

    async def test_429_beyond_workflow_timeout_stops_without_sleep_or_early_retry(self):
        from types import SimpleNamespace

        from base_api import BaseCore
        from curl_cffi.requests import Response
        from curl_cffi.requests.headers import Headers

        from src.backend.account_diagnostics import AccountAccessGuard, AccountAccessStopped

        response = Response()
        response.status_code = 429
        response.headers = Headers({"content-type": "text/plain", "Retry-After": "56015"})
        response.content = b"Too many requests"
        transport = AsyncMock(return_value=response)
        guard = AccountAccessGuard(max_rate_wait=335)
        sleep = AsyncMock()
        guard._sleep = sleep
        with patch.object(BaseCore, "initialize_session", lambda _core: None), guard:
            for _ in range(2):
                core = BaseCore.__new__(BaseCore)
                session = SimpleNamespace(request=transport)
                setattr(core, "session", session)
                core.initialize_session()
                with self.assertRaises(AccountAccessStopped):
                    await session.request("GET", "https://example.test/metadata")
        sleep.assert_not_awaited()
        transport.assert_awaited_once()
        self.assertEqual(guard.rate_limit_events[0]["retry_after_seconds"], 56015)
        self.assertFalse(guard.rate_limit_events[0]["retry"])

    async def test_429_recovery_honors_retry_after_and_paces_other_cores(self):
        from types import SimpleNamespace

        from base_api import BaseCore
        from curl_cffi.requests import Response
        from curl_cffi.requests.headers import Headers

        from src.backend.account_diagnostics import AccountAccessGuard

        responses = []
        for status in (429, 200, 200):
            response = Response()
            response.status_code = status
            response.headers = Headers({"content-type": "text/plain", "Retry-After": "60"})
            response.content = b"Protocol fixture"
            responses.append(response)
        clock, starts, waits = [0.0], [], []
        async def request(*args, **kwargs):
            starts.append(clock[0])
            return responses.pop(0)
        async def sleep(delay):
            waits.append(delay)
            clock[0] += delay
        first, second = BaseCore.__new__(BaseCore), BaseCore.__new__(BaseCore)
        first_session, second_session = SimpleNamespace(request=request), SimpleNamespace(request=request)
        setattr(first, "session", first_session)
        setattr(second, "session", second_session)
        guard = AccountAccessGuard(max_rate_wait=60)
        guard._clock, guard._sleep = lambda: clock[0], sleep
        with patch.object(BaseCore, "initialize_session", lambda _core: None), guard:
            first.initialize_session()
            second.initialize_session()
            await first_session.request("POST", "https://www.xvideos.com/videos-i-like/0")
            await second_session.request("GET", "https://example.test/metadata")
        self.assertEqual(starts, [0, 60, 65])
        self.assertEqual(waits, [60, 5])
        self.assertEqual(guard.request_delay, 5)
        self.assertIsNone(guard.blocked)

    async def test_repeated_429_has_a_30_second_floor_and_bounded_retries(self):
        from types import SimpleNamespace

        from base_api import BaseCore
        from curl_cffi.requests import Response
        from curl_cffi.requests.headers import Headers

        from src.backend.account_diagnostics import AccountAccessGuard, AccountAccessStopped

        response = Response()
        response.status_code = 429
        response.headers = Headers({"Retry-After": "1"})
        response.content = b"Limited"
        transport = AsyncMock(return_value=response)
        clock, waits = [0.0], []
        async def sleep(delay):
            waits.append(delay)
            clock[0] += delay
        core = BaseCore.__new__(BaseCore)
        session = SimpleNamespace(request=transport)
        setattr(core, "session", session)
        guard = AccountAccessGuard(max_rate_retries=1)
        guard._clock, guard._sleep = lambda: clock[0], sleep
        with patch.object(BaseCore, "initialize_session", lambda _core: None), guard:
            core.initialize_session()
            with self.assertRaises(AccountAccessStopped):
                await session.request("GET", "https://example.test/metadata")
        self.assertEqual(waits, [30])
        self.assertEqual(transport.await_count, 2)
        self.assertEqual([event["retry"] for event in guard.rate_limit_events], [True, False])

    async def test_password_submissions_are_not_replayed_after_429(self):
        from src.backend.account_diagnostics import AccountAccessGuard

        self.assertFalse(AccountAccessGuard.may_retry("POST", "https://example.test/account"))
        self.assertFalse(AccountAccessGuard.may_retry("POST", "https://example.test/front/authenticate"))

    async def test_intentional_wait_extends_the_network_timeout_budget(self):
        from src.backend.account_diagnostics import extend_timeout_for_wait

        async with asyncio.timeout(.01) as timeout:
            deadline = timeout.when()
            assert deadline is not None
            extend_timeout_for_wait(timeout, 30)
            await asyncio.sleep(.02)
            self.assertEqual(timeout.when(), deadline + 30)
            self.assertFalse(timeout.expired())

    async def test_captcha_on_a_429_stops_without_rate_limit_retries(self):
        from types import SimpleNamespace

        from base_api import BaseCore
        from curl_cffi.requests import Response
        from curl_cffi.requests.headers import Headers

        from src.backend.account_diagnostics import AccountAccessGuard, AccountAccessStopped

        response = Response()
        response.status_code = 429
        response.headers = Headers({"content-type": "text/html"})
        response.content = b"<title>CAPTCHA verification</title>"
        transport = AsyncMock(return_value=response)
        session = SimpleNamespace(request=transport)
        core = BaseCore.__new__(BaseCore)
        setattr(core, "session", session)
        with patch.object(BaseCore, "initialize_session", lambda _core: None), AccountAccessGuard() as guard:
            core.initialize_session()
            with self.assertRaises(AccountAccessStopped):
                await session.request("GET", "https://example.test/account")
            self.assertEqual(transport.await_count, 1)
            self.assertEqual(guard.rate_limit_events, [])


class AccountBackendRecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from src.backend import clients

        # Close provider sessions while their owning event loop is still alive.
        self.addAsyncCleanup(clients.close_all_clients)
        self.backend = make_account_backend()
        old_disabled = self.backend.logger.disabled
        self.backend.logger.disabled = True
        self.addCleanup(setattr, self.backend.logger, "disabled", old_disabled)
        self.messages = []
        self.backend.showMessage.connect(self.messages.append)
        self.backend.notifications.announced.connect(lambda message, urgent: self.messages.append(message))

    async def test_xhamster_username_is_rejected_before_provider_login(self):
        from src.backend.login_manager import LoginXhamster

        with (patch("src.backend.login_manager.clients.xh_client.login", AsyncMock(return_value=object())) as login,
              patch("src.backend.login_manager.clients.xh_client.account", None)):
            with self.assertRaisesRegex(LoginError, "email address"):
                await LoginXhamster.login(username="profile-name", password="secret")
            login.assert_not_awaited()
            self.assertTrue(await LoginXhamster.login(username="account@example.test", password="secret"))
            login.assert_awaited_once_with(username="account@example.test", password="secret")

    async def finish(self, task):
        await asyncio.gather(task, return_exceptions=True)
        await asyncio.sleep(0)

    async def test_successful_login_opens_collection_actions_in_the_current_panel(self):
        from types import SimpleNamespace

        from PySide6.QtCore import QSettings

        from src.backend import clients

        for layout in ("desktop", "mobile"):
            with self.subTest(layout=layout), tempfile.TemporaryDirectory() as directory:
                backend = make_account_backend()
                settings = QSettings(str(Path(directory) / "account.ini"), QSettings.IniFormat)
                client = SimpleNamespace(core=SimpleNamespace(close=AsyncMock()))
                with (patch("src.backend.application.app_settings._settings", settings),
                      patch.object(clients, "new_account_client", return_value=client),
                      patch.object(clients, "replace_account_client", return_value=client),
                      patch("src.backend.login_manager.LoginXVideos.login", AsyncMock(side_effect=[False, True]))):
                    window = AccountWindow(backend, layout)
                    try:
                        window.provider("XVideos")
                        window.setup()
                        for success in (False, True):
                            if layout == "desktop":
                                window.method(True)
                                window.click("Reuse sign-in")
                            else:
                                window.field("accountIdentity", "fixture")
                                window.field("accountSecret", "fixture")
                                window.click("Sign in")
                            await window.finish(backend._login_task)
                            self.assertEqual(window.page.property("selectedProvider"), "XVideos")
                            self.assertEqual(bool(window.controls("objectName", "accountSubmit")), not success)
                            self.assertEqual(bool(window.controls("objectName", "accountLoad-watch_later")), success)
                        self.assertTrue(window.collection_button("XVideos", "watch_later").isEnabled())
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
              patch("src.backend.login_manager.LoginXVideos.login", AsyncMock(side_effect=[False, True]))):
            window = AccountWindow(backend, "mobile")
            try:
                self.assertEqual(window.page.property("selectedProvider"), "XVideos")
                window.field("vaultSecret", "12345678")
                window.activate(window.control("objectName", "accountUseCredentials"))
                window.click("Cancel")
                self.assertEqual(window.control("objectName", "vaultSecret").property("text"), "")
                window.activate(window.control("objectName", "accountUseCredentials"))
                for expected in ("locked", "connected"):
                    window.field("accountIdentity", "fixture")
                    window.field("accountSecret", "fixture")
                    window.click("Sign in")
                    await window.finish(backend._login_task)
                    self.assertEqual(backend.accountStates["xvideos"]["phase"], expected)
                window.click("End temporary session")
                self.assertEqual(backend.accountStates["xvideos"]["phase"], "locked")
                self.assertEqual(backend.accountStates["xvideos"]["savedMethod"], "pin")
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
                    window.click("Save sign-in")
                    window.field("vaultSecret", phrase)
                    self.assertFalse(window.control("objectName", "accountVaultSubmit").isEnabled())
                    window.field("vaultConfirm", phrase)
                    window.click("Save session")
                    await window.finish(self.backend._login_task)
                    self.assertEqual(self.backend.accountStates["pornhub"]["savedMethod"], "passphrase")
                    window.click("Lock account")
                    self.assertTrue(window.controls("text", "Unlock account"))
                    self.assertFalse(window.controls("objectName", "accountLoad-history"))
                finally:
                    window.close()
                self.assertFalse(list(live.core.session.cookies.jar))
                with patch("src.backend.application.SessionVault", return_value=vault):
                    cold = make_account_backend()
                self.assertEqual(cold.accountStates["pornhub"]["phase"], "locked")
                cold.fetch_account_videos("pornhub", "history")
                self.assertIsNone(cold._account_fetch_task)
                cold.unlock_account_session("pornhub", "a different test phrase")
                await self.finish(cold._login_task)
                self.assertEqual(cold.accountStates["pornhub"]["error"], "vault_unlock")
                verify.assert_not_awaited()
                cold.unlock_account_session("pornhub", phrase)
                await self.finish(cold._login_task)
                self.assertEqual(cold.accountStates["pornhub"]["phase"], "connected")
                self.assertEqual(cold.accountStates["pornhub"]["identity"], "fixture")
                verify.assert_awaited_once()
                cold.disconnect_account("pornhub")
                self.assertFalse(vault.path("pornhub").exists())
                self.assertEqual(cold.accountStates["pornhub"]["phase"], "disconnected")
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
                finally:
                    finish.set()
                await self.finish(task)
            protector.forget.assert_called_once_with("pornhub", {})
            self.assertFalse(vault.path("pornhub").exists())
            self.assertEqual(self.backend.accountStates["pornhub"]["phase"], "connected")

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
            self.assertEqual(self.backend.accountStates["pornhub"]["phase"], "disconnected")
            self.assertFalse(self.backend.accountStates["pornhub"]["savedMethod"])
            await asyncio.gather(*self.backend._background_tasks)

    async def test_selected_id_persists_without_storing_authentication(self):
        from PySide6.QtCore import QSettings

        from src.backend.config import app_settings
        with tempfile.TemporaryDirectory() as directory:
            settings = QSettings(str(Path(directory) / "settings.ini"), QSettings.IniFormat)
            with patch.object(app_settings, "_settings", settings):
                self.backend.select_account_provider("xvideos")
                self.backend.select_account_provider("missing")
                self.assertEqual(make_account_backend().lastAccountProvider, "xvideos")
                self.assertEqual(settings.allKeys(), ["Accounts/selectedProvider"])
                self.assertEqual(self.backend.accountStates["xvideos"]["phase"], "disconnected")

    async def test_account_page_denials_have_source_specific_outcomes(self):
        from types import SimpleNamespace

        from base_api.modules.errors import HTTPStatusError

        from src.backend.application import stop_flag
        stop_flag.clear()
        for code, expected in [(403, "denied"), (429, "limited"), (401, "expired")]:
            async def pages():
                error = HTTPStatusError("fixture", status_code=code, url="https://example.test/list")
                yield SimpleNamespace(stage="page", error=error)
            self.backend._account_states["pornhub"] = {"configured": True, "phase": "connected"}
            with patch("src.backend.application.get_account_video_iterator", return_value=(pages(), "Fixture")):
                self.backend.fetch_account_videos("pornhub", "history")
                await self.finish(self.backend._account_fetch_task)
            self.assertEqual(self.backend.accountSources["pornhub"]["history"]["phase"], expected)
            self.assertEqual(self.backend.accountStates["pornhub"]["phase"], "expired" if code == 401 else "connected")
            self.assertTrue(self.backend.accountStates["pornhub"]["configured"])
            self.assertEqual(self.backend.downloads.rowCount(), 0)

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
                with (patch("src.backend.application.get_account_video_iterator", return_value=(listing(values), "Fixture favorites")),
                      patch.object(type(app_settings), "output_path", directory),
                      patch.object(type(app_settings), "processing_delay", 0)):
                    self.backend.fetch_account_videos("pornhub", "favorites")
                    await self.finish(self.backend._account_fetch_task)
                self.assertEqual(self.backend.accountSources["pornhub"]["favorites"], {"phase": "complete", "count": len(values)})
            self.assertEqual(self.backend.downloads.rowCount(), 1)
            index = self.backend.downloads.index(0, 0)
            self.assertEqual(self.backend.downloads.data(index, self.backend.downloads.StatusRole), "pending")
            self.assertEqual(list(Path(directory).iterdir()), [])

    async def test_credentials_are_not_verified_and_login_attempts_are_provider_scoped(self):
        from src.backend import clients
        first, second = asyncio.Event(), asyncio.Event()
        async def hold(**options):
            first.set()
            await second.wait()
            return False
        with (patch.dict(clients.ph_client.credentials, {"email": "fixture"}),
              patch("src.backend.login_manager.LoginPornhub.login", side_effect=hold) as ph,
              patch("src.backend.login_manager.LoginXVideos.login", AsyncMock(return_value=False)) as xv):
            self.assertEqual(self.backend.accountStates["pornhub"]["phase"], "pending")
            self.backend.login_account("pornhub", "fixture", "value")
            task = self.backend._login_task
            await first.wait()
            self.backend.login_account("pornhub", "ignored", "ignored")
            self.backend.login_account("xvideos", " a ", " b ")
            await self.finish(self.backend._login_task)
            self.assertEqual(xv.await_args.kwargs["custom_cookies"], {"session_token": "a", "session_token_auth": "b"})
            self.assertEqual(self.backend.accountStates["pornhub"]["phase"], "authenticating")
            self.assertEqual(self.backend.accountStates["xvideos"]["error"], "rejected")
            ph.assert_awaited_once()
            self.backend.cancel_account_operation("pornhub")
            await self.finish(task)
            self.assertEqual(self.backend.accountStates["pornhub"]["phase"], "pending")
            self.assertFalse(self.backend.loginInProgress)

    async def test_failed_replacement_preserves_working_session_and_redacts_error(self):
        from src.backend import clients
        original = clients.xv_client
        with (patch.object(original, "account", object()),
              patch("src.backend.login_manager.LoginXVideos.login", AsyncMock(side_effect=RuntimeError("private")))):
            self.assertEqual(self.backend.accountStates["xvideos"]["phase"], "pending")
            with patch("src.backend.application.verify_account_session", AsyncMock(return_value="")):
                self.backend.verify_account("xvideos")
                await self.finish(self.backend._login_task)
            self.backend.login_account("xvideos", "a", "b")
            await self.finish(self.backend._login_task)
            state = self.backend.accountStates["xvideos"]
            self.assertIs(clients.xv_client, original)
            self.assertEqual((state["phase"], state["error"]), ("connected", "unknown"))
            self.assertNotIn("private", str(state))

    async def test_verification_distinguishes_network_error_and_confirmed_expiry(self):
        from src.shared.provider_accounts import SessionExpired
        self.backend._account_states["xvideos"] = {"configured": True, "phase": "pending"}
        for error, phase in [(OSError(), "unknown"), (SessionExpired("signed out"), "expired")]:
            with patch("src.backend.application.verify_account_session", AsyncMock(side_effect=error)):
                self.backend.verify_account("xvideos")
                self.assertEqual(self.backend.accountStates["xvideos"]["phase"], "checking")
                await self.finish(self.backend._login_task)
                self.assertEqual(self.backend.accountStates["xvideos"]["phase"], phase)
                self.assertTrue(self.backend.accountStates["xvideos"]["configured"])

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
                method = ("src.backend.application.verify_account_session" if verifying
                          else "src.backend.login_manager.LoginXVideos.login")
                with patch(method, side_effect=stubborn):
                    if verifying:
                        self.backend.verify_account("xvideos")
                    else:
                        self.backend.login_account("xvideos", "a", "b")
                    old = self.backend._login_task
                    await entered.wait()
                    self.backend.disconnect_account("xvideos")
                    self.assertFalse(self.backend.accountStates["xvideos"]["configured"])
                    with patch("src.backend.login_manager.LoginXVideos.login", AsyncMock(return_value=True)):
                        self.backend.login_account("xvideos", "c", "d")
                        await self.finish(self.backend._login_task)
                    current = clients.xv_client
                    late.set()
                    await self.finish(old)
                    self.assertIs(clients.xv_client, current)
                    self.assertEqual(self.backend.accountStates["xvideos"]["identity"], "")
                    self.backend.disconnect_account("xvideos")
                    await asyncio.gather(*self.backend._background_tasks)

    async def test_fetch_scopes_results_errors_and_cancellation_to_source(self):
        from src.backend.application import stop_flag
        from src.tests.integration.test_download_queue import video
        self.addCleanup(stop_flag.clear)
        self.backend._account_states["pornhub"] = {"phase": "connected", "configured": True}
        async def stream():
            if False:
                yield None
        async def prepare(**kwargs):
            self.assertEqual(kwargs["origin_iterator_name"], "Fixture history")
            self.backend.video_added_signal(video("fixture"))
        with (patch("src.backend.application.get_account_video_iterator", return_value=(stream(), "Fixture history")),
              patch.object(self.backend, "process_videos", side_effect=prepare)):
            self.backend.fetch_account_videos("PornHub", "history")
            task = self.backend._account_fetch_task
            self.backend.fetch_account_videos("PornHub", "favorites")
            self.assertIs(task, self.backend._account_fetch_task)
            await self.finish(task)
            self.assertEqual(self.backend.accountSources["pornhub"], {"history": {"phase": "complete", "count": 1}})
            self.assertEqual(self.backend.downloads.rowCount(), 1)
            self.backend.fetch_account_videos("PornHub", "feed")
            self.backend.cancel_fetching()
            await self.finish(self.backend._account_fetch_task)
            self.assertEqual(self.backend.accountSources["pornhub"]["feed"]["phase"], "cancelled")
            self.assertFalse(self.backend.busy)
        with patch("src.backend.application.get_account_video_iterator", side_effect=OSError()):
            self.backend.fetch_account_videos("PornHub", "favorites")
            await self.finish(self.backend._account_fetch_task)
            self.assertEqual(self.backend.accountSources["pornhub"]["favorites"]["phase"], "failed")
            self.assertEqual(self.backend.accountStates["pornhub"]["phase"], "connected")


if __name__ == "__main__":
    unittest.main()
