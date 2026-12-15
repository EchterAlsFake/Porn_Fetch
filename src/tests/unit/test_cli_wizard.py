from __future__ import annotations

import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from rich.console import Console

from src.cli.batch import build_parser, main
from src.cli.downloads import DownloadOutcome
from src.cli.model_store import ModelStore
from src.cli.providers import ContentKind, Route
from src.cli.settings import SettingsStore
from src.cli.wizard import (
    DownloadSpeedColumn,
    SmartUnitsColumn,
    WizardContext,
    handle_account_auth,
    handle_batch_management,
    handle_download_single,
    handle_license_management,
    handle_scrape_profile,
    handle_settings,
    print_banner,
    run_wizard,
)
from src.shared import tor_transport
from src.shared.media import VideoObject


class FakeQuestionaryPrompt:
    def __init__(self, value):
        self.value = value

    async def ask_async(self):
        return self.value

    def ask(self):
        return self.value


class WizardDualModeTests(unittest.TestCase):
    def test_argument_parser_flags(self):
        parser = build_parser()
        args = parser.parse_args(["--quality", "720", "--output", "/tmp/out", "--url", "https://example.com/v"])
        self.assertEqual(args.quality, "720")
        self.assertEqual(args.output, "/tmp/out")
        self.assertEqual(args.url, ["https://example.com/v"])
        self.assertFalse(args.interactive)

    @patch("src.cli.wizard.run_wizard", new_callable=AsyncMock)
    @patch("src.cli.batch.run_batch", new_callable=AsyncMock)
    def test_interactive_mode_triggered_when_no_args(self, mock_batch, mock_wizard):
        mock_wizard.return_value = 0
        code = main([])
        self.assertEqual(code, 0)
        mock_wizard.assert_called_once()
        mock_batch.assert_not_called()

    @patch("src.cli.wizard.run_wizard", new_callable=AsyncMock)
    @patch("src.cli.batch.run_batch", new_callable=AsyncMock)
    def test_interactive_flag_forces_wizard(self, mock_batch, mock_wizard):
        mock_wizard.return_value = 0
        code = main(["--interactive"])
        self.assertEqual(code, 0)
        mock_wizard.assert_called_once()
        mock_batch.assert_not_called()

    @patch("src.cli.wizard.run_wizard", new_callable=AsyncMock)
    @patch("src.cli.batch.run_batch", new_callable=AsyncMock)
    def test_cli_flags_run_headlessly(self, mock_batch, mock_wizard):
        mock_batch.return_value = 0
        code = main(["--url", "https://pornhub.com/view_video.php?viewkey=test", "--quality", "720p"])
        self.assertEqual(code, 0)
        mock_batch.assert_called_once()
        mock_wizard.assert_not_called()


class WizardRenderingTests(unittest.TestCase):
    def test_banner_rendering(self):
        string_io = io.StringIO()
        console = Console(file=string_io, force_terminal=True, width=80)
        print_banner(console, license_state="valid")
        output = string_io.getvalue()
        self.assertIn("PORN FETCH", output)
        self.assertIn("Premium: Active", output)

    def test_smart_units_column(self):
        col = SmartUnitsColumn()
        task_bytes = type("Task", (), {
            "completed": 10 * 1024 * 1024, "total": 50 * 1024 * 1024, "fields": {"unit": "bytes"},
        })()
        rendered_bytes = col.render(task_bytes)
        self.assertIn("MB", str(rendered_bytes))

        task_items = type("Task", (), {"completed": 5, "total": 20, "fields": {"unit": "items"}})()
        rendered_items = col.render(task_items)
        self.assertIn("5 / 20 items", str(rendered_items))

        task_segments = type("Task", (), {"completed": 5, "total": 20, "fields": {"unit": "segments"}})()
        rendered_segments = col.render(task_segments)
        self.assertIn("5 / 20 segments", str(rendered_segments))

    def test_download_speed_column_uses_segment_rate_for_hls(self):
        column = DownloadSpeedColumn()
        task = type("Task", (), {"fields": {"unit": "segments"}, "speed": 12.5, "finished_speed": None})()
        self.assertIn("12.5 segments/sec", str(column.render(task)))


class WizardFlowTests(unittest.IsolatedAsyncioTestCase):
    @staticmethod
    def connected_provider_names():
        from src.shared.account_capabilities import ACCOUNT_PROVIDERS
        return [provider.name for provider in ACCOUNT_PROVIDERS.values()]

    async def asyncSetUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.settings_store = SettingsStore(self.root / "settings.json")
        self.settings = self.settings_store.load()
        self.model_store = ModelStore(self.root / "models.json")
        self.console = Console(file=io.StringIO(), force_terminal=False)

        self.fake_pool = MagicMock()
        self.fake_pool.close = AsyncMock()
        self.fake_pool.runtime_config = MagicMock()

        self.fake_license = MagicMock()
        self.fake_license.status = type("Status", (), {"state": "valid", "allowed": True, "expires_at": None, "license_expires_at": None, "next_check_at": None})()
        self.fake_license.reason = "License active."
        self.fake_license.check = AsyncMock(return_value=self.fake_license.status)
        self.fake_license.close = AsyncMock()

        # WizardContext installs process-wide routing for auxiliary requests.
        self.addCleanup(tor_transport.configure, tor_transport.active_settings())
        self.ctx = WizardContext(
            self.settings,
            self.settings_store,
            self.console,
            model_store=self.model_store,
            pool=self.fake_pool,
            license_service=self.fake_license,
        )

    async def asyncTearDown(self):
        await self.ctx.close()
        self.temp_dir.cleanup()

    @patch("src.cli.prompts.select")
    @patch("src.cli.prompts.text")
    @patch("src.cli.flows.single_download.download_video", new_callable=AsyncMock)
    async def test_download_single_url_flow(self, mock_download_video, mock_text, mock_select):
        mock_text.return_value = FakeQuestionaryPrompt("https://pornhub.com/view_video.php?viewkey=123")
        mock_select.return_value = FakeQuestionaryPrompt("720")

        mock_video = VideoObject(url="https://pornhub.com/view_video.php?viewkey=123", title="Sample Video",
                                 author="Sample Author", qualities=[360, 720, 1080], length=10,
                                 tags=[], thumbnail_url="", video_id="123", publish_date=None, status="Pending")
        route = Route("pornhub", ContentKind.VIDEO, "https://pornhub.com/view_video.php?viewkey=123")
        self.fake_pool.resolve = AsyncMock(return_value=(route, mock_video))

        mock_download_video.return_value = DownloadOutcome("completed", Path(self.root / "Sample Video.mp4"))

        with patch("src.cli.flows.single_download.prepare_video", new_callable=AsyncMock, return_value=mock_video):
            await handle_download_single(self.ctx)

        mock_download_video.assert_called_once()
        args, kwargs = mock_download_video.call_args
        self.assertEqual(args[2], "720")
        self.assertTrue(kwargs["has_premium"])

    @patch("src.cli.prompts.select")
    @patch("src.cli.prompts.checkbox")
    @patch("src.cli.prompts.text")
    @patch("src.cli.flows.scrape.download_video", new_callable=AsyncMock)
    async def test_scrape_profile_flow(self, mock_download_video, mock_text, mock_checkbox, mock_select):
        mock_text.return_value = FakeQuestionaryPrompt("https://pornhub.com/model/testmodel")
        mock_checkbox.side_effect = [
            FakeQuestionaryPrompt(["videos"]),
            FakeQuestionaryPrompt([0]),
        ]
        mock_select.side_effect = [
            FakeQuestionaryPrompt("select"),
            FakeQuestionaryPrompt("best"),
        ]

        mock_video = VideoObject(url="https://pornhub.com/view_video.php?viewkey=abc", title="Model Clip",
                                 author="testmodel", qualities=[720], length=5,
                                 tags=[], thumbnail_url="", video_id="abc", publish_date=None, status="Pending")

        async def fake_stream(url, pages=5):
            yield mock_video

        self.fake_pool.media_stream = fake_stream
        mock_download_video.return_value = DownloadOutcome("completed", Path(self.root / "Model Clip.mp4"))

        with patch("src.cli.flows.scrape.prepare_video", new_callable=AsyncMock, return_value=mock_video):
            await handle_scrape_profile(self.ctx)

        mock_download_video.assert_called_once()

    @patch("src.cli.prompts.select")
    @patch("src.cli.prompts.text")
    async def test_batch_management_flow(self, mock_text, mock_select):
        # 1: Add model, 2: View, 3: Back
        mock_select.side_effect = [
            FakeQuestionaryPrompt("add"),
            FakeQuestionaryPrompt("view"),
            FakeQuestionaryPrompt("back"),
        ]
        mock_text.return_value = FakeQuestionaryPrompt("https://pornhub.com/model/newbie")

        await handle_batch_management(self.ctx)

        models = self.model_store.models()
        self.assertEqual(len(models), 1)
        self.assertEqual(models[0][0], "https://pornhub.com/model/newbie")

    @patch("src.cli.prompts.select")
    @patch("src.cli.prompts.confirm")
    async def test_settings_modification_flow(self, mock_confirm, mock_select):
        # Edit setting 'skip_existing' from True to False, then Back
        mock_select.side_effect = [
            FakeQuestionaryPrompt("edit"),
            FakeQuestionaryPrompt("skip_existing"),
            FakeQuestionaryPrompt("back"),
        ]
        mock_confirm.return_value = FakeQuestionaryPrompt(False)

        await handle_settings(self.ctx)

        self.assertFalse(self.ctx.settings.skip_existing)
        reloaded = self.settings_store.load()
        self.assertFalse(reloaded.skip_existing)

    @patch("src.cli.prompts.select")
    async def test_dns_menu_preserves_provider_paths_and_preselects_saved_endpoint(self, select):
        applied = "https://doh.applied-privacy.net/query"
        google = "https://dns.google/dns-query"
        for current, chosen in ((applied, google), (google, applied)):
            select.reset_mock()
            select.side_effect = [FakeQuestionaryPrompt(value) for value in
                                  ["Network", "doh_endpoint", chosen, "__cancel__", "back"]]
            await handle_settings(self.ctx)
            menu = select.call_args_list[2].kwargs
            self.assertEqual(menu["default"], current)
            choices = {item.title: item.value for item in menu["choices"]}
            self.assertEqual(choices["Applied Privacy"], applied)
            self.assertEqual(choices["Google"], google)
            self.assertEqual(self.settings_store.load().doh_endpoint, chosen)

    async def test_disabling_tor_stops_the_client_before_the_next_license_check(self):
        self.fake_pool.runtime_config.service_transport = "tor_all"
        self.ctx.settings = self.settings.overridden(service_transport="direct")
        events = []
        with (patch("src.cli.flows.context.runtime.stop", side_effect=lambda: events.append("stop")),
              patch("src.cli.flows.context.create_license_service", return_value=self.fake_license) as create):
            self.fake_license.check.side_effect = lambda **_: events.append("license")
            await self.ctx.refresh_pool()
            self.assertEqual(events, ["stop", "license"])
            create.assert_called_once_with(self.ctx.settings)

    async def test_connection_diagnostic_requires_consent_and_uses_saved_route(self):
        self.ctx.settings = self.ctx.settings.overridden(proxy="https://proxy.invalid:443")
        for consent in (False, True):
            with self.subTest(consent=consent), patch("src.cli.prompts.select") as select, \
                    patch("src.cli.prompts.confirm", return_value=FakeQuestionaryPrompt(consent)) as confirm, \
                    patch("src.shared.network_check.check_network", return_value=["Proxy confirmed"]) as check:
                select.side_effect = [FakeQuestionaryPrompt(value) for value in
                                      ["Network", "__network_check__", "__cancel__", "back"]]
                await handle_settings(self.ctx)
                self.assertIn("Cloudflare", confirm.call_args.args[0])
                self.assertFalse(confirm.call_args.kwargs["default"])
                if consent:
                    self.assertEqual(check.await_args.args[0].proxy, self.ctx.settings.proxy)
                else:
                    check.assert_not_awaited()

    @patch("src.cli.prompts.select")
    @patch("src.cli.prompts.confirm")
    async def test_settings_category_edit_and_back_restore_focus(self, mock_confirm, mock_select):
        mock_select.side_effect = [FakeQuestionaryPrompt(value) for value in
                                   ["Video", "skip_existing", "__cancel__", "back"]]
        mock_confirm.return_value = FakeQuestionaryPrompt(False)
        await handle_settings(self.ctx)
        self.assertFalse(self.settings_store.load().skip_existing)
        self.assertEqual(mock_select.call_args_list[2].kwargs["default"], "skip_existing")
        self.assertEqual(mock_select.call_args_list[3].kwargs["default"], "Video")

    @patch("src.cli.prompts.select")
    @patch("src.cli.prompts.text")
    @patch("src.cli.prompts.password")
    async def test_account_login_credentials_flow(self, mock_password, mock_text, mock_select):
        mock_select.side_effect = [
            FakeQuestionaryPrompt("credentials"),
            FakeQuestionaryPrompt("PornHub"),
            FakeQuestionaryPrompt("back"),
        ]
        mock_text.return_value = FakeQuestionaryPrompt("testuser")
        mock_password.return_value = FakeQuestionaryPrompt("secretpass")

        self.ctx.account_service.login = AsyncMock(return_value=True)

        await handle_account_auth(self.ctx)

        self.ctx.account_service.login.assert_called_once_with(
            "PornHub", username="testuser", password="secretpass",
        )

        self.assertEqual(
            mock_select.call_args_list[1].kwargs["choices"], [*self.connected_provider_names(), "Cancel"],
        )

    @patch("src.cli.prompts.text")
    @patch("src.cli.prompts.select")
    async def test_pornhub_browser_login_uses_the_session_identity(self, select, text):
        select.side_effect = [FakeQuestionaryPrompt(choice) for choice in ("cookies", "PornHub", "back")]
        self.ctx.account_service.login = AsyncMock(return_value=True)
        await handle_account_auth(self.ctx)
        text.assert_not_called()
        self.ctx.account_service.login.assert_awaited_once_with("PornHub", browser=True)

    @patch("src.cli.prompts.select")
    async def test_account_status_shows_unavailable_providers_without_creating_clients(self, mock_select):
        mock_select.side_effect = [FakeQuestionaryPrompt("status"), FakeQuestionaryPrompt("back")]
        self.ctx.account_service.logged_in = MagicMock(return_value=False)

        await handle_account_auth(self.ctx)

        output = self.console.file.getvalue()
        self.assertIn("Beeg", output)
        self.assertIn("Account access unavailable", output)
        self.assertEqual(
            [call.args[0] for call in self.ctx.account_service.logged_in.call_args_list],
            self.connected_provider_names(),
        )

    @patch("src.cli.prompts.select")
    @patch("src.cli.prompts.confirm")
    async def test_license_guest_check_requires_confirmation_each_time(self, confirm, select):
        from src.licensing import LicenseStatus

        self.fake_license.status = LicenseStatus("network_unavailable", False)
        self.fake_license.check_as_guest = AsyncMock(return_value=None)
        select.side_effect = [FakeQuestionaryPrompt(value) for value in ("guest", "guest", "back")]
        confirm.side_effect = [FakeQuestionaryPrompt(False), FakeQuestionaryPrompt(True)]
        await handle_license_management(self.ctx)
        self.assertEqual(confirm.call_count, 2)
        self.assertTrue(all(call.kwargs["default"] is False for call in confirm.call_args_list))
        self.fake_license.check_as_guest.assert_awaited_once_with(consent=True)
        self.assertIn("system DNS", self.console.file.getvalue())

    @patch("src.cli.prompts.select")
    @patch("src.cli.prompts.confirm")
    async def test_license_management_flow(self, mock_confirm, mock_select):
        self.console.width = 160
        mock_select.side_effect = [
            FakeQuestionaryPrompt("check"),
            FakeQuestionaryPrompt("deactivate"),
            FakeQuestionaryPrompt("back"),
        ]
        mock_confirm.return_value = FakeQuestionaryPrompt(True)
        self.fake_license.deactivate = AsyncMock(return_value=self.fake_license.status)

        await handle_license_management(self.ctx)

        self.fake_license.check.assert_called()
        self.fake_license.deactivate.assert_called_once()
        output = self.console.file.getvalue()
        self.assertIn("EUR 29.99", output)
        self.assertIn("Lifetime / Never", output)
        self.assertIn("all future updates and features included", output)
        self.assertIn("Offline Permit Expires:", output)

    @patch("src.cli.prompts.select")
    async def test_unlicensed_quality_locked_in_settings(self, mock_select):
        # License is unallowed
        self.fake_license.status.allowed = False
        captured_choices = []
        action_seq = ["edit", "back"]

        def fake_select(prompt, choices=None, default=None, style=None, **kwargs):
            if "Settings & Configuration" in prompt:
                return FakeQuestionaryPrompt(action_seq.pop(0))
            elif "setting to modify" in prompt:
                return FakeQuestionaryPrompt("quality")
            elif "preferred quality" in prompt:
                captured_choices.extend(choices)
                return FakeQuestionaryPrompt("2160")
            return FakeQuestionaryPrompt("back")

        mock_select.side_effect = fake_select

        await handle_settings(self.ctx)

        # 2160, 1440, 1080, best must have disabled set
        locked_map = {c.value: c.disabled for c in captured_choices}
        self.assertTrue(locked_map.get("2160"))
        self.assertTrue(locked_map.get("1440"))
        self.assertTrue(locked_map.get("1080"))
        self.assertTrue(locked_map.get("best"))
        self.assertIsNone(locked_map.get("720"))
        self.assertIsNone(locked_map.get("480"))
        self.assertIsNone(locked_map.get("worst"))

        # The setting must NOT have been updated to 2160
        self.assertNotEqual(self.ctx.settings.quality, "2160")

    @patch("src.cli.prompts.select")
    async def test_licensed_quality_allowed_in_settings(self, mock_select):
        self.fake_license.status.allowed = True
        captured_choices = []
        action_seq = ["edit", "back"]

        def fake_select(prompt, choices=None, default=None, style=None, **kwargs):
            if "Settings & Configuration" in prompt:
                return FakeQuestionaryPrompt(action_seq.pop(0))
            elif "setting to modify" in prompt:
                return FakeQuestionaryPrompt("quality")
            elif "preferred quality" in prompt:
                captured_choices.extend(choices)
                return FakeQuestionaryPrompt("2160")
            return FakeQuestionaryPrompt("back")

        mock_select.side_effect = fake_select

        await handle_settings(self.ctx)

        # All qualities must have disabled=None
        locked_map = {c.value: c.disabled for c in captured_choices}
        self.assertIsNone(locked_map.get("2160"))
        self.assertIsNone(locked_map.get("1080"))
        self.assertEqual(self.ctx.settings.quality, "2160")

    @patch("src.cli.prompts.select")
    async def test_menu_update_uses_confirmation_and_exits_only_after_staging(self, mock_select):
        self.settings_store.save(self.settings.overridden(error_reporting_decided=True))
        for staged, result in ((True, 0), (False, 0), (False, 1)):
            with self.subTest(staged=staged, result=result):
                mock_select.reset_mock()
                mock_select.side_effect = [FakeQuestionaryPrompt("update"), FakeQuestionaryPrompt("exit")]

                def update(*, check_only, assume_yes, on_staged):
                    self.assertFalse(check_only)
                    self.assertFalse(assume_yes)
                    if staged:
                        on_staged()
                    return result

                with (
                    patch("src.cli.wizard.SettingsStore", return_value=self.settings_store),
                    patch("src.cli.wizard.WizardContext", return_value=self.ctx),
                    patch("src.cli.wizard.terminal_console", return_value=self.console),
                    patch("src.cli.wizard.PausedStore.load", return_value=[]),
                    patch("src.cli.self_update.run_self_update", side_effect=update) as updater,
                    patch.object(self.ctx, "close", wraps=self.ctx.close) as close,
                ):
                    self.assertEqual(await run_wizard(), 0)

                updater.assert_called_once()
                close.assert_awaited_once()
                self.assertEqual(mock_select.call_count, 1 if staged else 2)
                choices = mock_select.call_args_list[0].kwargs["choices"]
                self.assertTrue(any(choice.value == "update" and "Check for Updates" in choice.title
                                    for choice in choices))

    @patch("src.cli.prompts.select")
    @patch("src.cli.prompts.confirm")
    async def test_wizard_offers_guest_check_once_and_requires_separate_consent(self, confirm, select):
        from src.licensing import LicenseStatus

        self.settings_store.save(self.settings.overridden(error_reporting_decided=True))
        self.fake_license.status = LicenseStatus("offline_grace", True, failure="network_unavailable")
        self.fake_license.check_as_guest = AsyncMock(return_value=None)
        statuses = iter([
            self.fake_license.status,  # Still offline. Suppress the repeated offer.
            LicenseStatus("expired_grace", False, failure="network_unavailable"),
            LicenseStatus("valid", True),
            LicenseStatus("network_unavailable", False),
        ])

        async def change_status(_ctx):
            self.fake_license.status = next(statuses)

        select.side_effect = [FakeQuestionaryPrompt(v) for v in ("stats", "stats", "stats", "stats", "exit")]
        # Dismiss the first offer, review then decline at expiry, consent on a new outage.
        confirm.side_effect = [FakeQuestionaryPrompt(v) for v in (False, True, False, True, True)]
        with (
            patch("src.cli.wizard.SettingsStore", return_value=self.settings_store),
            patch("src.cli.wizard.WizardContext", return_value=self.ctx),
            patch("src.cli.wizard.terminal_console", return_value=self.console),
            patch("src.cli.wizard.PausedStore.load", return_value=[]),
            patch("src.cli.wizard.handle_statistics_dashboard", side_effect=change_status),
        ):
            self.assertEqual(await run_wizard(), 0)
        self.assertEqual(confirm.call_count, 5)
        self.assertTrue(all(call.kwargs["default"] is False for call in confirm.call_args_list))
        self.fake_license.check_as_guest.assert_awaited_once_with(consent=True)
        self.assertEqual(self.console.file.getvalue().count("system DNS"), 2)

    @patch("src.cli.prompts.select")
    async def test_run_wizard_immediate_exit(self, mock_select):
        mock_select.return_value = FakeQuestionaryPrompt("exit")
        self.settings_store.save(self.settings.overridden(
            error_reporting_decided=True,
        ))
        with (
            patch("src.cli.wizard.SettingsStore", return_value=self.settings_store),
            patch("src.cli.wizard.WizardContext", return_value=self.ctx),
        ):
            code = await run_wizard()
        self.assertEqual(code, 0)
        choices = mock_select.call_args.kwargs["choices"]
        self.assertNotIn("search", {choice.value for choice in choices})


if __name__ == "__main__":
    unittest.main()
