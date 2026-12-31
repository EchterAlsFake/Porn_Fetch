"""Offline regression checks for interactive startup, dispatch and service ownership."""
import asyncio
import io
import signal
import tempfile
import threading
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from rich.console import Console

from src.cli import batch, wizard
from src.cli.download_state import PausedStore
from src.cli.flows import single_download
from src.cli.flows.context import WizardContext
from src.cli.settings import CliSettings, SettingsStore
from src.shared import tor_transport
from src.shared.route_guard import RouteGuard


def prompt(value):
    return SimpleNamespace(ask_async=AsyncMock(return_value=value))


class WizardLifecycleTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = SettingsStore(self.root / "settings.json")
        self.settings = self.store.save(CliSettings(error_reporting_decided=True))
        self.output = io.StringIO()
        self.console = Console(file=self.output, width=120, color_system=None)
        self.addCleanup(tor_transport.configure, tor_transport.active_settings())
        self.license = Mock(close=AsyncMock(), check=AsyncMock(), status=SimpleNamespace(state="valid", allowed=True))
        self.license.check.return_value = self.license.status
        self.pool = Mock(close=AsyncMock(), runtime_config=SimpleNamespace(service_transport="direct", route_guard=RouteGuard()))
        self.ctx = WizardContext(self.settings, self.store, self.console, pool=self.pool, license_service=self.license)
        self.enterContext(patch.object(wizard, "WizardContext", return_value=self.ctx))
        self.enterContext(patch.object(wizard, "SettingsStore", return_value=self.store))
        self.enterContext(patch.object(wizard, "terminal_console", return_value=self.console))
        self.enterContext(patch("src.cli.download_state.data_dir", return_value=self.root))
        self.tracker = self.enterContext(patch("src.cli.flows.context.close_cli_tracker"))
        self.select = self.enterContext(patch("src.cli.prompts.select"))
        self.select.side_effect = [prompt("stats"), prompt("exit")]
        self.action = self.enterContext(patch.object(wizard, "handle_statistics_dashboard"))

    async def cancel_during(self, operation):
        started = asyncio.Event()

        async def hold(*args, **kwargs):
            started.set()
            await asyncio.Event().wait()

        operation.side_effect = hold
        task = asyncio.create_task(wizard.run_wizard())
        await asyncio.wait_for(started.wait(), 2)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await asyncio.wait_for(task, 2)
        self.license.close.assert_awaited_once()
        self.pool.close.assert_awaited_once()
        self.tracker.assert_awaited_once()

    async def test_startup_error_is_private_and_never_opens_home(self):
        with patch.object(wizard, "WizardContext", side_effect=RuntimeError("private startup detail")):
            self.assertEqual(await wizard.run_wizard(), 1)
        self.select.assert_not_called()
        self.assertIn("Startup failed", self.output.getvalue())
        self.assertNotIn("private startup detail", self.output.getvalue())

    async def test_cancel_during_license_startup(self):
        await self.cancel_during(self.license.check)
        self.select.assert_not_called()

    async def test_cancel_during_action_does_not_reopen_home(self):
        await self.cancel_during(self.action)
        self.select.assert_called_once()

    def mock_gallery(self, transfer):
        route = SimpleNamespace(provider="example", kind=single_download.ContentKind.GALLERY)
        self.pool.resolve = AsyncMock(return_value=(route, SimpleNamespace(title="Test")))
        self.enterContext(patch("src.cli.prompts.text", return_value=prompt("https://example.test/clip")))
        self.enterContext(patch.object(single_download, "download_gallery", side_effect=transfer))
        self.progress = self.enterContext(patch.object(single_download, "make_download_progress")).return_value
        return self.enterContext(patch.object(single_download, "DownloadController")).return_value

    async def test_shutdown_during_transfer_pauses_without_prompting(self):
        started = asyncio.Event()

        async def transfer(*args, **kwargs):
            started.set()
            await asyncio.Event().wait()

        controller = self.mock_gallery(transfer)
        self.select.side_effect = [prompt("single")]
        task = asyncio.create_task(wizard.run_wizard())
        await asyncio.wait_for(started.wait(), 2)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await asyncio.wait_for(task, 2)
        controller.pause_on_interrupt.assert_called_once()
        self.select.assert_called_once()
        self.pool.close.assert_awaited_once()

    async def test_terminal_interrupt_keeps_pause_choice_and_restores_handler(self):
        previous = signal.getsignal(signal.SIGINT)

        async def transfer(*args, **kwargs):
            handler = signal.getsignal(signal.SIGINT)
            if callable(handler) and handler is not previous:
                handler(signal.SIGINT, None)
            await asyncio.Event().wait()

        controller = self.mock_gallery(transfer)
        answers = iter(("single", "pause", "exit"))

        def select(*args, **kwargs):
            answer = next(answers)
            if answer == "pause":
                self.progress.__exit__.assert_called_once()
            return prompt(answer)

        self.select.side_effect = select
        with patch("src.cli.flows.single_download.sys.stdin") as stdin:
            stdin.isatty.return_value = True
            self.assertEqual(await asyncio.wait_for(wizard.run_wizard(), 2), 0)
        self.assertIs(signal.getsignal(signal.SIGINT), previous)
        self.assertEqual(self.select.call_count, 3)
        controller.pause_on_interrupt.assert_called_once()

    async def test_repeated_cancellation_during_cleanup_waits_for_resources(self):
        started, finish = asyncio.Event(), asyncio.Event()

        async def close():
            started.set()
            await finish.wait()

        self.license.close.side_effect = close
        task = asyncio.create_task(self.ctx.close())
        await asyncio.wait_for(started.wait(), 2)
        for _ in range(2):
            task.cancel()
            await asyncio.sleep(0)
            self.assertFalse(task.done())
        finish.set()
        with self.assertRaises(asyncio.CancelledError):
            await asyncio.wait_for(task, 2)
        self.pool.close.assert_awaited_once()
        self.tracker.assert_awaited_once()

    async def test_cancelled_operation_can_return_to_home(self):
        self.action.side_effect = asyncio.CancelledError
        self.assertEqual(await wizard.run_wizard(), 0)
        self.assertEqual(self.select.call_count, 2)
        self.assertEqual(self.select.call_args.kwargs["default"], "stats")

    async def test_cancelled_service_close_still_drains_remaining_services(self):
        self.license.close.side_effect = asyncio.CancelledError
        with self.assertRaises(asyncio.CancelledError):
            await self.ctx.close()
        self.pool.close.assert_awaited_once()
        self.tracker.assert_awaited_once()

    async def test_failed_refresh_closes_both_pools_and_ends_the_session(self):
        candidate = Mock(close=AsyncMock())

        async def change(ctx):
            await ctx.edit_settings(service_transport="tor_all")
            await ctx.refresh_pool()

        self.action.side_effect = change
        with (patch("src.cli.flows.context.ClientPool", return_value=candidate),
              patch("src.cli.flows.context.create_license_service", side_effect=OSError("private detail")),
              patch("src.cli.flows.context.runtime.stop")):
            self.assertEqual(await wizard.run_wizard(), 1)
        self.select.assert_called_once()
        self.assertIs(self.ctx.account_service.pool, self.ctx.pool)
        self.assertTrue(self.pool.runtime_config.route_guard.revoked)
        self.assertNotIn("private detail", self.output.getvalue())
        candidate.close.assert_awaited_once()
        self.pool.close.assert_awaited_once()
        self.license.close.assert_awaited_once()

    async def test_error_output_keeps_only_safe_guidance_and_id(self):
        self.action.side_effect = RuntimeError("private detail https://user:pass@example.test/secret?token=leak")
        with patch.object(self.ctx, "report", return_value="sample-id") as report:
            self.assertEqual(await wizard.run_wizard(), 0)
            report.assert_awaited_once()
        output = self.output.getvalue()
        self.assertIn("sample-id", output)
        for marker in ("private detail", "example.test", "leak"):
            self.assertNotIn(marker, output)

    async def test_home_filters_and_refreshes_jobs_off_loop(self):
        threads = []
        jobs = [None, {"url": "invalid"}, {"url": "https://example.test/clip", "target": "one"}]

        def load():
            threads.append(threading.get_ident())
            return list(jobs)

        self.action.side_effect = lambda ctx: jobs.pop()
        with patch.object(PausedStore, "load", side_effect=load):
            await wizard.run_wizard()
        self.assertNotIn(threading.get_ident(), threads)
        first, second = [call.kwargs["choices"] for call in self.select.call_args_list]
        self.assertIn("Resume paused downloads (1)", [c.title for c in first])
        self.assertNotIn("resume", [c.value for c in second])

    async def test_blank_overrides_rejected_before_preferences_are_changed(self):
        for option in ("--output", "--quality"):
            with self.subTest(option=option), patch.object(self.store, "edit") as edit, redirect_stderr(io.StringIO()) as errors:
                with self.assertRaises(SystemExit) as exit_code:
                    batch.main(["--interactive", option, "  ", "--error-reporting"])
                self.assertEqual(exit_code.exception.code, 2)
                edit.assert_not_called()
                self.assertIn(option, errors.getvalue())

    async def test_diagnostics_back_and_declining_online_never_start_tests(self):
        with patch("src.cli.selftest.run_cli_self_test") as run, patch("src.cli.prompts.confirm", return_value=prompt(False)):
            for choice in ("back", None, "online", "all"):
                self.select.side_effect = [prompt("test"), prompt(choice), prompt("exit")]
                self.assertEqual(await wizard.run_wizard(), 0)
            run.assert_not_awaited()

    async def test_diagnostic_modes_use_active_settings_without_downloads(self):
        from src.cli.selftest import runner

        for mode in ("offline", "online", "all"):
            self.select.side_effect = [prompt("test"), prompt(mode), prompt("exit")]
            pool = Mock(close=AsyncMock())
            with (patch("src.cli.prompts.confirm", return_value=prompt(True)),
                  patch.object(runner, "run_offline_tests", return_value=[]) as offline,
                  patch.object(runner, "ClientPool", return_value=pool) as create,
                  patch.object(runner, "SettingsStore") as store,
                  patch.object(runner, "bounded_map", return_value=[]) as online,
                  patch.object(runner, "test_active_download") as download):
                self.assertEqual(await wizard.run_wizard(), 0)
                self.assertEqual(offline.await_count, int(mode != "online"))
                self.assertEqual(online.await_count, int(mode != "offline"))
                self.assertEqual(create.call_count, int(mode != "offline"))
                store.assert_not_called()
                download.assert_not_awaited()
