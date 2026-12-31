"""Offline checks for literal terminal output, live layout and download phases."""
import io
import os
import unittest
from contextlib import redirect_stdout
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from rich.console import Console
from rich.text import Text

from src.cli.batch_downloads import _progress
from src.cli.flows.settings import confirm_tls_exception
from src.cli.settings import CliSettings
from src.cli.terminal import (
    DownloadSpeedColumn,
    Panel,
    SmartUnitsColumn,
    Table,
    make_download_progress,
    print_success,
    terminal_console,
)


class RenderingTests(unittest.TestCase):
    def setUp(self):
        self.stream = io.StringIO()
        self.console = Console(file=self.stream, color_system=None, width=120)

    def render(self, item):
        self.stream.seek(0)
        self.stream.truncate()
        self.console.print(item)
        return self.stream.getvalue()

    def test_literal_external_text_at_both_widths(self):
        label = "A [draft] [/red] clip"
        for width in (32, 120):
            self.console.width = width
            for value in (label, Text(label, style="green")):
                with self.subTest(width=width, value=value):
                    table = Table(show_header=False)
                    table.add_row("Title", value)
                    self.assertIn(label, self.render(Panel(table, title=label)))
                    table = Table("Index", "Title")
                    table.add_row("12", value)
                    rendered = self.render(table)
                    self.assertIn(label, rendered)
                    self.assertNotIn("1.\n", rendered)
                    self.assertEqual(rendered.count("12"), 1)
            print_success(self.console, "Saved", label)
            self.assertIn(label, self.stream.getvalue().split("Success: Saved")[-1])

    def test_external_controls_are_inert_in_redirected_text(self):
        title = "clip\x1b[31m name"
        table = Table("Title", "Status")
        table.add_row(title, "Paused")
        self.console.print(table)
        print_success(self.console, "Saved", Text(title))
        with make_download_progress(self.console) as progress:
            progress.add_task(title, total=4, completed=1, unit="segments")
        self.assertNotIn("\x1b", self.stream.getvalue())
        self.assertEqual(self.stream.getvalue().count("clip"), 3)

    def test_byte_transfer_waits_for_verification(self):
        progress = make_download_progress(self.console)
        task = progress.add_task("Archive", unit="bytes", total=1024)
        progress.advance(task, 1024)
        self.assertIn("99%", self.render(progress.get_renderable()))
        progress.update(task, verified=True)
        self.assertIn("100%", self.render(progress.get_renderable()))

    def test_unknown_counts_and_scale(self):
        column = SmartUnitsColumn()
        for unit, done, total, expected in (
            ("bytes", 2048, 4096, "KiB"), ("bytes", 1024**3, None, "GiB"),
            ("items", 3, None, "3 items"), ("segments", 25, None, "25 segments"),
            ("remux", 0, None, "Remuxing"), (None, 5, 60000, "5 / 60000 items"),
        ):
            with self.subTest(unit=unit, total=total):
                task = SimpleNamespace(fields={"unit": unit}, completed=done, total=total)
                self.assertIn(expected, column.render(task).plain)
        task = SimpleNamespace(fields={}, speed=2.5, finished_speed=None)
        self.assertIn("items/sec", DownloadSpeedColumn().render(task).plain)

    def test_resize_reuses_existing_task_and_keeps_units(self):
        progress = make_download_progress(self.console)
        progress.add_task("Clip [draft] [/red]", completed=9999, total=10000, unit="segments", action="Downloading")
        for width in (120, 32, 40, 64, 90, 120):
            self.console.width = width
            rendered = self.render(progress.get_renderable())
            self.assertIn("Clip", rendered)
            self.assertIn("9999 / 10000 segments", rendered)
            self.assertNotIn("100%", rendered)
            if width >= 40:
                self.assertIn("99%", rendered)
            if width >= 90:
                self.assertIn("Downloading Clip [draft]", rendered)
                self.assertIn("segments/sec", rendered)
            else:
                self.assertNotIn("/sec", rendered)

    def test_large_counts_preserve_units_and_percentages(self):
        progress = make_download_progress(self.console)
        size = 1023 * 1024**2
        progress.add_task("Long filename with spaces", completed=size, total=size + 1, unit="bytes")
        progress.add_task("Another long filename", completed=1234567, total=1800000, unit="segments")
        for width in (32, 40, 64, 90):
            with self.subTest(width=width):
                self.console.width = width
                rendered = self.render(progress.get_renderable())
                self.assertEqual(len(rendered.splitlines()), 2)
                self.assertIn("1023.0 MiB / 1023.0 MiB", rendered)
                self.assertIn("1234567 / 1800000 segments", rendered)
                if width >= 40:
                    self.assertIn("68%", rendered)
                    self.assertIn("99%", rendered)

    def test_transfer_changes_reset_totals_until_confirmed(self):
        progress = make_download_progress(self.console)
        task_id = progress.add_task("Download", total=None)
        report = progress.callback(task_id)
        report(9999, 10000, "segments")
        self.assertIn("99%", self.render(progress.get_renderable()))
        report(0, 0, "remux")
        self.assertIsNone(progress.tasks[0].total)
        self.assertIn("Remuxing", self.render(progress.get_renderable()))
        report(5, 10, "remux")
        self.assertIn("50%", self.render(progress.get_renderable()))
        report(100, 100, "percent")
        saved = self.render(progress.get_renderable())
        self.assertIn("100%", saved)
        self.assertIn("Saved", saved)
        self.assertTrue(progress.finished)

    def test_redirected_output_has_no_carriage_returns(self):
        with redirect_stdout(self.stream):
            _progress("File", 50)
            _progress("File", 100)
            with make_download_progress(terminal_console()) as progress:
                progress.add_task("Queue", total=2, completed=2, unit="items")
        rendered = self.stream.getvalue()
        self.assertNotIn("\r", rendered)
        self.assertNotIn("\x1b", rendered)
        self.assertEqual(rendered.count("2 / 2 items"), 1)


class PlainStatusTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_plain_countdown_waits_and_can_decline(self):
        output = io.StringIO()
        with patch.dict(os.environ, PORNFETCH_PLAIN="1"), \
                patch("src.shared.proxy_consent.time") as clock, \
                patch("src.cli.flows.settings.asyncio.sleep", new_callable=AsyncMock) as sleep, \
                patch("src.cli.prompts.confirm") as confirm, patch("src.shared.proxy_probe.probe_proxy") as probe:
            clock.monotonic.side_effect = [0, *range(31)]
            confirm.return_value.ask_async = AsyncMock(return_value=False)
            ctx = SimpleNamespace(settings=CliSettings(proxy="https://proxy.invalid:443"),
                                  console=terminal_console(file=output))
            self.assertFalse(await confirm_tls_exception(ctx))
            self.assertEqual(sleep.await_count, 30)
            self.assertFalse(confirm.call_args.kwargs["default"])
            probe.assert_not_called()
        self.assertLess(output.getvalue().count("Confirmation available"), 10)
        self.assertNotIn("\x1b", output.getvalue())
